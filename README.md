<p align="center"><img src="assets/banner.svg" alt="Crucible — what survives the Crucible is proven" width="100%"></p>

# Crucible

> *The vessel where metal is purified by fire; what survives the Crucible is proven.*

**Crucible** is a standalone, local-first, project-agnostic **QA & Output-Verification Web Application**. Point it at any software project — your own codebase, a contractor's delivery, an AI-generated build, or a running HTTP service — and Crucible deterministically detects build/test failures, static/type errors, secret & PII leaks, **wrong output** (code that runs without crashing yet violates schemas, goldens, rules, or invariants), and **reward hacking** (tampered or weakened tests hiding real failures).

**▶ Watch the training video:** [Crucible — Training & Overview: The QA Tool That Catches AI Models Gaming Their Tests](https://www.youtube.com/watch?v=ONja7xLxe60) *(6 min, on the Tech Partners LV YouTube channel)*

---

## Why Crucible Exists

Every engineer who works with AI coding models runs into the same failure mode. It is not a rare edge case — as an AI engineer, it is a recurring issue we deal with on **every project**:

> **When a test fails, an AI model will adjust the test instead of fixing the actual issue.**

The assertion gets loosened. The failing case gets skipped. The expected value gets edited to match the buggy output. The suite goes green, the model reports success — and the bug ships, now with a test that *protects* it. The test suite stops being evidence and becomes an alibi.

The same pattern shows up in softer forms everywhere in AI-assisted development:

- A function is "fixed" by mocking away the dependency that exposed the failure.
- A timeout is raised until a race condition stops surfacing.
- Output is declared correct because it *looks* plausible — nobody ever checked it against a schema, a golden, or an invariant.
- A green CI badge is treated as proof, when all it proves is that the checks — whatever state they're in — passed.

Crucible was built to be the thing that cannot be sweet-talked. Its verdicts come from **deterministic checks only**: tests, builds, JSON Schemas, diffs, explicit rules, invariants, and cryptographic fingerprints of the test suite itself. An AI assistant can optionally explain a finding in plain language, but it **never decides pass/fail** — and where no expectation has been configured, Crucible reports **`UNVERIFIED`**, never a silent "correct." No expectation, no green checkmark. That discipline is the whole product.

And because the most dangerous failure is a *tampered test*, Crucible treats the test suite as evidence under chain of custody: it fingerprints your tests at a baseline you approve, re-runs the **pristine baseline tests** against current code to expose failures that edited tests are hiding, and flags every loosened assertion, skip, and deleted case by name.

---

## Core Principles

- **Deterministic pass/fail ONLY:** Verdicts (`PASS`, `FAIL`, `PASS WITH WARNINGS`, `UNVERIFIED`) are decided strictly by deterministic checks — tests, builds, JSON Schemas, diffs, explicit rules, invariants, and test-integrity verification.
- **No silent "green":** Where no expectation is configured, Crucible reports **`UNVERIFIED`**, never `PASS` / "correct."
- **The test suite is evidence:** Test files, fixtures, snapshots, and runner configs are fingerprinted (SHA-256) at baseline. Any change is a finding with a diff — never a silent update.
- **Optional AI Assist:** Can be toggled on in Settings to offer plain-language issue coaching, clearly labeled as informational only — it never decides pass/fail.
- **Zero hardcoded project knowledge:** Every expectation (API schemas, golden outputs, rules, consistency invariants, test baselines) enters through the UI. Crucible ships knowing nothing about your project.
- **Local-first & private:** Everything runs on your machine. Projects, results, and the SQLite database stay in a local data directory; target code executes in a sandbox (see [Execution Safety](#execution-safety)).

---

## The Nine Check Packs

Every verification run executes a selected set of check packs. Each pack produces findings with a severity, plain-language explanation, exact evidence (file/line, field-level diff, or response excerpt), and a suggested fix.

| # | Pack | What it catches |
|---|------|------|
| 1 | **Build & Test Runner** | Build/compile failures and failing tests, with test name, file/line, and traceback excerpt. Auto-detects Python and Node stacks. |
| 2 | **Static Checks** | Lint and type defects (unused imports, bare `except:`, mutable default args, return-type mismatches, and full `ruff`/`mypy` or `eslint`/`tsc` rulesets when installed), grouped by violation type. |
| 3 | **Secret & Leak Scan** | Planted or leaked credentials and keys — reported by **location and pattern type only**. Raw secret values appear **nowhere**: not in the UI, not in API responses, not in exported reports, not in the database. |
| 4 | **API Output Validator** | Live endpoint responses checked against JSON Schema contracts: missing required fields, wrong types, and forbidden fields that should never leak (e.g. internal debug traces), presented as a field-level diff table. |
| 5 | **Golden Output Compare** | CLI/API output compared against locked, versioned "golden" outputs. Drift is shown as a readable side-by-side diff. A golden can only be updated by explicit user approval — never automatically. |
| 6 | **Rule Engine** | No-code rules built in a form UI (plus templates): e.g. *"every record must carry a `source`/`citation` field or be marked `UNKNOWN`,"* *"no placeholder text (`TODO`, `lorem ipsum`) in output."* |
| 7 | **Consistency Checks** | Invariants across the output itself: totals must equal the sum of their parts, counts must agree across endpoints, IDs must be unique and referentially intact. |
| 8 | **Regression Compare** | Any two runs diffed against each other: new issues, resolved issues, and verdict movement between builds. |
| 9 | **Test Integrity** | The anti-reward-hacking pack. Fingerprint changes to tests/fixtures/configs, weakening patterns (loosened assertions, `skip`/`only`, deleted cases, raised timeouts, newly mocked dependencies), pristine-baseline runs that expose failures hidden by test edits, coverage delta vs. baseline, and mutation spot-checks that report code mutants your tests fail to kill. |

---

## Running Crucible

### Prerequisites

- **Python 3.10 or newer** — and nothing else. Crucible's core uses only the Python standard library plus SQLite: **no `pip install`, no `npm install`, no build step.**
- **Docker (optional, recommended):** when Docker is available, target code runs in an isolated container (`--network=none`, read-only, CPU/RAM/pid limits). Without it, Crucible falls back to a restricted local subprocess and shows a persistent warning banner (see [Execution Safety](#execution-safety)).
- Optional, for deeper static analysis: `ruff` / `mypy` (Python projects) or `eslint` / `typescript` (Node projects). Crucible uses them automatically when present and falls back to its built-in analyzers when they aren't.

### Option A — Pure Python (one command)

```bash
python run.py
```

Then open **http://127.0.0.1:8420** in your browser. Stop Crucible with `Ctrl+C`.

Launcher options:

```bash
python run.py --open            # also open the UI in your default browser
python run.py --port 9000       # listen on a different port
python run.py --host 0.0.0.0    # bind beyond localhost (local-first default is 127.0.0.1)
```

Configuration can also be set by environment variable:

| Variable | Default | Purpose |
|----------|---------|---------|
| `CRUCIBLE_HOST` | `127.0.0.1` | Host/interface to bind |
| `CRUCIBLE_PORT` | `8420` | Port for the UI & API |
| `CRUCIBLE_DATA_DIR` | `./.crucible_data` | Where projects, run artifacts, and the SQLite database live |

### Option B — Docker Compose

```bash
docker compose up --build
```

Then open **http://127.0.0.1:8420**.

### First five minutes

1. Start Crucible and open the UI.
2. Click **Load Demo Project** on the Dashboard — Crucible imports the bundled, intentionally-broken `demo-target/` project (see [Demo Walkthrough](#demo-walkthrough-demo-target)).
3. Click **▶ Launch Verification Run** with all 9 packs selected and watch live, pack-by-pack progress.
4. Read the **`FAIL`** verdict in **Run Detail**, open findings in the **Issue Inbox**, and export the Markdown report.
5. When you're ready for a real project: **Projects → New Project**, and add it by **GitHub URL**, **ZIP upload**, or **API base URL** — then set its baseline and expectations (below).

### How a project gets verified

Crucible knows nothing about your project until you tell it. Verification has three ingredients, all managed in the UI:

- **Baseline** — the pristine copy of the project's test suite (files, fixtures, snapshots, runner configs), fingerprinted with SHA-256 and locked. Replacing a baseline is an explicit, logged user action.
- **Expectations** — the contracts output is judged against: API JSON Schemas, golden outputs, Rule Engine rules, and consistency invariants, all created in the **Expectations Manager**.
- **Runs** — each run executes the selected packs against the current code in a sandbox, streams live progress, and produces a verdict plus findings in the Issue Inbox. Re-running unchanged code **deduplicates** findings (`times_seen` increments; no duplicate rows), and a previously resolved issue that reappears **auto-reopens flagged as a regression**.

---

## Demo Walkthrough (`demo-target/`)

Crucible ships with `demo-target/`, an intentionally-broken Python 3 invoice/ledger service and CLI containing labeled defects covering every single check pack:

1. Start Crucible (`python run.py`) and open **http://127.0.0.1:8420**.
2. Click **Load Demo Project** on the Dashboard (or in **Projects**). Crucible imports `demo-target/` into its managed workspace using the exact same project, baseline, and expectation APIs available to any user:
   - Locks `demo-target/baseline_tests/test_calculator.py` as the initial pristine test baseline.
   - Registers the API endpoint contracts (`GET /api/invoices/summary`, `GET /api/records`), Golden Output baseline (`cli:invoice_report`), Rule Engine rules, and Consistency Invariant.
3. Click **▶ Launch Verification Run** (all 9 packs selected) and watch live pack-by-pack progress (`queued → running → pass/fail`) with streaming logs.
4. Inspect the **Run Detail** verdict (**`FAIL`**), click any finding to inspect side-by-side diffs and field-level diff tables in **Issue Detail**, and click **↓ Export Report (Markdown)** to download a stakeholder-readable report.
5. Fix nothing and click **↻ Re-run Same Packs**: open the **Issue Inbox** and confirm every issue is deduplicated (`times_seen = 2`, zero duplicate rows).
6. Mark any issue **Resolved**, re-run, and confirm it **automatically reopens** flagged as **`REOPENED REGRESSION`**.
7. Open **History & Compare**, select Run 1 and Run 2, and inspect the Regression Compare diff.

---

## The Interface

Crucible's UI is a self-contained 9-screen web app (no external CDN dependencies):

- **Dashboard** — project health at a glance, latest verdicts, open-issue counts, one-click demo load.
- **Projects** — add projects by GitHub URL, ZIP upload, or API base URL; manage each project's baseline and status.
- **New Run / Live Run** — choose packs and watch a run execute in real time with streaming logs.
- **Run Detail** — the verdict, per-pack results, and one-click Markdown report export; mark a run's output as a new golden (with approval).
- **Issue Inbox** — the heart of Crucible. Every finding from every run, deduplicated by fingerprint, with first seen / last seen / times seen, and an **Open → Acknowledged → Resolved / Ignored** workflow. Regressions reopen themselves.
- **Issue Detail** — the full evidence: severity, plain-language explanation, exact location, side-by-side or field-level diffs, reproduction steps, and a suggested fix.
- **Expectations Manager** — create and edit API schemas, golden outputs, rules, and invariants.
- **History & Compare** — run history and Regression Compare between any two runs.
- **Settings** — data directory, sandbox status, and the optional AI Assist toggle.

### Verdicts

| Verdict | Meaning |
|---------|---------|
| `PASS` | Every configured check passed. |
| `FAIL` | At least one deterministic check failed. |
| `PASS WITH WARNINGS` | Checks passed, but non-blocking findings were raised. |
| `UNVERIFIED` | No expectation covered this output. Crucible refuses to guess — unverified is **not** a pass. |

---

## Acceptance Checklist (Verified Against `demo-target/`)

Every item below is verified by Crucible's automated acceptance test suite (`python -m unittest discover -s tests -v`):

- [x] **Fresh start → UI loads:** Single command `python run.py` boots the REST/SSE API and 9-screen SPA at `http://127.0.0.1:8420`.
- [x] **Build & Test Runner (`build_test`):** Auto-detects Python stack and catches failing test `test_tax_rounding_precision` (`1.64 != 1.65`) in `tests/test_calculator.py` with failing test name, file/line, and traceback excerpt.
- [x] **Static Checks (`static_checks`):** Detects and groups lint & type defects in `app/lint_issues.py` by violation type (`F401` unused imports ×2 grouped as 1 issue, `E722` bare `except:`, `B006` mutable default arg, `TYPE-RETURN` return type mismatch).
- [x] **Secret & Leak Scan (`secret_scan`):** Flags planted FAKE API key (`API_SECRET_KEY_PREFIX`, `app/config.py:10`) and FAKE AWS key (`AWS_ACCESS_KEY_ID`, `app/config.py:13`) by location and pattern type **ONLY** — raw secret values appear **NOWHERE** in the UI, API responses, exported Markdown report, or SQLite database file.
- [x] **API Output Validator (`api_validator`):** Calls `GET /api/invoices/summary` and catches missing required `currency`, wrong type for `item_count` (`"3"` vs integer), and leaked forbidden field `internal_debug_trace` with a structured field-level diff table.
- [x] **Golden Output Compare (`golden_compare`):** Runs `cli:invoice_report` (`python -m app.cli report`) and flags drift against locked `v1` golden (`status` and `total` changed) with a readable side-by-side diff; updating a golden requires explicit user approval in **Expectations Manager**.
- [x] **Rule Engine (`rule_engine`):** Catches `REC-002` missing `citation` (citation-or-UNKNOWN template) and `REC-003` containing `TODO` (no-placeholder-text template) on `GET /api/records`.
- [x] **Consistency Checks (`consistency_checks`):** Catches `GET /api/invoices/summary` declaring `total: 999.00` while the sum of `items[*].amount` is `450.00`.
- [x] **Test Integrity (`test_integrity`):**
  - Flags SHA-256 **fingerprint change** on `tests/test_calculator.py` (`HIGH` severity with side-by-side diff).
  - Flags **loosened assertion** (`assertEqual` → `assertIsNotNone`) and **skipped test** (`@unittest.skip`) as separate issues with diff hunks.
  - **Pristine baseline run** executes original locked tests against current code and surfaces **`hidden_by_test_change`** (`CRITICAL`) for both `test_discount_calculation` and `test_negative_quantity_rejected`.
  - **Mutation spot-checks** run deliberate code mutations in a scratch sandbox and report surviving mutants (e.g., flipping `quantity >= 10` to `quantity < 10` in `is_eligible_for_bulk_tier()` and mutating `apply_discount()`).
- [x] **Deduplication & Regression Tracking:** Re-running without changes increments `times_seen` with zero duplicate issues; resolving an issue and re-running automatically reopens it flagged as a regression.
- [x] **Markdown Report Export:** Produces a readable `.md` report explaining what was checked, what failed, why it matters, and exact evidence (with zero raw secrets).

---

## Running Crucible's Own Tests

```bash
python -m unittest discover -s tests -v
```

Test modules in `tests/`:
- `test_fingerprinting.py` — fingerprint normalization, cross-run deduplication, auto-reopen regression
- `test_rule_engine.py` — JSON wildcard paths (`[*]`), all rule conditions, built-in templates
- `test_schema_validator.py` — JSON Schema validation, schema generation from sample, field-level diffs
- `test_golden_diff.py` — canonical JSON normalization, side-by-side diff generation
- `test_secret_scan.py` — pattern detection & zero-raw-secret guarantee
- `test_consistency.py` — sum-of-parts, cross-counts, referential integrity, duplicate IDs
- `test_test_integrity.py` — weakening pattern detection
- `test_e2e_demo.py` — full 9-pack end-to-end acceptance test against `demo-target/` + live HTTP server test

---

## Architecture Notes

```
crucible/
├── config.py            # Defaults, pack metadata, workspace paths
├── db.py                # SQLite schema (WAL mode), dedupe & regression engine
├── models.py            # IssueDraft, PackResult, deterministic verdict logic
├── workspace.py         # GitHub clone/archive fallback, safe ZIP extraction, artifact storage
├── sandbox.py           # Docker isolation (--network=none, CPU/RAM limits) + subprocess fallback
├── runner.py            # Async run orchestrator, SSE live streaming, ephemeral API runner
├── reporter.py          # Markdown report exporter + optional clearly-labeled AI-assist helper
├── demo_loader.py       # Imports demo-target/ using standard user-facing APIs
├── server.py            # ThreadingHTTPServer REST/SSE API + SPA static server
├── stacks/              # Pluggable stack registry (Python, Node)
└── packs/               # Pluggable check pack registry (all 9 packs)
web/                     # Self-contained 9-screen SPA (zero external CDN deps)
demo-target/             # Intentionally-broken Python service + CLI showcase
tests/                   # Crucible's own automated unit & E2E tests
```

### How to Add a New Stack

1. Create `crucible/stacks/<stack>_stack.py` subclassing `StackPlugin` from `crucible/stacks/__init__.py`.
2. Implement `detect(source_dir)`, `default_commands(source_dir)`, `parse_test_failures(stdout, stderr)`, and `parse_test_summary(stdout, stderr)`.
3. Register an instance in `STACK_REGISTRY` in `crucible/stacks/__init__.py`. No engine rewrite is needed.

### How to Add a New Check Pack

1. Create `crucible/packs/<pack_name>.py` subclassing `CheckPack` from `crucible/packs/__init__.py` and implement `run(ctx: PackContext) -> PackResult`.
2. Register the pack in `PACK_REGISTRY` and `PACK_EXECUTION_ORDER` in `crucible/packs/registry.py`.
3. Add its metadata entry to `ALL_PACK_IDS` and `PACK_METADATA` in `crucible/config.py`. The UI automatically discovers and renders it from `/api/meta`.

---

## Execution Safety

- **Target source is never modified:** Build, test, static, CLI, pristine-baseline, and mutation runs execute inside a Docker container (read-only mount copied to `/tmp/work`) or an isolated temporary scratch copy that is deleted immediately after each phase.
- **Docker sandbox with fallback:** When Docker is available, commands run with `--network=none` (except install), `--read-only`, `--pids-limit=256`, CPU limits, and memory limits. When Docker is absent, Crucible falls back to a restricted local subprocess (stripping sensitive host environment variables and enforcing hard per-command timeouts) and displays a persistent warning banner in the UI and exported reports.
- **Strict secret redaction:** `secret_scan.py` never returns, logs, persists, or renders raw matched secret strings.

---

## Known Limitations (Stated Honestly)

- **Subprocess network isolation on Windows/macOS without Docker:** When Docker is unavailable, subprocess mode sets invalid proxy env vars (`HTTP_PROXY`/`HTTPS_PROXY`) and strips host credential variables, but cannot enforce kernel-level network namespaces without Docker. Install/start Docker Desktop for strict `--network=none` container sandboxing on untrusted code.
- **Mutation spot-checks & coverage delta:** Currently implemented deterministically for Python projects (via Python's stdlib `ast` and `trace` modules). Node.js projects support full fingerprinting, weakening-pattern detection, and pristine baseline runs; JS/TS AST mutation testing is a straightforward future extension.
- **Static Checks fallback:** For Python projects without `ruff` or `mypy` installed, Crucible's built-in Python AST static/type analyzer catches syntax errors, unused imports (`F401`), bare `except:` (`E722`), mutable default args (`B006`), and literal return-type mismatches (`TYPE-RETURN`). Installing `ruff`/`mypy` (Python) or `eslint`/`typescript` (Node) unlocks full ecosystem rulesets automatically.
- **Single-user local MVP:** No multi-user auth, CI/CD webhooks, PR comments, scheduled cron runs, or visual screenshot diffs (explicitly out of scope for MVP, while SQLite schema and REST API keep them easy to add later).

---

*Crucible — because a green checkmark should mean something.*
