# Team 9 One Desk — Checkpoint 4 draft

Francesco Boscolo Sale, Martin Gee and Jose Antonio Jijon serve a long-term equity investor seeking disciplined, filing-supported decisions, including potentially undervalued U.S. companies and spinoffs. The active implementation is `one_desk.py` with a local GUI. This branch is `feature/lseg-closes-reader`; the package remains a **draft requiring human approval**, not a submitted or newly published report.

## Checkpoint 4 package

| Deliverable | Location / status |
| --- | --- |
| Product Manual | [CHECKPOINT-4.md](CHECKPOINT-4.md) |
| Three-column saved-evidence evaluation | [CHECKPOINT-4-EVALUATION.md](CHECKPOINT-4-EVALUATION.md); latest completed NVDA components versus joined report; historical AMD comparison linked separately |
| Client Recommendation | [CHECKPOINT-4-CLIENT-RECOMMENDATION.md](CHECKPOINT-4-CLIENT-RECOMMENDATION.md); saved NVDA Hold, historical dates and valuation limitations |
| Decision Log | [CHECKPOINT-4-DECISION-LOG.md](CHECKPOINT-4-DECISION-LOG.md) |
| Member contribution drafts | [CHECKPOINT-4-CONTRIBUTIONS.md](CHECKPOINT-4-CONTRIBUTIONS.md); all three require their authors' confirmation |
| Validation and reproducibility | [CHECKPOINT-4-VALIDATION.md](CHECKPOINT-4-VALIDATION.md) |
| Safe staging and submission instructions | [CHECKPOINT-4-SUBMISSION.md](CHECKPOINT-4-SUBMISSION.md); nothing staged, committed, pushed or submitted by preparation |
| Curated review evidence | [evidence/checkpoint4/NVDA](evidence/checkpoint4/NVDA/README.md); byte-identical review subset, **not** a complete replay archive |

The deadline provided by the team is **December 3, 2026, 11:59 PM Eastern**. No official Checkpoint 4 rubric or submission-channel instructions were found locally; a teammate must check them before release. [Checkpoint 3](CHECKPOINT-3.md) and [historical Checkpoint 2](CHECKPOINT-2-HISTORICAL.md) remain historical records, not current launch instructions or current test-count claims.

## Install and launch

From the repository root in PowerShell, using the tested Python 3.13 environment:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -u optimized_agent_team_ui.py
```

If dependencies are already installed in the active environment, the exact launch command is:

```powershell
python -B -u optimized_agent_team_ui.py
```

Open the printed loopback address, normally `http://127.0.0.1:8501`. If that port is occupied, use `python -B -u optimized_agent_team_ui.py --port 0`. Stop with Ctrl+C. Installation requires package access unless dependencies/wheels are already available; this preparation made no installation or provider request.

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

## Configuration and live commands — not needed for saved review

Live operation uses a private ignored `.env`: `API_KEY`, `SEC_USER_AGENT`, optional `LSEG_APP_KEY`, and optional `CLOSES_FILE`. Never publish values. Workspace Desktop must be signed in for LSEG access. Exact primary-listing RIC/currency checks, unadjusted closes and strict pre-filing selection apply. Missing reliable data remains unavailable; no hardcoded ticker mapping is substituted.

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

The immediately preceding pre-run audit verified CRM accession 0001108524-26-000258 at **2026-12-02 16:06:37 EST** in EDGAR submissions metadata. The team's stated 24-hour deadline was **2026-12-03 16:06:37 EST**, now expired. **CRM was not launched and no timely Salesforce publication is claimed.** This offline preparation does not re-fetch metadata. The 11:59 PM checkpoint submission deadline is separate. Obtain an instructor decision/exception or another eligible filing under the actual rules; do not backdate publication.

Earlier PANW and AMD/NVDA historical review records remain in [Checkpoint 3](CHECKPOINT-3.md). They do not establish this checkpoint's live-window compliance. Original NVDA completion, source provenance and investment conclusions are not changed by documentation or presentation work.

## Tests, staging and review

Use the external-network-blocked Python command and four JavaScript commands in [CHECKPOINT-4-VALIDATION.md](CHECKPOINT-4-VALIDATION.md). Node is needed for GUI tests, not for the Python GUI server. Current validation counts and the complete-run/review-subset boundary are recorded there.

Follow [CHECKPOINT-4-SUBMISSION.md](CHECKPOINT-4-SUBMISSION.md) and its explicit path allowlist. Do not use blanket staging, force-add ignored runs, or include `.env`, caches, raw traffic, temporary screenshots or bulk presentations. No commit, push or course submission is authorized by this draft. Three member confirmations, human financial/document review, rubric review and an honest live-window eligibility decision remain required.

AI assistance: OpenAI Codex. No fabricated member contribution, human sign-off, evaluation outcome, trading return or passing verification is asserted. This is an educational research tool, not personalized financial advice.
