"""The HTTP API the screens use. It serves this machine only (see `ipo_note.api.serve`).

Every rule lives below it: the gates decide what an answer means and who may give it, the engine keeps the run, the
ledger keeps the trail. This layer signs people in, turns requests into engine calls, runs long work in the
background, and refuses anything that did not come from the app's own screens (CSRF header, JSON only, known host).
"""

from __future__ import annotations

import asyncio
import json
import mimetypes
import re
import time
from collections.abc import AsyncIterator, Sequence
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import pypdfium2 as pdfium
from fastapi import Depends, FastAPI, HTTPException, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.exceptions import RequestValidationError
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field
from starlette.exceptions import HTTPException as StarletteHTTPException
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ipo_note.api import readouts
from ipo_note.api.jobs import Busy, Jobs
from ipo_note.api.sessions import COOKIE, CSRF_HEADER, Session, Sessions
from ipo_note.api.users import Directory, SignInRefused
from ipo_note.audit.ledger import AuditAction, file_digest
from ipo_note.graph.actors import Actor, Step
from ipo_note.graph.engine import NotAllowed, NotWaiting, RunEngine, UnknownRun
from ipo_note.graph.gates import CommandRejected
from ipo_note.pipeline import PipelineError
from ipo_note.render.note import AuditStamp
from ipo_note.settings import is_within

MAX_BODY = 256 * 1024  # an answer is a few hundred bytes; nothing the screens send comes near this
_RUN = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._:-]{0,79}$")
_PACK = re.compile(r"^[^/\\:*?\"<>|]{1,120}$")
LOCAL_HOSTS = ("localhost", "127.0.0.1", "[::1]", "testserver")


class SignIn(BaseModel):
    user_id: str = Field(min_length=2, max_length=64)
    password: str | None = Field(default=None, max_length=256)


class NotReady(RuntimeError):
    """The run has not got as far as the thing asked for (the documents are read once gate G0 is passed)."""


class StartRun(BaseModel):
    pack: str = Field(min_length=1, max_length=120)
    board: str | None = None


def create_app(engine: RunEngine, directory: Directory, *, packs_root: Path | None,
               origins: Sequence[str] = ("http://localhost:3000", "http://127.0.0.1:3000"),
               secure_cookies: bool = False, jobs: Jobs | None = None, sessions: Sessions | None = None,
               hosts: Sequence[str] = LOCAL_HOSTS) -> FastAPI:
    rt = engine.rt
    work = jobs or Jobs(rt.clock)
    people = sessions or Sessions()

    @asynccontextmanager
    async def lifespan(_: FastAPI) -> AsyncIterator[None]:
        yield
        work.close()

    app = FastAPI(title="IPO note", version="0.1.0", lifespan=lifespan, docs_url=None, redoc_url=None,
                  openapi_url="/api/openapi.json")
    app.state.engine, app.state.jobs, app.state.sessions, app.state.directory = engine, work, people, directory

    # ------------------------------------------------------------------------------------------ the guard rails

    @app.middleware("http")
    async def guard(request: Request, call_next: Any) -> Response:
        if request.method in ("POST", "PUT", "PATCH", "DELETE"):
            length = request.headers.get("content-length")
            if length is not None and (not length.isdigit() or int(length) > MAX_BODY):
                return _error(413, "too_large", "The request is too large.")
            if request.method != "DELETE" and not request.headers.get("content-type", "").startswith(
                    "application/json"):
                return _error(415, "json_only", "Send JSON.")
        response: Response = await call_next(request)
        response.headers.setdefault("Cache-Control", "no-store")
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["Referrer-Policy"] = "no-referrer"
        response.headers["X-Frame-Options"] = "DENY"
        response.headers["Content-Security-Policy"] = "default-src 'none'; img-src 'self'; frame-ancestors 'none'"
        response.headers["Cross-Origin-Resource-Policy"] = "same-site"
        return response

    app.add_middleware(CORSMiddleware, allow_origins=list(origins), allow_credentials=True,
                       allow_methods=["GET", "POST", "DELETE"], allow_headers=["Content-Type", CSRF_HEADER])
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(hosts))  # a page on another name cannot rebind to us

    for exc_type, code, kind in ((CommandRejected, 422, "refused"), (NotWaiting, 409, "not_waiting"),
                                 (Busy, 409, "busy"), (UnknownRun, 404, "unknown_run"),
                                 (NotAllowed, 403, "not_allowed"), (FileNotFoundError, 404, "not_found"),
                                 (NotReady, 409, "not_ready"), (PipelineError, 409, "not_ready"),
                                 (ValueError, 400, "bad_request")):
        app.add_exception_handler(exc_type, _handler(code, kind))

    @app.exception_handler(RequestValidationError)
    async def invalid(request: Request, exc: RequestValidationError) -> JSONResponse:
        first = (exc.errors() or [{}])[0]
        where = ".".join(str(p) for p in first.get("loc", ()) if p != "body")
        return _error(422, "invalid", f"{where}: {first.get('msg', 'not valid')}" if where else
                      str(first.get("msg", "The request is not valid.")))

    @app.exception_handler(StarletteHTTPException)
    async def http_error(request: Request, exc: StarletteHTTPException) -> JSONResponse:
        kinds = {401: "signed_out", 403: "forbidden", 404: "not_found", 405: "method", 409: "conflict"}
        return _error(exc.status_code, kinds.get(exc.status_code, "error"), str(exc.detail))

    def signed_in(request: Request) -> Session:
        session = people.get(request.cookies.get(COOKIE))
        if session is None:
            raise HTTPException(401, "Sign in first.")
        return session

    def changing(request: Request, session: Session = Depends(signed_in)) -> Session:
        if not Sessions.csrf_ok(session, request.headers.get(CSRF_HEADER)):
            raise HTTPException(403, "This request did not come from the app's own screen.")
        return session

    def record(actor: str, action: AuditAction, subject: str, *, run: str | None = None,
               detail: dict[str, Any] | None = None, role: str | None = None) -> None:
        rt.ledger().append(actor=actor, action=action, subject=subject, role=role, run=run, detail=detail or {})

    def run_id_ok(run_id: str) -> str:
        if not _RUN.match(run_id):
            raise UnknownRun(run_id)
        return run_id

    # ------------------------------------------------------------------------------------------ signing in

    @app.get("/api/health")
    def health() -> dict[str, Any]:
        return {"ok": True, "profile": rt.profile.profile.value, "model_use": rt.settings.llm_mode.value,
                "passwords_required": directory.passwords_required}

    @app.get("/api/personas")
    def personas() -> dict[str, Any]:
        return {"passwords_required": directory.passwords_required, "personas": directory.personas()}

    @app.post("/api/session")
    def sign_in(body: SignIn, response: Response) -> dict[str, Any]:
        try:
            actor = directory.authenticate(body.user_id, body.password)
        except SignInRefused as exc:
            known = directory.get(body.user_id.strip().lower()) is not None
            record("system", AuditAction.SIGN_IN_REFUSED, "sign-in",
                   detail={"user_id": body.user_id.strip().lower() if known else None, "user_known": known})
            raise HTTPException(401, str(exc)) from None
        token, session = people.create(actor)
        response.set_cookie(COOKIE, token, httponly=True, samesite="strict", secure=secure_cookies, path="/api",
                            max_age=int(people.absolute))
        record(actor.user_id, AuditAction.SIGNED_IN, "sign-in", role=actor.role_label)
        return _me(session)

    @app.get("/api/session")
    def me(session: Session = Depends(signed_in)) -> dict[str, Any]:
        return _me(session)

    @app.delete("/api/session")
    def sign_out(request: Request, response: Response, session: Session = Depends(changing)) -> dict[str, Any]:
        people.end(request.cookies.get(COOKIE))
        response.delete_cookie(COOKIE, path="/api")
        record(session.actor.user_id, AuditAction.SIGNED_OUT, "sign-out", role=session.actor.role_label)
        return {"ok": True}

    # ------------------------------------------------------------------------------------------ runs

    def pack_folders() -> list[Path]:
        if packs_root is None or not packs_root.is_dir():
            return []
        return sorted(p for p in packs_root.iterdir() if p.is_dir() and not p.name.startswith("."))

    @app.get("/api/packs")
    def packs(session: Session = Depends(signed_in)) -> dict[str, Any]:
        out = []
        for folder in pack_folders():
            files = [p for p in folder.rglob("*") if p.is_file()][:1000]
            out.append({"name": folder.name, "files": len(files),
                        "kinds": sorted({p.suffix.lower().lstrip(".") for p in files if p.suffix})})
        return {"packs": out}

    @app.get("/api/runs")
    def runs(session: Session = Depends(signed_in)) -> dict[str, Any]:
        return {"runs": [r.model_dump(mode="json") for r in engine.runs()]}

    @app.post("/api/runs", status_code=202)
    def start(body: StartRun, session: Session = Depends(changing)) -> dict[str, Any]:
        folder = next((p for p in pack_folders() if p.name == body.pack), None) if _PACK.match(body.pack) else None
        if folder is None:
            raise FileNotFoundError(f"No pack called {body.pack!r}.")
        actor = session.actor
        engine.check_start(folder, actor, board=body.board)
        run_id = engine.new_run_id()
        job = work.submit(run_id, "start", actor.user_id,
                          lambda: engine.start(folder, actor, board=body.board, run_id=run_id))
        return {"run_id": run_id, "job": job}

    @app.get("/api/runs/{run_id}")
    def status(run_id: str, session: Session = Depends(signed_in)) -> dict[str, Any]:
        return _status(engine, work, run_id_ok(run_id))

    @app.get("/api/runs/{run_id}/view")
    def view(run_id: str, session: Session = Depends(signed_in)) -> dict[str, Any]:
        run_id = run_id_ok(run_id)
        if work.busy(run_id) or engine.busy(run_id):
            return {"gate": None, "status": "running"}
        shown = engine.view(run_id)
        return shown if shown is not None else {"gate": None, "status": engine.status(run_id).status}

    @app.post("/api/runs/{run_id}/answer", status_code=202)
    def answer(run_id: str, command: dict[str, Any], session: Session = Depends(changing)) -> dict[str, Any]:
        run_id, actor = run_id_ok(run_id), session.actor
        if work.busy(run_id):
            raise Busy(f"run {run_id} is still working on the last answer; wait for it to finish")
        engine.check(run_id, command, actor)  # a refusal comes back now, with this request
        job = work.submit(run_id, str(command.get("kind")), actor.user_id,
                          lambda: engine.answer(run_id, command, actor))
        return {"run_id": run_id, "job": job, "status": _status(engine, work, run_id)}

    @app.post("/api/runs/{run_id}/resume", status_code=202)
    def resume(run_id: str, session: Session = Depends(changing)) -> dict[str, Any]:
        run_id, actor = run_id_ok(run_id), session.actor
        if not (actor.may(Step.START) or actor.may(Step.G0)):
            raise NotAllowed(f"{actor.user_id} cannot resume a run")
        current = engine.status(run_id)
        if current.status not in ("failed", "stalled") or work.busy(run_id):
            raise NotWaiting(f"run {run_id} is {current.status}; there is nothing to resume")
        job = work.submit(run_id, "resume", actor.user_id, lambda: engine.resume(run_id, actor))
        return {"run_id": run_id, "job": job}

    @app.get("/api/runs/{run_id}/history")
    def history(run_id: str, session: Session = Depends(signed_in)) -> dict[str, Any]:
        return {"history": engine.history(run_id_ok(run_id))}

    @app.get("/api/runs/{run_id}/events")
    async def events(run_id: str, request: Request, session: Session = Depends(signed_in)) -> StreamingResponse:
        """The run's status as it changes, for the run screen: one event per change, a comment every 15 s."""
        run_id = run_id_ok(run_id)
        await run_in_threadpool(_status, engine, work, run_id)  # an unknown run is a 404, not an empty stream

        async def stream() -> AsyncIterator[str]:
            last: Any = None
            quiet = 0.0
            ends = time.monotonic() + 30 * 60
            while time.monotonic() < ends and not await request.is_disconnected():
                now = await run_in_threadpool(_status, engine, work, run_id)
                key = (now.get("status"), now.get("stage"), now.get("token"), now.get("version"),
                       len(now.get("timeline") or ()), (now.get("job") or {}).get("state"))
                if key != last:
                    last, quiet = key, 0.0
                    yield f"event: status\ndata: {json.dumps(now, default=str)}\n\n"
                elif quiet >= 15:
                    quiet = 0.0
                    yield ": still here\n\n"
                if now.get("status") == "approved":
                    break
                await asyncio.sleep(1.0)
                quiet += 1.0

        return StreamingResponse(stream(), media_type="text/event-stream",
                                 headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})

    # ------------------------------------------------------------------------------------------ files

    def manifest(run_id: str, version: int) -> dict[str, Any]:
        values = engine.values(run_id)
        for item in values.get("bundles") or []:
            if int(item["version"]) == version:
                found: dict[str, Any] = rt.store.get_json(item["manifest"])
                return found
        bundle = values.get("bundle")
        if bundle and int(bundle["version"]) == version:
            return dict(bundle)
        raise FileNotFoundError(f"run {run_id} has no version {version}")

    @app.get("/api/runs/{run_id}/versions")
    def versions(run_id: str, session: Session = Depends(signed_in)) -> dict[str, Any]:
        run_id = run_id_ok(run_id)
        values = engine.values(run_id)
        numbers = sorted({int(b["version"]) for b in values.get("bundles") or []} |
                         ({int(values["bundle"]["version"])} if values.get("bundle") else set()))
        return {"current": int(values.get("version", 0)), "versions": [manifest(run_id, n) for n in numbers]}

    @app.get("/api/runs/{run_id}/files/{version}/{name}")
    def download(run_id: str, version: int, name: str, session: Session = Depends(signed_in)) -> FileResponse:
        run_id = run_id_ok(run_id)
        entry = next((f for f in manifest(run_id, version)["files"] if f["name"] == name), None)
        if entry is None:  # only a name the manifest lists can be asked for: no path ever comes from the request
            raise FileNotFoundError(f"{name} is not one of the files of version {version}")
        path = rt.version_dir(run_id, version) / entry["name"]
        if not path.is_file() or file_digest(path) != entry["sha256"]:
            raise HTTPException(409, f"{name} has changed or gone since it was rendered; it is not served.")
        record(session.actor.user_id, AuditAction.FILE_DOWNLOADED, entry["name"], run=run_id,
               role=session.actor.role_label, detail={"version": version, "sha256": entry["sha256"]})
        kind = mimetypes.guess_type(entry["name"])[0] or "application/octet-stream"
        return FileResponse(path, media_type=kind, filename=entry["name"])

    @app.get("/api/runs/{run_id}/documents/{doc_id}/pages/{page}")
    def page_image(run_id: str, doc_id: str, page: int, session: Session = Depends(signed_in)) -> Response:
        """A page of a source document, so a reviewer sees the very line a figure was read from."""
        run_id = run_id_ok(run_id)
        values = engine.values(run_id)
        record_ = next((r for r in rt.records(values) if r.doc_id == doc_id), None)
        if record_ is None:
            raise FileNotFoundError(f"run {run_id} has no document {doc_id}")
        pack = Path(values["pack_root"])
        path = pack / record_.relative_path
        if not is_within(path, pack) or not path.is_file() or path.suffix.lower() != ".pdf":
            raise FileNotFoundError(f"{record_.file_name} is not a PDF in the run's folder")
        cache = rt.settings.cache_root / "pages" / f"{record_.sha256[:32]}-p{page}.png"
        if not cache.is_file():
            if file_digest(path) != record_.sha256:
                raise HTTPException(409, f"{record_.file_name} has changed since the run read it.")
            cache.parent.mkdir(parents=True, exist_ok=True)
            cache.write_bytes(_render_page(path, page))
        return Response(cache.read_bytes(), media_type="image/png", headers={"Cache-Control": "private, max-age=600"})

    # ------------------------------------------------------------------------------------------ what a run holds

    def worked(run_id: str) -> tuple[dict[str, Any], Any]:
        """The run's values and its result; only once the documents have been read."""
        values = engine.values(run_id_ok(run_id))
        if not values.get("fields_sha"):
            raise NotReady("The documents have not been read yet: they are read once gate G0 is passed.")
        if values.get("blocked"):
            raise NotReady(str(values["blocked"]))
        return values, rt.result(values)

    @app.get("/api/runs/{run_id}/working")
    def working(run_id: str, session: Session = Depends(signed_in)) -> dict[str, Any]:
        _, result = worked(run_id)
        return readouts.working(result, rt.profile)

    @app.get("/api/runs/{run_id}/compliance")
    def compliance(run_id: str, session: Session = Depends(signed_in)) -> dict[str, Any]:
        _, result = worked(run_id)
        return readouts.compliance(result)

    @app.get("/api/runs/{run_id}/findings")
    def findings(run_id: str, session: Session = Depends(signed_in)) -> dict[str, Any]:
        """Every finding with its resolution, at any stage after the documents are read (gate G1 shows the same
        list with the means to resolve it)."""
        _, result = worked(run_id)
        return {"fingerprint": result.fingerprint, "summary": result.exception_summary.model_dump(mode="json"),
                "exceptions": [e.model_dump(mode="json") for e in result.exceptions]}

    @app.get("/api/runs/{run_id}/note")
    def note(run_id: str, session: Session = Depends(signed_in)) -> dict[str, Any]:
        """The note as the committee reads it. When the run's figures are those of its latest version, the note is
        that version, with the audit stamp it was issued with; otherwise it is a preview with today's stamp."""
        values, result = worked(run_id)
        result = rt.with_narrative(result, values)
        bundle = values.get("bundle") or {}
        stamp = bundle.get("trail")
        if bundle and bundle.get("fingerprint") == result.fingerprint and stamp:
            trail = AuditStamp(stamp["entries"], stamp["head"], stamp["intact"], stamp.get("problem"))
            return readouts.note(result, trail, issued_version=int(bundle["version"]))
        report = rt.ledger_report()
        trail = AuditStamp(report.entries, report.head, report.ok, None if report.ok else report.describe())
        return readouts.note(result, trail, issued_version=None)

    @app.get("/api/runs/{run_id}/documents")
    def run_documents(run_id: str, session: Session = Depends(signed_in)) -> dict[str, Any]:
        values = engine.values(run_id_ok(run_id))
        return {"documents": readouts.documents(rt.records(values))}

    @app.get("/api/runs/{run_id}/documents/{doc_id}/pages/{page}/find")
    def find_on_page(run_id: str, doc_id: str, page: int, q: str = "", value: str | None = None,
                     session: Session = Depends(signed_in)) -> dict[str, Any]:
        """Where a quote is on a page, for the highlight drawn over the page image."""
        run_id = run_id_ok(run_id)
        if len(q) > 600 or (value is not None and len(value) > 80):
            raise ValueError("The text to find is too long.")
        values = engine.values(run_id)
        record_ = next((r for r in rt.records(values) if r.doc_id == doc_id), None)
        if record_ is None:
            raise FileNotFoundError(f"run {run_id} has no document {doc_id}")
        pack = Path(values["pack_root"])
        path = pack / record_.relative_path
        if not is_within(path, pack) or not path.is_file() or path.suffix.lower() != ".pdf":
            raise FileNotFoundError(f"{record_.file_name} is not a PDF in the run's folder")
        return readouts.locate(path, page, q, value)

    # ------------------------------------------------------------------------------------------ the policy

    @app.get("/api/policy")
    def policy_readout(session: Session = Depends(signed_in)) -> dict[str, Any]:
        """The rules, limits and approval routes as transcribed, the bank's figures and the model settings."""
        result = readouts.policy(rt.profile, rt.profile.effective_llm_mode(rt.settings), rt.clock().date())
        for role, active in (("risk_brief", rt.settings.ai_risks), ("second_reader", rt.settings.ai_second_reader)):
            if not active:
                result["model"]["roles"].pop(role, None)
        return result

    # ------------------------------------------------------------------------------------------ the trail

    @app.get("/api/audit/verify")
    def audit_verify(session: Session = Depends(signed_in)) -> dict[str, Any]:
        report = rt.ledger_report()
        return {"ok": report.ok, "entries": report.entries, "head": report.head, "text": report.describe(),
                "authenticated": report.authenticated}

    @app.get("/api/audit/entries")
    def audit_entries(run: str | None = None, limit: int = 500, session: Session = Depends(signed_in)
                      ) -> dict[str, Any]:
        rows = [e for e in rt.ledger().entries() if run is None or e.run == run]
        return {"entries": [e.model_dump(mode="json") for e in rows[-max(1, min(limit, 5000)):]]}

    return app


def _me(session: Session) -> dict[str, Any]:
    actor: Actor = session.actor
    return {"user": {"user_id": actor.user_id, "name": actor.name, "roles": [r.value for r in actor.roles]},
            "csrf": session.csrf}


def _status(engine: RunEngine, work: Jobs, run_id: str) -> dict[str, Any]:
    job = work.get(run_id)
    try:
        out: dict[str, Any] = engine.status(run_id).model_dump(mode="json")
    except UnknownRun:
        if job is None:
            raise
        out = {"run_id": run_id, "status": "starting" if job["state"] == "running" else "failed", "stage": "start",
               "error": job.get("message"), "timeline": []}
    if job is not None and job["state"] == "running" and out["status"] in ("awaiting", "stalled"):
        out["status"] = "running"  # the answer is being worked; the old prompt is not to be answered again
    out["job"] = job
    return out


def _render_page(path: Path, page: int) -> bytes:
    import io

    pdf = pdfium.PdfDocument(str(path))
    try:
        if not 1 <= page <= len(pdf):
            raise FileNotFoundError(f"{path.name} has no page {page}")
        image = pdf[page - 1].render(scale=1.6).to_pil()
        buffer = io.BytesIO()
        image.save(buffer, format="PNG", optimize=True)
        return buffer.getvalue()
    finally:
        pdf.close()


def _error(code: int, kind: str, message: str) -> JSONResponse:
    return JSONResponse({"error": kind, "message": message}, status_code=code)


def _handler(code: int, kind: str) -> Any:
    async def handle(request: Request, exc: Exception) -> JSONResponse:
        message = exc.args[0] if isinstance(exc, KeyError) and exc.args else str(exc)
        if isinstance(exc, UnknownRun):
            message = f"No run {message}."
        return _error(code, kind, str(message))

    return handle
