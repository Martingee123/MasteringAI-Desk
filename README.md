# Team 9 One Desk — Checkpoint 4 draft

Francesco Boscolo Sale, Martin Gee and Jose Antonio Jijon serve a long-term equity investor seeking disciplined, filing-supported decisions, including potentially undervalued U.S. companies and spinoffs. The interactive local GUI is launched with `optimized_agent_team_ui.py`; `one_desk.py` provides the workflow and command-line entry point. This branch is `feature/lseg-closes-reader`; the package remains a **draft requiring human approval** and is not a Brightspace submission.

## Checkpoint 4 package

| Deliverable | Location / status |
| --- | --- |
| Product Manual | [CHECKPOINT-4.md](CHECKPOINT-4.md) |
| Three-column saved-evidence evaluation | [CHECKPOINT-4-EVALUATION.md](CHECKPOINT-4-EVALUATION.md); latest completed NVDA components versus joined report; historical AMD comparison linked separately |
| Client Recommendation | [CHECKPOINT-4-CLIENT-RECOMMENDATION.md](CHECKPOINT-4-CLIENT-RECOMMENDATION.md); saved NVDA Hold, historical dates and valuation limitations |
| Decision Log | [CHECKPOINT-4-DECISION-LOG.md](CHECKPOINT-4-DECISION-LOG.md) |
| Member contribution descriptions | [CHECKPOINT-4-CONTRIBUTIONS.md](CHECKPOINT-4-CONTRIBUTIONS.md); each member's approval is confirmed as reported by the user |
| Validation and reproducibility | [CHECKPOINT-4-VALIDATION.md](CHECKPOINT-4-VALIDATION.md) |
| Safe staging and submission instructions | [CHECKPOINT-4-SUBMISSION.md](CHECKPOINT-4-SUBMISSION.md); approved package published in commit `fa40b5a`; no Brightspace submission is confirmed |
| Curated review evidence | [evidence/checkpoint4/NVDA](evidence/checkpoint4/NVDA/README.md); byte-identical review subset, **not** a complete replay archive |

The deadline provided by the team is **December 3, 2026, 11:59 PM Eastern**. No official Checkpoint 4 rubric or submission-channel instructions were found locally; a teammate must check them before release. [Checkpoint 3](CHECKPOINT-3.md) and [historical Checkpoint 2](CHECKPOINT-2-HISTORICAL.md) remain historical records, not current launch instructions or current test-count claims.

## Install and launch

### Fresh clone setup (Windows PowerShell)

Install 64-bit Python 3.13.x and Git. Python 3.13 is supported by the pinned CrewAI dependency (>=3.10,<3.14) and is the version used for this project. From the cloned repository root:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
Copy-Item .env.example .env
```

For LSEG Workspace pricing, install its SDK in a separate Python 3.13 environment (the two SDKs require incompatible HTTPX versions):

```powershell
python -m venv .venv-lseg
.\.venv-lseg\Scripts\python.exe -m pip install -r requirements-lseg.txt
.\.venv\Scripts\python.exe -m pip check
.\.venv-lseg\Scripts\python.exe -m pip check
```

The application automatically uses `.venv-lseg` for the existing Workspace reader. To locate it elsewhere, set `ONE_DESK_LSEG_PYTHON` to that environment's Python executable before launching One Desk. The two environments must not be combined. Without the optional LSEG environment, Workspace pricing is unavailable unless the SDK is already compatible with the active interpreter; the existing `CLOSES_FILE` fallback remains available.

Edit `.env` locally. Set `API_KEY` to a Purdue GenAI Studio key and `SEC_USER_AGENT` to a single-line team contact string containing a real email address. Keep `.env` private; Git ignores it. These values are required for a fresh full analysis, not for opening the GUI or reviewing saved files. See **LSEG setup** for optional Workspace configuration.

Launch the GUI from the repository root:

```powershell
.\.venv\Scripts\python.exe -B -u optimized_agent_team_ui.py
```

If dependencies are already installed in the active environment, the exact launch command is:

```powershell
python -B -u optimized_agent_team_ui.py
```

Open the printed loopback address, normally `http://127.0.0.1:8501`. If that port is occupied, use `.\.venv\Scripts\python.exe -B -u optimized_agent_team_ui.py --port 0`. Stop with Ctrl+C. Installing dependencies requires access to the configured Python package index; there is no checked-in offline wheel bundle or lock file. A fresh clone can open the GUI without provider credentials, but a new complete analysis also requires Purdue GenAI and SEC connectivity/configuration.

This launcher preserves validated saved-report access and uses `fresh_research_context.py` for fresh Standard analyses, delegating to the existing One Desk workflow with reporting-period context retained. Restart the GUI with this command to activate it. Historical replay and continuation continue to use `one_desk.py` and their frozen contracts.

## Review the completed NVDA run without starting a workflow

On this machine, use **Saved analyses → NVDA_2026-12-03_12-40-51_629123 → Open saved report**. Do **not** press **Run Analysis**. The saved run is `runs/desk/NVDA_2026-12-03_12-40-51_629123` and the presentation edition is `presentations/NVDA_2026-12-03_12-40-51_629123_75cc84be388e`.

The GUI validates saved evidence before exposing the completed dashboard, Executive and Verification reports, structured Technical Appendix/Original Artifacts, raw views and PDF/Markdown/JSON downloads. It displays the saved Hold as Advisor judgment and labels the USD 155.46 LSEG close as historical. Reading valid saved artifacts does not call SEC, LSEG or a model; missing/corrupted evidence fails closed. Presentation export may create separate derivatives when absent.

**Fresh clone:** full runs and presentation exports are intentionally not indiscriminately staged. The included review subset can be read directly in an editor and supports the documentation comparison. It cannot satisfy all GUI/replay prerequisites. For the same interactive demo, obtain an approved private copy of the **complete original run**, preserving paths, names and bytes, and the matching presentation edition, or regenerate the latter from the complete run. Review any full archive for credentials, raw traffic and redistribution restrictions before sharing. Do not rename the subset into `runs/desk/` or edit its original manifest to make validation pass.

With the complete run available, existing saved-file replay is:

```powershell
python -B -u one_desk.py --replay "runs/desk/NVDA_2026-12-03_12-40-51_629123"
```

It validates saved evidence and exact report composition without a new ticker analysis. See the [validation record](CHECKPOINT-4-VALIDATION.md) for the checks actually executed during this preparation. Optional source-bound presentation export is:

```powershell
python -B presentation_reports.py --run "runs/desk/NVDA_2026-12-03_12-40-51_629123"
```

## Workflow and verification

```text
Seeker (screen only) -> Selection -> Agent team -> Worksheet -> Numeric Hook
-> Final report assembly and final Numeric Hook acceptance
```

The four primary roles are Research Analyst, Financial Analyst, Investment Advisor and Strategy Manager. Python owns execution order and deterministic calculations. Strategy Manager reviews five sections, cross-role consistency, recommendation coherence and mandatory Insights, with one bounded owner revision and dependent Advisor reconciliation. Independent source/numerical/semantic verification remains mandatory. A model approval cannot override financial or provenance failures.

COMPLETED identifies an accepted verified report. REVIEW_REQUIRED provides a separate unapproved diagnostic draft with checked deterministic data; it cannot bypass verified replay, continuation, Worksheet or Numeric Hook approval. FAILED identifies technical/provider/downstream verification failures, with sanitized diagnostics. The [Product Manual](CHECKPOINT-4.md) explains the actual contracts and limitations.

The existing factor check remains owned by the team: factors, directions and weights are fixed in `spinoff_factors.txt`; sparse saved observations do not establish statistical significance or returns. Financial Health retains its five deterministic definitions, source/period checks and N/A handling. Deterministic PP&E-only FCF remains distinct from worksheet owner cash flow and broader productive-asset spending.

## LSEG setup and live commands — not needed for saved review

Live operation reads configuration from `.env` in the repository root. `API_KEY` is the Purdue GenAI Studio bearer key; the endpoint and model are fixed in `research_roles.py`. `SEC_USER_AGENT` must be a single-line contact string with a real email address. Never publish either value.

For live LSEG pricing, install LSEG Workspace Desktop on the analysis computer, sign in with an account entitled to the required pricing data, and configure a Workspace app key as `LSEG_APP_KEY`. The application uses the local `desktop.workspace` session; Workspace Desktop must be running and signed in. Entitlements and instrument coverage depend on the account. As an optional fallback, set `CLOSES_FILE` to a local Workspace Lite Excel export containing `Instrument`, `Date` and `Price Close` columns. Relative paths resolve from the repository root; the export itself is machine-local and is not included in Git. Exact primary-listing RIC/currency checks, unadjusted closes and strict pre-filing selection apply. Missing reliable data remains unavailable; no hardcoded ticker mapping is substituted.

These are reference commands only; do not run them during saved review or without authorization:

```powershell
python -B -u one_desk.py TICKER
python -B -u one_desk.py TICKER --output-root runs/live
python -B -u one_desk.py screen
python -B -u one_desk.py --continue "runs/desk/SAVED_PARTIAL_DESK_RUN"
python -B -u one_desk.py --finalize "runs/live/SAVED_PARTIAL_DESK_RUN"
```

Continuation can make the existing worksheet model call; it is not an offline replay. Finalization requires an already provenance-valid team report and worksheet and does not repeat models. Neither accepts an unapproved diagnostic draft as verified evidence.

## Live-window disclosure

The immediately preceding pre-run audit verified CRM accession 0001108524-26-000258 at **2026-12-02 16:06:37 EST** in EDGAR submissions metadata. The team's stated 24-hour deadline was **2026-12-03 16:06:37 EST**. **CRM was not launched and no timely Salesforce publication is claimed.** A separate verified VEEV report was published in [commit `e867bef`](https://github.com/Martingee123/MasteringAI-Desk/commit/e867bef7b2f0a19f558f59f5ce0fcfa6f0281fb2); this note does not establish its filing-to-publication interval. The earlier CRM finding applies only to CRM. Confirm eligibility from the applicable rule and source timestamps rather than inferring it from this historical note.

Earlier PANW and AMD/NVDA historical review records remain in [Checkpoint 3](CHECKPOINT-3.md). They do not establish this checkpoint's live-window compliance. Original NVDA completion, source provenance and investment conclusions are not changed by documentation or presentation work.

## Tests, staging and review

Use the external-network-blocked Python command and four JavaScript commands in [CHECKPOINT-4-VALIDATION.md](CHECKPOINT-4-VALIDATION.md). Node is needed for GUI tests, not for the Python GUI server. Current validation counts and the complete-run/review-subset boundary are recorded there.

Follow [CHECKPOINT-4-SUBMISSION.md](CHECKPOINT-4-SUBMISSION.md) and its explicit path allowlist. Do not use blanket staging, force-add ignored runs, or include `.env`, caches, raw traffic, temporary screenshots or bulk presentations. Checkpoint 4 was committed as `fa40b5a` and the branch was pushed; Brightspace submission is not confirmed. The three contribution descriptions have been confirmed by their respective members, as reported by the user. Human financial/document review, rubric review and an honest live-window eligibility decision remain required.

AI assistance: OpenAI Codex. No fabricated member contribution, human sign-off, evaluation outcome, trading return or passing verification is asserted. This is an educational research tool, not personalized financial advice.
