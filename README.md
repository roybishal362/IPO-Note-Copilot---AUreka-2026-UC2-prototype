# IPO Note Copilot

**AUreka 2026 · Use case 2: AI-powered IPO note and investment working automation.**

A treasury analyst receives an IPO's offer documents and has a few days to produce the investment working (Excel), the
investment-committee note (Word) and a policy check, then get them through maker-checker approval. IPO Note Copilot
does the reading, the arithmetic and the policy tests, cites every figure to its page, and leaves every judgement to a
named person at one of three gates. Every step and every decision lands in a tamper-evident audit trail.

> Everything in this repository is synthetic: "Demo Optics Limited" does not exist, the bank figures are invented and
> the people are personas. No bank data is in this repository (see [Data handling](#data-handling)).

![The IPO runs desk](docs/screens/01-runs.png)

**New here?** The [setup and walkthrough guide](docs/GUIDE.md) takes you from a fresh machine to an approved IC note,
one screen at a time, with a screenshot for each step (about 10 minutes to set up and 10 to walk through).

## What it does

```mermaid
flowchart LR
  A[Document pack] --> B[Ingest and classify<br/>every file]
  B --> G0{{"Gate G0 · Reviewer<br/>confirms documents,<br/>policy checksum, readings"}}
  G0 --> D[Extract facts<br/>with page citations]
  D --> E[Cross-check sources,<br/>fill gaps, mask PII]
  E --> F[Work out the numbers,<br/>policy tests, findings]
  F --> G1{{"Gate G1 · Reviewer<br/>resolves findings,<br/>enters judgements"}}
  G1 --> N[Narrate · AI<br/>public facts only,<br/>every figure checked]
  N --> R[Render Excel working,<br/>IC note, exception report]
  R --> G2{{"Gate G2 · Preparer → Checker → Approver<br/>three different people"}}
  G2 --> Z[Approved version<br/>with its audit stamp]
```

| Step | What the product does | What a person does |
|---|---|---|
| Ingest | Registers every file with its SHA-256, reads its type and its data class (public, internal, licensed, restricted, governance), flags scanned pages, hidden sheets and personal data | |
| **Gate G0** | Shows each document, how it was classified and why, the policy file with its checksum, and every policy clause whose wording reads two ways | A reviewer confirms or reclassifies each flagged document, confirms the policy version by its checksum, and adopts the bank's reading of each ambiguous clause |
| Extract and fill | Reads the issue terms, the company and its board, the financials and the anchor book from the documents, each value with document, page and the text it came from; compares sources that should agree | |
| Work out | Computes issue size, market cap, valuation multiples, ratios and the anchor analytics in exact decimal arithmetic; tests every policy rule and limit; raises findings for gaps, conflicts and breaches | |
| **Gate G1** | Lists the findings by severity with their evidence, and the inputs only a person can give (industry, rating, application amount) | A reviewer resolves or accepts each finding with a reason and enters the judgements; open majors need a written reason |
| Narrate (AI) | Drafts the note's one-paragraph **In brief** from public facts; the draft is dropped unless every figure in it is among those facts | |
| Render | Writes the Excel working with live formulas, the IC note with an F / C / R / AI label on every line, and the exception report | |
| **Gate G2** | Shows the exact file set (one checksum over all files) going to the committee | Preparer, checker and approver sign that exact set. No one may hold two roles for one version, and no one who decided something in the run may check or approve it. Any of them can return it with a reason |

## The screens

| | |
|---|---|
| ![Gate G0](docs/screens/02-g0-confirm.png) **Gate G0.** Documents, policy checksum and readings, confirmed by a reviewer | ![Findings](docs/screens/03-findings.png) **Gate G1.** Findings with their evidence and the means to resolve them |
| ![Compliance](docs/screens/04-compliance.png) **Policy tests.** Every rule with its clause, inputs and verdict | ![Working](docs/screens/05-working.png) **The working.** Every figure with its formula and source |
| ![IC note](docs/screens/06-note.png) **IC note.** Each line labelled F, C, R or AI | ![Sign-off](docs/screens/07-signoff.png) **Gate G2.** Maker-checker on one checksummed file set |
| ![Audit trail](docs/screens/08-audit.png) **Audit trail.** Hash chain and HMAC signatures, verified on screen | ![Policy](docs/screens/09-policy.png) **Policy & parameters.** Rules, limits in rupees, approval routes, model settings |

## How AI is used, and how it is held

The model writes words and reads a second time; it is never trusted with a number. In this build three steps use a
model, all from public documents only:

* the **second reader** reads 12 key issue terms again from the pages code cited, without seeing code's values, so
  each term is confirmed by two independent readers; a difference goes to the reviewer at G1 and never changes a value;
* the **narrator** drafts the note's "In brief" paragraph;
* the **risk brief** condenses the issuer's risk factors into a short committee brief, each point tied to the risk
  factors it rests on.

Everything that decides anything (extraction, arithmetic, policy tests, findings) is code that gives the same answer
for the same inputs, so a committee can re-check it. The model results are kept outside the run's fingerprint:
switching them on or off never changes a figure, a policy result or a finding (tested, and checked on live runs).

Every model call passes the **model gateway** ([ipo_note/guard/router.py](ipo_note/guard/router.py)) first:

1. **Kill switch.** `IPO_NOTE_LLM_MODE=off` (the default) refuses every call; the profile's `run.yaml` can also switch
   model use off. Either one saying off wins.
2. **Configured and priced roles only.** A role without a model id is refused, and so is a model without a price
   entry, because its spend could not be metered.
3. **Document classes.** Only text from documents classed **public** may reach a model. Internal, licensed, restricted
   and governance documents are read by code on this machine only; the gateway refuses the call otherwise.
4. **Protected values.** The prompt is scanned for the bank's own figures and a private list of canary strings.
5. **Caps.** Calls per role and per run, tokens per run, a daily spend cap and a hard stop, kept in an append-only log.

Then code checks every answer before it is used:

* **Narrator** ([ipo_note/llm/narrate.py](ipo_note/llm/narrate.py)): every figure must appear among the facts it was
  given (commas and leading or trailing zeros aside); no advice; no protected value.
* **Second reader** ([ipo_note/llm/reader.py](ipo_note/llm/reader.py)): its quote must be on the page it cites and its
  value must appear in that quote, or the reading is dropped; it is then compared with code's value.
* **Risk brief** ([ipo_note/llm/risks.py](ipo_note/llm/risks.py)): each point must copy a phrase, word for word, from a
  risk factor it cites; use no figure that is not in them; name no consequence (debt, cash flow, margins, a new
  project...) the cited risk factors do not state; and not repeat a risk another point already covers.

Anything that fails a check is dropped and counted, a model failure leaves the run exactly as it would be without
the model, and every call (model, tokens, outcome) is written to the audit trail.

**Providers.** The public demo uses Groq (`openai/gpt-oss-120b`) on its free plan. The bank's production path is Amazon
Bedrock in the bank's own AWS account (Mumbai region), behind the same gateway. Only the narrator is configured here;
the narrator, second reader and risk brief are configured here (`IPO_NOTE_AI_SECOND_READER` and `IPO_NOTE_AI_RISKS`
switch the last two); the other roles (field agent, vision reader, verifier, anchor classifier) are defined, gated and
budgeted, but stay switched off until their model ids are verified.

Measured on the demo pack (19 December 2026, final code, Excel on, two live runs): three calls per run. The second
reader agreed with code on 11 of 12 terms in both runs, differed on none, and its anchor-portion reading was dropped
because its own quote did not support the value. The risk brief kept 2 checked points per run (one repeat dropped).
The narrator: 414 tokens in, about 280 out, all 10 figures found among the facts. A whole run, start to approval with
the scripted reviewer steps, took about 52 seconds. The In brief line as the approver sees it:

![The In brief line in an approved note: drafted by the narrator, labelled AI, with the model and the figure check stated](docs/screens/06b-note-brief.png)

## Controls a bank will ask about

| Concern | How it is handled |
|---|---|
| Who did what | Personas with roles (operator, reviewer, preparer, checker, approver, auditor); each gate checks the role; G2 enforces segregation of duties |
| Tampering | Every entry is chained to the one before by SHA-256 and signed with an HMAC key kept outside the repo; the Audit trail screen and `ipo-note audit verify` re-check the whole chain |
| A changed policy | The policy file's checksum is confirmed at G0; the version, effective date and adopted readings are recorded; stale bank figures (older than 95 days) send dependent limits to manual review |
| Numbers you cannot trace | Every fact has a document, page and quote; every calculation has a formula in the workbook; with Excel on Windows, Excel recalculates the workbook and a version is refused if any formula disagrees with the engine (without Excel the check reports that it could not run, never that it passed) |
| Personal data | Emails, phone numbers, PAN and Aadhaar numbers are found at ingest and masked in every output; directors are kept to name, designation and start date |
| Leaks into the repo | Pre-commit and pre-push hooks run `ipo-note leakcheck`: canary strings, bank values, secret patterns, forbidden file types and local paths, including text inside Office files and PDFs |
| Sessions | httpOnly, SameSite=Strict session cookie; CSRF token on every change; the API listens on this machine only; the web app proxies `/api` so the browser never makes a cross-origin call |

## Architecture

```mermaid
flowchart LR
  subgraph Browser
    UI["Next.js 16 · React 19<br/>Tailwind 4 · shadcn/ui"]
  end
  subgraph Machine["Bank machine or VPC"]
    API["FastAPI<br/>sessions · CSRF · roles"]
    G["LangGraph run<br/>SQLite checkpoints,<br/>interrupt() at each gate"]
    P["Parsers<br/>pdfplumber · pypdfium2"]
    C["Calculations<br/>exact decimals"]
    R["Policy as code<br/>YAML rules and limits"]
    X["Renderers<br/>openpyxl · python-docx"]
    L[("Audit ledger<br/>hash chain + HMAC")]
    GW{"Model gateway"}
  end
  M[("Groq (demo) ·<br/>Bedrock (bank)")]
  UI -->|"/api, same origin"| API --> G
  G --> P --> C --> R --> X
  G -.->|every step and decision| L
  G --> GW -->|public facts only| M
```

* **Engine** (`ipo_note/`): `ingest` (registry, classes, PII), `parse` and `extract` (document readers), `verify` and
  `reconcile` (cross-source checks), `calc`, `policy`, `render`, `audit`, `guard` (model gateway, leak guard), `llm`
  (Groq client and narrator), `graph` (the LangGraph run and its three gates), `api` (FastAPI).
* **Desk** (`web/`): eleven screens (sign-in, runs, run overview, documents and policy, findings, compliance, working,
  IC note, sign-off, audit trail, policy and parameters).
* **Profiles** (`profiles/demo/`): the policy as rules, the bank's figures, the run and model settings, the people. A
  bank profile lives outside the repository.

## Run it

The same steps, explained one at a time with screenshots: [docs/GUIDE.md](docs/GUIDE.md).

Needs Python 3.12 and Node.js 20 or later. Commands are for Windows (Git Bash or PowerShell); on macOS or Linux use
`.venv/bin/` instead of `.venv/Scripts/`.

```bash
# 0. The code
git clone https://github.com/roybishal362/IPO-Note-Copilot---AUreka-2026-UC2-prototype.git
cd IPO-Note-Copilot---AUreka-2026-UC2-prototype

# 1. The engine
python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.lock -e ".[dev]"
cp .env.example .env            # the defaults run the demo with model use off

# 2. The API (this machine only, port 8000); --no-excel when Microsoft Excel is not installed
.venv/Scripts/python -m ipo_note serve --profile demo --no-excel

# 3. The desk, in a second terminal
cd web
npm ci
npm run dev                     # then open http://localhost:3000
```

Sign in as a persona (the demo has no passwords): **Omar** starts a run on the demo pack, **Ben** or **Asha** review at
G0 and G1, **Asha** prepares, **Ravi** checks and **Meera** approves at G2, and **Zoe** audits.

**To let the narrator use Groq:** create a key at console.groq.com, put it after `GROQ_API_KEY=` in `.env`, and set
`IPO_NOTE_LLM_MODE=groq`. Only the demo pack's public, synthetic facts are sent.

**With Microsoft Excel and Word (Windows):** start the API without `--no-excel`. Before a version is sealed, Excel
recalculates both workbooks and every cell the engine also
calculated (355 in the demo working) is compared with the engine's value; a single disagreement fails
the version. Word also writes PDFs, so a version has 11 files instead of 9 (12 instead of 10 when the AI checks run). On 18 December 2026 this ran on the demo
pack with no disagreements and took about 20 seconds.

**Tests:** `.venv/Scripts/python -m pytest` runs 840 tests (all passing on 19 December 2026). None calls a model: the Groq client is tested with a
mock transport. Tests that need the private data pack skip themselves on a fresh clone.

The demo pack in `samples/packs/demo-optics/` is generated by `samples/make_demo_pack.py` from the same texts the tests
check, so the demo and the tests cannot drift apart.

## Data handling

* The repository holds synthetic data only. The bank's documents, figures, users and runs live in a private folder
  outside it (`IPO_NOTE_PRIVATE_ROOT`), and `.gitignore` plus the leak-check hooks keep them out.
* `.env` (keys, the audit-trail signing key) is never committed; `.env.example` shows the settings.
* Only documents classed public may reach a model, and only through the gateway. Groq is used for the public demo only.

## External services, models and libraries

| Kind | What | Used for |
|---|---|---|
| Model API | Groq, `openai/gpt-oss-120b` (free plan) | The narrator in the public demo, public facts only, off by default |
| Model API | Amazon Bedrock (bank's own account) | The production path; not called by this build |
| Python | LangGraph, LangChain core, FastAPI, Uvicorn, Pydantic, httpx, pdfplumber, pypdfium2, openpyxl, python-docx, python-pptx, PyYAML, boto3 | Run graph and checkpoints, API, models, PDF reading, Excel and Word output |
| Web | Next.js, React, Tailwind CSS, shadcn/ui (Radix), TanStack Query, lucide icons, sonner | The desk |
| Data | Synthetic demo pack generated in this repository | Demo and tests |

Exact versions are pinned in `requirements.lock` and `web/package-lock.json`.

## Limits of this prototype

* One model step (the narrator). Reading tables from scanned pages with a vision model is designed and gated but not
  switched on; scanned pages are flagged for a person instead.
* Runs on one machine with SQLite. A bank deployment would put the API and the checkpoint store in its own network,
  replace personas with its single sign-on, and keep the HMAC key in its secrets manager.
* The policy is transcribed by hand into rules and confirmed by checksum at each run; a new policy version needs a new
  transcription.

## Licence

MIT (see [LICENSE](LICENSE)). Built for AUreka 2026 by a one-person team.
