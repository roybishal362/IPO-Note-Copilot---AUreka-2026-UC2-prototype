# IPO Note Copilot: setup and walkthrough

This guide takes you from a fresh download to an approved investment committee note, one step at a time. It uses
the demo document pack in the repository. Every name, figure and document in the demo is synthetic.

You need about 10 minutes for the setup and 10 minutes for the walkthrough.

## 1. What you need

* **Python 3.12** ([python.org](https://www.python.org/downloads/)). Check with `python --version`.
* **Node.js 20 or later** ([nodejs.org](https://nodejs.org/)). Check with `node --version`.
* **Git** ([git-scm.com](https://git-scm.com/)), or download the source zip and unpack it.
* No API key. The AI summary is switched off by default and everything else works without it (section 5 shows how to
  switch it on).
* Optional, Windows only: **Microsoft Excel and Word**. With them, Excel recalculates every formula in the workbooks
  and Word makes PDF copies of the documents (section 6).

The commands below are for Windows (PowerShell or Git Bash). On macOS or Linux, write `.venv/bin/` wherever you see
`.venv/Scripts/`.

## 2. Set it up (once)

Open a terminal and run the commands below. If you have the source zip instead of Git, unpack it, open the
terminal in the unpacked folder (the one that contains `README.md`) and skip the first two lines.

```bash
git clone https://github.com/roybishal362/IPO-Note-Copilot---AUreka-2026-UC2-prototype.git
cd IPO-Note-Copilot---AUreka-2026-UC2-prototype

python -m venv .venv
.venv/Scripts/python -m pip install -r requirements.lock -e ".[dev]"
cp .env.example .env
```

The install downloads the Python packages and takes about 5 minutes.

## 3. Start it (every time)

You need two terminals, both in the project folder.

**Terminal 1, the engine and API** (port 8000):

```bash
.venv/Scripts/python -m ipo_note serve --profile demo --no-excel
```

Leave it running. (`--no-excel` skips the Excel check; leave it out if Excel is installed. See section 6.)

**Terminal 2, the desk** (port 3000):

```bash
cd web
npm ci
npm run dev
```

`npm ci` is needed only the first time (about 2 minutes). Then open **http://localhost:3000** in your browser.

## 4. Walkthrough: one IPO from documents to an approved note

The demo has six people. Each one can do only what their role allows, and every action is written to the audit trail
under their name.

| Person | Role | Does |
|---|---|---|
| Omar Khan | Operations | Starts runs |
| Ben Thomas, Asha Menon | Reviewers | Confirm documents (gate G0) and settle findings (gate G1). Asha also prepares the sign-off |
| Ravi Iyer | Checker | Checks the version (gate G2) |
| Meera Shah | Approver | Approves the version for the committee (gate G2) |
| Zoe Lal | Auditor | Reads everything, changes nothing |

To change person, click your initials at the top right, sign out, and choose the next person.

### Step 1. Sign in as Omar

Click **Omar Khan**.

![Sign-in page with the six demo people](screens/00-sign-in.png)

### Step 2. Start a run

On **IPO runs**, click **New run**. Choose the **demo-optics** pack, leave the board on **Read from documents**, and
click **Start run**.

![The Start a run dialog](screens/00b-new-run.png)

The engine registers the four documents (each with its SHA-256 checksum and data class) and stops at gate G0. Nothing
is read yet.

### Step 3. Gate G0: confirm the documents and the policy (as Ben)

Sign in as **Ben Thomas**. Open the run from **IPO runs** and go to **Documents & policy**.

![Gate G0: confirm the documents and the policy](screens/02-g0-confirm.png)

1. Check each document: what it is, and its class. Only documents classed **public** may ever reach a model.
2. Click **Confirm all as read** (or confirm each document one by one).
3. In the panel on the right, check the policy version and the bank figures, then click
   **Confirm and read the documents**.

The engine now reads every field from the documents (376 in the demo), works out every figure and tests every rule
of the policy. This takes about a second. The run moves to gate G1.

### Step 4. Gate G1: settle the findings (as Asha)

Sign in as **Asha Menon** and open the run. Go to **Findings**.

![Gate G1: findings, each with its evidence](screens/03-findings.png)

1. Click **Reviewer inputs** and enter the figures only the bank knows:
   * Application amount: **₹75 crore**
   * Days the application money is blocked: **6**
   * Deposit rate on the placed portion: **6.50%**

   Save with a short reason (for example: "Agreed with the Head of Treasury"). The engine recalculates, and the
   limit rules that were waiting for the amount are now tested.
2. Settle the three critical findings. Click each one, read the evidence, then:
   * **Single borrower exposure**: click **Record decision**, choose **Compliant**, and write the reason (for
     example: "Credit team confirmed no existing exposure to the issuer").
   * **Group borrower exposure**: the same, for the issuer's group.
   * **Post-issue market capitalisation: breached**: click **Accept as a deviation** and write the reason (for
     example: "Goes to the committee; the CFO may approve the deviation").
3. Click **Complete review**. Write why the remaining major findings can stay open, and confirm.

**Compliance** shows every rule with its clause, inputs and result. **Working** shows every field with the page it
was read from.

![Compliance: every rule tested](screens/04-compliance.png)

When you complete the review, the engine writes version 1: the Excel working, the IC note and the exception report.

### Step 5. Read the IC note

Go to **IC note**. Every line carries a label:

* **F**: a fact, with its source (click the number to open the page and line).
* **C**: a calculation (a live formula in the Excel working).
* **R**: a reviewer's entry.
* **AI**: the parts a model drafted: In brief and Key risks for the committee (only when the AI steps are on; see section 5).

![The IC note](screens/06-note.png)

The two boxes at the top give the policy outcome and the open findings. A breach shows in red.

### Step 6. Gate G2: three people sign the same files

Each signature covers the SHA-256 checksum of the whole set of files, so everyone signs exactly the same version.

1. As **Asha**: go to **Sign-off & audit** and click **Submit for checking**.
2. Sign in as **Ravi Iyer**: open the run, go to **Sign-off & audit** and click **Pass**.
3. Sign in as **Meera Shah**: open the run, go to **Sign-off & audit** and click **Approve for the committee**.

Any of them can click **Return to the preparer** with a reason instead. Someone who decided anything at gate G1
cannot check or approve: the screen shows who is barred.

![Gate G2: prepared, checked and approved](screens/07-signoff.png)

### Step 7. Download the files

On **IC note**, click **Download**. On **Sign-off & audit**, use **IC note** and **Working**. You get the Word note,
the Excel working (every calculation is a formula you can click) and the exception report.

### Step 8. Check the audit trail (as Zoe)

Sign in as **Zoe Lal** and open **Audit trail**. Choose the run in the filter to see only its entries. Every entry
carries the hash of the one before and is signed with the desk's key. **Verify again** re-checks the whole chain.

![The audit trail, filtered to one run](screens/08-audit.png)

**Policy & parameters** shows every rule with its clause, the limits in rupees today, and what a model may see.

## 5. Switch on the AI steps (optional)

Three AI steps use public documents only, and code checks each answer before it is used:

* a **second reader** reads 12 key issue terms again and confirms or questions code's values (shown at G1 under
  **AI cross-check** only if it differs; it never changes a value);
* the **In brief** paragraph: every figure is checked against the facts;
* a **risk brief** for the committee: each point quotes the risk factors it cites and may not add a consequence they
  do not state.

If a check fails, that answer is dropped and the note keeps the issuer's own words.

1. Create a free API key at [console.groq.com](https://console.groq.com/keys).
2. Open `.env` in the project folder. Paste the key after `GROQ_API_KEY=` and change the mode line to
   `IPO_NOTE_LLM_MODE=groq`. The lines `IPO_NOTE_AI_SECOND_READER=on` and `IPO_NOTE_AI_RISKS=on` (already in
   `.env.example`) switch on the other two steps; if your `.env` is older, add them.
3. Stop the API (Ctrl+C in terminal 1) and start it again.

The top right of the desk now shows **Narrator: Groq**. Run a new IPO through gate G1: the note's executive summary
gets the **In brief** line, labelled **AI**, with the model's name and how many figures were checked. The audit trail
records the call: model, tokens and outcome.

![The In brief line, labelled AI](screens/06b-note-brief.png)

The note also gets a **Key risks for the committee** section, and the version gains an `ai_checks.json` file with
what the second reader found. Only the demo pack's public, synthetic text is sent (three calls, about 5,000 tokens per
run). To switch it off again, set
`IPO_NOTE_LLM_MODE=off`.

## 6. The Excel check (optional, Windows with Microsoft Office)

Start the API without `--no-excel`:

```bash
.venv/Scripts/python -m ipo_note serve --profile demo
```

Each new version is then recalculated in Excel, and every cell the engine also calculated is compared with the engine's own value. If
any cell disagrees, the version is refused. Word also makes PDF copies of the note and the report.

## 7. Run the tests

```bash
.venv/Scripts/python -m pytest
```

840 tests. On a fresh download, 14 of them skip themselves because they need the bank's private data pack. No test
calls a model.

## 8. If something goes wrong

| What you see | What to do |
|---|---|
| `python` is not found, or the version is not 3.12 | Install Python 3.12. On Windows you can also use `py -3.12 -m venv .venv` |
| The desk loads but shows an error | Terminal 1 (the API) must be running |
| `npm ci` fails | Install Node.js 20 or later |
| A port is already in use | Close the other program that uses port 8000 or 3000 |
| The top right says **Model use: off** | Normal: the AI summary is off by default (section 5) |
| A run shows **Failed** | Open its **Overview** for the reason, then start a new run |

For how it works inside (architecture, controls, data handling), see the [README](../README.md).
