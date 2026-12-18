"""Command line: ``python -m ipo_note <command>`` (or ``ipo-note <command>`` once installed).

Commands
  doctor      check the environment, profile, private folders and model access (no billable calls)
  config      show the active profile's files and checksums (what gate G0 confirms)
  ingest      register every document in a pack (type, class, checksum, pages, PII counts)
  extract     run the code parsers on the registered exchange pages, anchor letter and offer document
  run         facts -> calculations -> policy -> exceptions for the registered pack; writes the run record,
              the working, the note, and records the run and every file in the audit trail
  audit       verify, show, export or print the head of the audit trail
  leakcheck   scan what git would publish for private values, secrets and forbidden files
  hooks       point git at the repository's pre-commit and pre-push hooks
"""

from __future__ import annotations

import argparse
import json
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import TYPE_CHECKING

from ipo_note import __version__
from ipo_note.settings import REPO_ROOT, Profile, Settings, SettingsError, load_settings

if TYPE_CHECKING:
    from ipo_note.pipeline import RunResult, RunState


def _utf8_console() -> None:
    for stream in (sys.stdout, sys.stderr):
        reconfigure = getattr(stream, "reconfigure", None)
        if reconfigure is not None:
            reconfigure(encoding="utf-8", errors="replace")


def _settings(args: argparse.Namespace) -> Settings:
    import os

    env = dict(os.environ)
    if getattr(args, "profile", None):
        env["IPO_NOTE_PROFILE"] = args.profile
    return load_settings(env)


# ------------------------------------------------------------------------------------------- commands


def cmd_doctor(args: argparse.Namespace) -> int:
    ok = True

    def line(status: str, label: str, detail: str = "") -> None:
        print(f"  [{status:^4}] {label}" + (f": {detail}" if detail else ""))

    print(f"ipo-note {__version__}")
    py = sys.version_info
    good = (py.major, py.minor) == (3, 12)
    ok &= good
    line("ok" if good else "FAIL", "Python 3.12", sys.version.split()[0])
    try:
        settings = _settings(args)
    except SettingsError as exc:
        line("FAIL", "settings", str(exc))
        return 2
    line("ok", "profile", settings.profile.value)
    line("ok" if settings.private_root else "warn", "private root", "set" if settings.private_root else "not set (demo only)")
    if settings.private_root:
        canaries = settings.private_root / "canary" / "canaries.txt"
        line("ok" if canaries.is_file() else "FAIL", "canary list", "present" if canaries.is_file() else "missing")
        ok &= canaries.is_file()
    try:
        from ipo_note.config.loader import load_profile

        profile = load_profile(settings)
        line("ok", "profile configuration", f"fingerprint {profile.fingerprint[:12]}")
        mode = profile.effective_llm_mode(settings).value
        line("ok", "model mode", mode + (" (kill switch: IPO_NOTE_LLM_MODE)" if mode == "off" else ""))
        unset = [r.value for r, c in profile.run.llm.roles.items() if not c.model_id]
        if unset:
            line("info", "model roles without a verified model id", ", ".join(unset))
    except Exception as exc:  # noqa: BLE001 - doctor reports every failure instead of stopping
        ok = False
        line("FAIL", "profile configuration", str(exc).splitlines()[0])
    aws = shutil.which("aws") or (r"C:\Program Files\Amazon\AWSCLIV2\aws.exe" if Path(r"C:\Program Files\Amazon\AWSCLIV2\aws.exe").is_file() else None)
    line("ok" if aws else "warn", "AWS CLI", "found" if aws else "not found")
    config = Path.home() / ".aws" / "config"
    has_profile = config.is_file() and f"[profile {settings.aws_profile}]" in config.read_text(encoding="utf-8", errors="replace")
    line("ok" if has_profile else "warn", f"AWS profile '{settings.aws_profile}'", "configured" if has_profile else "not configured yet")
    if has_profile:
        try:
            import boto3

            creds = boto3.Session(profile_name=settings.aws_profile).get_credentials()
            line("ok" if creds else "warn", "AWS credentials", f"resolved via {creds.method}" if creds else "not resolved (sign in again)")
        except Exception as exc:  # noqa: BLE001
            line("warn", "AWS credentials", type(exc).__name__)
    if args.com:
        for prog in ("Excel.Application", "Word.Application"):
            try:
                import win32com.client

                app = win32com.client.DispatchEx(prog)
                version = app.Version
                app.Quit()
                line("ok", prog, f"version {version}")
            except Exception as exc:  # noqa: BLE001
                line("warn", prog, type(exc).__name__)
    print("result:", "ready" if ok else "needs attention")
    return 0 if ok else 1


def cmd_config(args: argparse.Namespace) -> int:
    from ipo_note.config.loader import load_profile

    settings = _settings(args)
    profile = load_profile(settings)
    print(f"profile {profile.profile.value} · fingerprint {profile.fingerprint}")
    for name, f in sorted(profile.files.items()):
        shown = f.path.name if settings.profile is Profile.BANK else f.path.relative_to(REPO_ROOT).as_posix() if f.path.is_relative_to(REPO_ROOT) else f.path.name
        print(f"  {name:12} {f.sha256}  {shown}")
    meta = profile.policy.policy
    print(f"policy: {meta.name} · version {meta.version or 'NOT STATED'} · effective {meta.effective_date or 'NOT STATED'}")
    if not meta.version or not meta.effective_date:
        print("  note: the policy carries no version or effective date, so gate G0 must confirm it before any compliance conclusion")
    from ipo_note.policy.engine import readings_to_adopt

    choices = readings_to_adopt(profile.policy)
    if choices:
        print("rules worded so that more than one reading is possible; gate G0 adopts the bank's (first = proposed):")
        for c in choices:
            print(f"  {c.board:9} {c.test_id:10} " + " | ".join(d for d, _ in c.options))
    return 0


def _pack_root(settings: Settings, given: str | None) -> Path:
    if given:
        return Path(given)
    if settings.profile is Profile.BANK:
        candidates = [p for p in settings.private_dir("pack").iterdir() if p.is_dir()]
        if len(candidates) == 1:
            return candidates[0]
        raise SettingsError("several folders in the private pack folder; pass --pack")
    raise SettingsError("pass --pack with the folder of documents to ingest")


def cmd_ingest(args: argparse.Namespace) -> int:
    from ipo_note.ingest.registry import DocumentRegistry

    settings = _settings(args)
    root = _pack_root(settings, args.pack)
    registry_path = settings.output_root / "registry.json"
    settings.assert_safe_output(registry_path)
    registry = DocumentRegistry(registry_path)
    started = time.perf_counter()
    docs = registry.ingest_folder(root, settings.cache_root / "pages")
    registry.save()
    print(f"{len(docs)} documents registered in {time.perf_counter() - started:.1f} s")
    print(f"{'doc id':18} {'type':28} {'class':10} {'pages':>5} {'scan':>4} {'dated':10}  flags")
    for r in sorted(registry.records, key=lambda r: (r.build_class.value, r.doc_type.value)):
        flags = []
        if r.needs_confirmation:
            flags.append("confirm at G0")
        if r.hidden_sheets_skipped:
            flags.append(f"{r.hidden_sheets_skipped} hidden sheet(s) skipped unread")
        if r.pii_hits:
            flags.append("PII " + ", ".join(f"{k} {v}" for k, v in sorted(r.pii_hits.items())))
        if r.corroborates:
            flags.append("corroborates " + ", ".join(r.corroborates))
        if r.supersedes:
            flags.append("supersedes " + r.supersedes)
        print(
            f"{r.doc_id:18} {r.doc_type.value:28} {r.build_class.value:10} {r.page_count if r.page_count is not None else '-':>5} "
            f"{r.scanned_pages:>4} {r.version_or_date or '-':10}  {'; '.join(flags)}"
        )
    return 0


def cmd_extract(args: argparse.Namespace) -> int:
    from ipo_note.ingest.registry import DocumentRegistry
    from ipo_note.pipeline import extract_pack
    from ipo_note.records import FieldStatus

    settings = _settings(args)
    root = _pack_root(settings, args.pack)
    registry = DocumentRegistry(settings.output_root / "registry.json")
    if not registry.records:
        print("no documents registered yet: run `ingest` first")
        return 1
    documents, problems = extract_pack(registry.records, root, settings.cache_root)
    out: dict[str, dict] = {}
    exit_code = 0
    for doc in documents:
        missing = [k for k, v in doc.records.items() if v.status is FieldStatus.MISSING]
        stated_na = [k for k, v in doc.records.items() if v.status is FieldStatus.NOT_APPLICABLE]
        found = problems.get(doc.doc_id, [])
        print(f"{doc.doc_id}: {len(doc.records)} fields, {len(missing)} missing, {len(stated_na)} printed as NA, "
              f"{len(found)} problems")
        for problem in found:
            print(f"    problem: {problem}")
        exit_code |= 1 if found else 0
        out[doc.doc_id] = {k: v.model_dump(mode="json") for k, v in doc.records.items()}
    target = settings.output_root / "fields.json"
    settings.assert_safe_output(target)
    target.write_text(json.dumps(out, indent=2, ensure_ascii=False), encoding="utf-8")
    problems_file = settings.output_root / "problems.json"
    settings.assert_safe_output(problems_file)
    problems_file.write_text(json.dumps(problems, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"fields written to the run folder ({sum(len(v) for v in out.values())} records)")
    return exit_code


def cmd_run(args: argparse.Namespace) -> int:
    """Facts -> calculations -> policy -> exceptions, from the fields `extract` wrote. Prints the picture a reviewer
    would see first; the run record goes to the profile's run folder."""
    from decimal import Decimal, InvalidOperation

    from ipo_note.calc.inputs import ReviewerInputs
    from ipo_note.config.loader import load_profile
    from ipo_note.ingest.registry import DocumentRegistry
    from ipo_note.pipeline import RunRequest, RunState, assemble, write_outputs
    from ipo_note.records import ExtractedFieldRecord
    from ipo_note.verify.facts import DocumentFields

    settings = _settings(args)
    profile = load_profile(settings)
    registry = DocumentRegistry(settings.output_root / "registry.json")
    fields_path = settings.output_root / "fields.json"
    if not registry.records or not fields_path.is_file():
        print("nothing to run on yet: run `ingest` and `extract` first")
        return 1
    types = {r.doc_id: r.doc_type for r in registry.records}
    raw = json.loads(fields_path.read_text(encoding="utf-8"))
    documents = [DocumentFields(doc_id, types[doc_id], {k: ExtractedFieldRecord.model_validate(v)
                                                       for k, v in records.items()})
                 for doc_id, records in raw.items()]
    problems_path = settings.output_root / "problems.json"
    problems = json.loads(problems_path.read_text(encoding="utf-8")) if problems_path.is_file() else {}

    def amount(text: str | None, label: str, scale: Decimal = Decimal(1)) -> Decimal | None:
        if text is None:
            return None
        try:
            return Decimal(text) * scale
        except InvalidOperation:
            raise SettingsError(f"{label} must be a number, not {text!r}") from None

    crore = Decimal(10) ** 7
    reviewer = ReviewerInputs(
        application_amount=amount(args.application_crore, "--application-crore", crore),
        application_shares=amount(args.application_shares, "--application-shares"),
        bid_price=amount(args.bid_price, "--bid-price"), gmp=amount(args.gmp, "--gmp"),
        existing_issuer_shares=amount(args.existing_shares, "--existing-shares") or Decimal(0),
        issuer_industry=args.industry, issuer_group=args.group)
    state = RunState.model_validate_json(Path(args.state).read_text(encoding="utf-8")) if args.state else RunState()
    reference = None
    if profile.reference is not None:  # the bank's own working, note and deck, read by code on this machine only
        from ipo_note.reconcile.reference import load_reference_set

        try:
            root = _pack_root(settings, args.pack)
        except SettingsError:
            print("reconciliation skipped: pass --pack with the folder the documents were ingested from")
        else:
            reference = load_reference_set(registry.records, root, settings.cache_root)
            if reference.empty:
                print("reconciliation: the pack holds no reference working, note or exposure deck")
    result = assemble(documents, profile, RunRequest(reviewer=reviewer, state=state, board=args.board),
                      records=registry.records, problems=problems, reference=reference)
    folder = settings.output_root / "run"
    settings.assert_safe_output(folder / "run.json")
    written = write_outputs(result, folder)
    from ipo_note.render.xlsx import write_workbook

    settings.assert_safe_output(folder / "working.xlsx")
    book = write_workbook(result, folder, verify=not args.no_excel)
    from ipo_note.render.note import write_note

    settings.assert_safe_output(folder / "note.docx")
    note = write_note(result, folder, pdf=not args.no_excel)
    from ipo_note.render.exreport import write_exception_report

    settings.assert_safe_output(folder / "exception_report.xlsx")
    report = write_exception_report(result, folder, verify=not args.no_excel)

    c, e = result.compliance.summary, result.exception_summary
    print(f"run {result.fingerprint[:12]} · {result.board} · tested at {result.as_of} ({result.as_of_basis})")
    print(f"policy: {c.headline}")
    if c.strictest_condition:
        print(f"  {c.strictest_condition}")
    if c.ceiling:
        print(f"  {c.ceiling}")
    print(f"exceptions: {e.headline}")
    for exc in result.exceptions:
        if exc.needs_attention:
            print(f"  [{exc.severity:8}] {exc.category.label}: {exc.title}")
    if result.reconciliation is not None:
        print(f"reconciliation: {result.reconciliation.headline}")
    print(f"working: {book.path.name} ({book.formula_cells} formula cells) · {book.note}")
    print(f"note: {note.docx.name} · {note.note}")
    print(f"exception report: {report.xlsx.name} · {report.note}")
    print(f"record written to the run folder ({folder.name}/)")
    outputs = [*written, book.path, note.docx, report.xlsx, report.docx]
    outputs += [f for f in (note.pdf, report.pdf) if f is not None]
    trail = _record_in_trail(settings, result, state, outputs, actor=args.actor or _operator(),
                             profile=settings.profile.value)
    if trail != 0:
        return trail
    if any(c is not None and not c.ok for c in (book.parity, report.parity)):
        return 4
    return 0 if e.can_approve else 3


def _operator() -> str:
    import getpass

    try:
        return getpass.getuser() or "operator"
    except Exception:  # noqa: BLE001 - no user name on some service accounts
        return "operator"


def _record_in_trail(settings: Settings, result: RunResult, state: RunState, outputs: list[Path], *,
                     actor: str, profile: str) -> int:
    """Write the gate actions, the run and its files to the audit trail. A run that cannot be recorded fails."""
    from ipo_note.audit.events import record_run, record_state
    from ipo_note.audit.ledger import KEY_NAME, Ledger, LedgerError

    new_key_file = settings.ledger_key is None and not (settings.ledger_dir / KEY_NAME).exists()
    try:
        ledger = Ledger.open(settings)
        added = record_state(ledger, state, actor=actor, run=result.fingerprint)
        added += record_run(ledger, result, actor=actor, profile=profile, outputs=outputs)
        report = ledger.verify()
    except LedgerError as exc:
        print(f"AUDIT TRAIL NOT UPDATED: {exc}", file=sys.stderr)
        return 5
    if new_key_file:
        print(f"audit: created the signing key {settings.ledger_dir / KEY_NAME}: keep a copy somewhere safe; "
              "without it the trail cannot be verified")
    print(f"audit: {len(added)} entries added · {report.describe()}")
    return 0 if report.ok else 5


def cmd_audit(args: argparse.Namespace) -> int:
    from ipo_note.audit.ledger import Ledger, LedgerError

    settings = _settings(args)
    try:
        ledger = Ledger.open(settings, create_key=False)
        if args.audit_command == "show":
            entries = ledger.entries()
            for entry in entries[-args.tail:] if args.tail else entries:
                what = "; ".join(f"{k}={v}" for k, v in entry.detail.items() if v is not None)
                print(f"{entry.seq:>5}  {entry.at:%Y-%m-%d %H:%M:%S}  {entry.actor} · {entry.action.value} · "
                      f"{entry.subject}" + (f"  [{what[:110]}]" if what else ""))
            return 0
        expect = None
        if args.audit_command == "verify" and args.expect:
            count, _, digest = args.expect.partition(":")
            if not count.isdigit() or len(digest) != 64:
                print("error: --expect must look like COUNT:HASH, as printed by `audit head`", file=sys.stderr)
                return 2
            expect = (int(count), digest)
        if args.audit_command == "export":
            target = Path(args.out) if args.out else settings.output_root / "audit_trail.csv"
            settings.assert_safe_output(target)
            report = ledger.export_csv(target, actor=args.actor or _operator())
            print(f"{report.entries} entries written to {target}")
        else:
            report = ledger.verify(expect=expect)
    except LedgerError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 5
    print(report.describe())
    for problem in report.problems:
        print(f"  - {problem.message}" + (" (does not stop new entries)" if problem.benign else ""))
    if args.audit_command == "head" and report.head and report.intact:
        print(f"copy this somewhere the operators cannot write, and check it later with verify --expect:\n"
              f"  {report.entries}:{report.head}")
    return 0 if report.ok else 1


def cmd_leakcheck(args: argparse.Namespace) -> int:
    from ipo_note.guard import leak

    repo = Path(args.repo).resolve() if args.repo else REPO_ROOT
    canaries: list[str] = []
    try:
        settings = _settings(args)
        if settings.private_root is not None:
            canaries = leak.load_canaries(settings.private_root / "canary" / "canaries.txt")
    except (SettingsError, FileNotFoundError, ValueError) as exc:
        if args.require_canaries:
            print(f"leakcheck: canary list unavailable ({exc})")
            return 2
    if not canaries:
        print("leakcheck: no canary list on this machine; checking paths and secret patterns only")
        if args.require_canaries:
            return 2
    scanner = leak.LeakScanner(canaries)
    findings = leak.check_gitignore(repo)
    scopes = ["worktree", "staged", "history"] if args.scope == "all" else [args.scope]
    for scope in scopes:
        if scope == "worktree":
            findings += leak.scan_worktree(repo, scanner)
        elif scope == "staged":
            findings += leak.scan_staged(repo, scanner)
        else:
            findings += leak.scan_history(repo, scanner)
    unique = list(dict.fromkeys(findings))
    blocking = [f for f in unique if f.blocking]
    for f in unique:
        print(("BLOCK " if f.blocking else "CHECK ") + str(f))
    print(f"leakcheck ({', '.join(scopes)}; {len(canaries)} canaries): {len(blocking)} blocking, {len(unique) - len(blocking)} to check by eye")
    return 1 if blocking else 0


def cmd_hooks(args: argparse.Namespace) -> int:
    hooks = REPO_ROOT / ".githooks"
    if not hooks.is_dir():
        print("no .githooks folder")
        return 1
    subprocess.run(["git", "-C", str(REPO_ROOT), "config", "core.hooksPath", ".githooks"], check=True)
    print("git now runs .githooks/pre-commit and .githooks/pre-push in this repository")
    return 0


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    from ipo_note.api.serve import build_app, check_host

    settings = _settings(args)
    host = check_host(args.host)
    app = build_app(settings, office=not args.no_excel)
    print(f"ipo-note API for the {settings.profile.value} profile on http://{host}:{args.port} (this machine only)")
    uvicorn.run(app, host=host, port=args.port, log_level="warning", server_header=False, date_header=False)
    return 0


def cmd_users(args: argparse.Namespace) -> int:
    import getpass

    from ipo_note.api.serve import users_file
    from ipo_note.api.users import add_user
    from ipo_note.graph.actors import Role

    settings = _settings(args)
    path = users_file(settings)
    roles = [r.strip() for r in args.roles.split(",") if r.strip()]
    unknown = [r for r in roles if r not in {x.value for x in Role}]
    if unknown or not roles:
        print(f"error: roles are a comma-separated list of {', '.join(r.value for r in Role)}", file=sys.stderr)
        return 2
    first = getpass.getpass(f"Password for {args.user_id} (at least 12 characters, not shown): ")
    if first != getpass.getpass("The same password again: "):
        print("error: the two passwords differ; nothing was changed", file=sys.stderr)
        return 2
    try:
        add_user(path, args.user_id, args.name, roles, first)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    print(f"{args.user_id} ({', '.join(roles)}) saved to {path}; only a salted hash of the password is kept")
    return 0


# ----------------------------------------------------------------------------------------------- main


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="ipo-note", description="IPO working and IC note copilot")
    parser.add_argument("--version", action="version", version=f"ipo-note {__version__}")
    sub = parser.add_subparsers(dest="command", required=True)

    def with_profile(p: argparse.ArgumentParser) -> argparse.ArgumentParser:
        p.add_argument("--profile", choices=[p.value for p in Profile], help="override IPO_NOTE_PROFILE")
        return p

    doctor = with_profile(sub.add_parser("doctor", help="check the environment"))
    doctor.add_argument("--com", action="store_true", help="also start Excel and Word through COM")
    doctor.set_defaults(func=cmd_doctor)
    with_profile(sub.add_parser("config", help="show profile files and checksums")).set_defaults(func=cmd_config)
    ingest = with_profile(sub.add_parser("ingest", help="register a document pack"))
    ingest.add_argument("--pack", help="folder of input documents")
    ingest.set_defaults(func=cmd_ingest)
    extract = with_profile(sub.add_parser("extract", help="run the code parsers"))
    extract.add_argument("--pack", help="folder of input documents")
    extract.set_defaults(func=cmd_extract)
    run = with_profile(sub.add_parser("run", help="facts, calculations, policy and exceptions for the pack"))
    run.add_argument("--board", choices=["mainboard", "sme"], help="default: the board the documents describe")
    run.add_argument("--application-crore", help="the bank's application in rupees crore (blank: not entered)")
    run.add_argument("--application-shares", help="the application in shares, instead of an amount")
    run.add_argument("--bid-price", help="bid price in rupees (default: the cap of the band)")
    run.add_argument("--existing-shares", help="shares of the issuer the bank already holds")
    run.add_argument("--gmp", help="grey-market premium per share, an unregulated indicator")
    run.add_argument("--industry", help="the issuer's industry, as the bank's exposure report names it")
    run.add_argument("--group", help="the issuer's business group")
    run.add_argument("--state", help="JSON file with the confirmations, decisions and resolutions recorded at the gates")
    run.add_argument("--pack", help="folder of input documents, to reconcile the bank's own working and note with")
    run.add_argument("--no-excel", action="store_true", help="save the working without recalculating it in Excel")
    run.add_argument("--actor", help="who is running this, for the audit trail (default: the signed-in user)")
    run.set_defaults(func=cmd_run)
    audit = sub.add_parser("audit", help="the audit trail")
    audit_sub = audit.add_subparsers(dest="audit_command", required=True)
    verify = with_profile(audit_sub.add_parser("verify", help="check the chain, the signatures and the anchor"))
    verify.add_argument("--expect", help="COUNT:HASH copied earlier from `audit head`; the trail must contain it")
    with_profile(audit_sub.add_parser("head", help="print the count and latest hash, to copy somewhere safe"))
    show = with_profile(audit_sub.add_parser("show", help="list entries"))
    show.add_argument("--tail", type=int, default=20, help="the last N entries (0: all)")
    export = with_profile(audit_sub.add_parser("export", help="write the trail as a CSV, each row with its check"))
    export.add_argument("--out", help="file to write (default: the run folder)")
    export.add_argument("--actor", help="who is exporting")
    audit.set_defaults(func=cmd_audit)
    leakcheck = with_profile(sub.add_parser("leakcheck", help="scan for private values before commit or push"))
    leakcheck.add_argument("--scope", choices=["worktree", "staged", "history", "all"], default="worktree")
    leakcheck.add_argument("--repo", help="repository to scan (default: this one)")
    leakcheck.add_argument("--require-canaries", action="store_true", help="fail if the private canary list is missing")
    leakcheck.set_defaults(func=cmd_leakcheck)
    sub.add_parser("hooks", help="install the git hooks").set_defaults(func=cmd_hooks)
    serve = with_profile(sub.add_parser("serve", help="start the API for the screens, on this machine only"))
    serve.add_argument("--host", default="127.0.0.1")
    serve.add_argument("--port", type=int, default=8000)
    serve.add_argument("--no-excel", action="store_true", help="render without recalculating in Excel and Word")
    serve.set_defaults(func=cmd_serve)
    users = with_profile(sub.add_parser("users", help="the people who may sign in"))
    users_sub = users.add_subparsers(dest="users_command", required=True)
    add = with_profile(users_sub.add_parser("add", help="add a user, or set a new password; asks for it, never echoes"))
    add.add_argument("user_id")
    add.add_argument("--name", required=True)
    add.add_argument("--roles", required=True, help="comma-separated: operator,reviewer,preparer,checker,approver,auditor")
    users.set_defaults(func=cmd_users)
    return parser


def main(argv: list[str] | None = None) -> int:
    _utf8_console()
    args = build_parser().parse_args(argv)
    try:
        return int(args.func(args))
    except SettingsError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
