# Checkpoint 4 Product Manual — Team 9 One Desk

**Submission draft · December 3, 2026 · Branch `feature/lseg-closes-reader`.**
Prepared from existing working code and saved evidence. The submission deadline supplied by the team is December 3, 2026 at 11:59 PM America/New_York. Author confirmations, final human review and publication are pending. No new issuer workflow or provider request was made to prepare this draft. No official Checkpoint 4 rubric was found locally; the team must check this package against the actual rubric before submission.

## Client and investment objective

Our documented client is a long-term equity investor seeking positive returns through disciplined stock selection, including U.S. companies that may trade below conservative estimates of fair value and overlooked spinoffs. One Desk organizes SEC evidence, deterministic financial calculations and a bounded investment consultation. It supports a decision; it does not establish investment returns, prove fair value or replace human judgment.

The worked example is the completed NVIDIA run `NVDA_2026-12-03_12-40-51_629123`. Its saved Advisor recommendation is **Hold**. See the [client recommendation](CHECKPOINT-4-CLIENT-RECOMMENDATION.md), [three-column evaluation](CHECKPOINT-4-EVALUATION.md), [decision log](CHECKPOINT-4-DECISION-LOG.md), [contribution drafts](CHECKPOINT-4-CONTRIBUTIONS.md), [validation record](CHECKPOINT-4-VALIDATION.md) and [submission plan](CHECKPOINT-4-SUBMISSION.md).

## Installation and saved-report use

From the repository root in PowerShell, using Python 3.13 as tested:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -u agent_team_ui.py
```

Installing dependencies requires package access unless they are already installed or available in a local wheelhouse. The GUI binds to loopback, normally `http://127.0.0.1:8501`; `--port 0` selects an available port. Stop the server with Ctrl+C.

On the existing demo machine, choose **Saved analyses**, select `NVDA_2026-12-03_12-40-51_629123`, then **Open saved report**. Do not press **Run Analysis** to review saved evidence. The GUI validates the saved run and exposes financial KPIs, compatible historical comparisons, separate verification layers, report tabs and PDF/Markdown/JSON downloads. Technical Appendix and Original Artifacts read saved structured records; original Markdown, comments, evidence IDs and full precision remain accessible through raw-text and technical-details panels. Saved model content is untrusted text; source links allow only validated HTTP/HTTPS URLs.

The local completed run is [here](runs/desk/NVDA_2026-12-03_12-40-51_629123/desk_report.md). Its separate presentation edition is [here](presentations/NVDA_2026-12-03_12-40-51_629123_75cc84be388e/executive_report.pdf). These generated directories are deliberately excluded from the default staging plan.

**Fresh-clone boundary:** the [curated review subset](evidence/checkpoint4/NVDA/README.md) is included for offline reading, source checks and comparison. It is not the full original run and cannot populate a validated completed GUI run or satisfy replay/continuation. To reproduce the interactive saved-run demonstration on another machine, obtain a separately approved, privately transferred copy of the complete original folder, with its original relative paths and bytes under `runs/desk/`. Transfer the existing presentation folder separately, or regenerate derivatives from the complete run. Do not rename the review subset into `runs/desk/`, edit hashes, or claim missing files were verified. Review a full archive for secrets and redistribution restrictions before sharing it.

With the complete run already present, the existing read-only replay command is:

```powershell
python -B -u one_desk.py --replay "runs/desk/NVDA_2026-12-03_12-40-51_629123"
```

It checks saved evidence and exact final composition; it is not a new NVIDIA workflow. The validation record distinguishes this command from checks actually executed for this draft. Presentation export, when needed, is separate:

```powershell
python -B presentation_reports.py --run "runs/desk/NVDA_2026-12-03_12-40-51_629123"
```

Exports are source-bound derivatives; they never replace verified source reports. Windows PDF generation uses an installed supported font. LSEG Workspace is not needed to read a valid saved report.

## Desk architecture and execution flow

Python fixes the order in `one_desk.py`:

```text
Seeker (screen input only) -> Selection -> Agent team -> Worksheet
-> Numeric Hook -> Final report assembly -> final Numeric Hook acceptance
```

Ticker mode enters directly at Selection. The agent-team stage uses `DeskFlow` in `agent_team.py` for the seven deterministic SEC/data steps, three specialists, Strategy Manager review, at most one revision per affected owner with dependent Advisor reconciliation, compilation, and independent verification. No model chooses its successor or bypasses a mandatory gate. There are four primary agents; the independent Verifier is a verification component, not an added primary investment role.

| Primary role | Responsibility and ownership |
| --- | --- |
| Research Analyst | Business analysis, market positioning and developments; owns Overview and Market Positioning and Growth Outlook. Selects direct supplied evidence for each quantitative market claim. |
| Financial Analyst | Interprets deterministic financial results and material input limitations; owns Valuation Insights. It does not invent or recompute financial numbers in prose. |
| Investment Advisor | Synthesizes thesis, Buy/Hold/Sell recommendation, deciding evidence and change conditions; owns Future Developments and Strategic Recommendations and Investment Recommendation. |
| Strategy Manager | Reviews five-section completeness, consistency, recommendation coherence and mandatory Insight quality; provides actionable feedback to existing owners. Python and independent verification retain arithmetic, source and provenance certification. |

Each specialist supplies one required sourced Insight, in its designated section, beyond a restatement of the earnings-release opening. Supported paraphrases are allowed; source identity, line, meaning and financial context still require verification.

## SEC evidence and deterministic financial definitions

`equity_desk.py` resolves tickers through SEC company metadata, selects 10-K/10-Q filings and an Item 2.02 8-K, obtains acceptance metadata, and saves filing text and Exhibit 99.1. Company Facts extraction aligns actual dates, units, tags, forms and accessions. Annual and quarterly contexts remain distinct. SEC requests use identified, throttled transport; the immutable-accession cache is not a substitute for current submissions metadata.

The evidence catalog binds selected records to source files, line references and hashes. Ordinary specialist prose selects supplied evidence IDs; Python renders financial amounts from eligible records. A real citation alone does not establish that a claim is supported. Ambiguous, missing or incompatible inputs remain unavailable with reasons.

Financial Health uses five defined indicators: current assets/current liabilities; (cash plus eligible current receivables)/current liabilities, excluding inventory and investments; same-period annual operating income/revenue; eligible current plus noncurrent carrying-value debt/equity; and annual operating income/interest expense. Prior/current comparisons require compatible periods and definitions. Unsupported financial-sector/unknown-SIC contexts, invalid denominators, missing inputs and other definition conflicts remain N/A. Annual debt/equity and quarterly Financial Health debt/equity are separate saved observations.

## LSEG integration and historical pricing

`lseg_closes_reader.py` opens the Workspace Desktop session, performs exact ticker-scope RIC lookup, requires a unique primary instrument, obtains currency and requests `TR.ClosePrice(Adjusted=0)`. It does not hardcode NVDA or CRM mappings. `closes_reader.py` selects the last eligible completed observation strictly before the SEC acceptance time; a compatible workbook is an existing fallback. `market_price_provenance.py` seals and independently checks the selected instrument, currency, field, observation, cutoff, inputs and hash.

For this saved NVIDIA run, the reference observation is **NVDA.O, USD 155.46**, observed **2026-11-17 16:00:00 −05:00**, strictly before acceptance at **16:20:51 America/New_York**. This is a historical reference close, not a live quote. The reporting annual period is **2025-01-27 through 2026-01-25**. Price and earnings therefore have deliberately different dates, disclosed in the annual-EPS P/E definition. Reading this evidence makes no LSEG request.

## Worksheet and Numeric Hook

`spinoff_worksheet.py` consumes saved filing-backed inputs after team verification. Non-spinoff-specific facts remain not applicable when no evidenced distribution exists. Worksheet output contains Facts, Why It May Be Cheap, Value Range, parent-related sections, Insiders and Catalysts, Can You Buy It, View and Conviction, and Not Known. A bounded judgment call selects among allowed claims; deterministic Python calculations retain their evidence and definitions.

The saved worksheet owner-cash-flow definition is **after-tax earnings + depreciation − capital spending**. For NVDA it uses broader productive-asset spending, while the separate desk deterministic FCF requires aligned PP&E-only cash additions and is **N/A**. Owner cash flow is not a replacement for that missing FCF. Saved owner cash flow is **USD 116.425bn**; low/mid capitalization assumptions are **12%/10%**, producing **USD 40.26/48.31 per share** after display rounding. Conviction is **LOW**. These fixed-assumption worksheet outputs are not verified forward price targets or directly interchangeable with the historical LSEG close.

`verify_spinoff_worksheet.py` checks team, worksheet and assembled-report numerical/source contracts. Final assembly preserves the accepted component report and saved worksheet view. No report is COMPLETED merely because a model says it passed.

## Qualitative, semantic and numerical verification

Qualitative dispositions are APPROVED, APPROVED_WITH_NOTES, UNAPPROVED and INCOMPLETE. Presentation-only notes may proceed only when substantive checks pass. Unsupported numerical, causal, forecast and investment claims, missing evidence and ambiguity remain blocking. There is one bounded correction process, not unlimited retries.

`desk_verifier.py`, `semantic_evidence.py` and `semantic_batches.py` select source-bound verification targets, attach target metadata, plan bounded batches, validate each response/check association, and aggregate deterministic and independent semantic outcomes. Equivalent fiscal years and product identifiers are context, not permission to ignore digits. Missing responses, incorrect target echoes, unsupported meaning and numerical/provenance failures cannot count as verified.

The saved NVDA result has **5/5 qualitative sections APPROVED, 40/40 correct verification marks, 8/8 supported semantic decisions**, a completed worksheet and Numeric Hook, and **110/110 original manifest-bound hashes**. Marks include source, semantic and deterministic checks; they are not 40 independent numerical tests. Machine approval does not prove an investment thesis or guarantee detection of every error. No new human sign-off or model review is asserted here.

## Terminal states and recovery

| Outcome | What may be displayed or published |
| --- | --- |
| COMPLETED | Accepted verified report, bound final artifacts and separate presentation exports. |
| REVIEW_REQUIRED | Separate diagnostic draft after unresolved bounded qualitative review; unapproved agent text is labeled and isolated from checked deterministic data. It cannot enter verified replay, continuation, Worksheet approval or Numeric Hook approval as a completed report. |
| FAILED | Genuine technical/provider or downstream verification failure, with sanitized diagnostics; no fabricated completed artifact. |

Replay is offline validation of a complete saved run. Continuation requires saved team-verification prerequisites and can make the existing worksheet judgment call. Finalization reuses a provenance-valid worksheet and performs deterministic final checks. These are distinct modes; none authorizes silently replacing missing saved evidence.

## Evaluation and limitations

The [evaluation table](CHECKPOINT-4-EVALUATION.md) compares actual saved component output, joined desk output and saved filing/JSON support. It is an artifact-consistency evaluation, not a new baseline experiment, profitability backtest, independent human review, or estimate of live model approval rates. The older AMD comparison is retained in [Checkpoint 3](CHECKPOINT-3.md).

Material limits include unavailable PP&E-only FCF, absent peer benchmarks/quantitative market share, period-specific data gaps and fallible source/model interpretation. The Advisor's saved use of “premium” is an investment judgment; no verified peer-relative premium is established. Liquidity and spinoff-related inputs may be unavailable or not applicable. Frozen completion does not imply a current investment recommendation.

The full original run is necessary for replay and the interactive completed dashboard. The curated subset supports reading only. Fresh model/Workspace reliability on another issuer is not demonstrated by fictional offline tests. Contribution authors must confirm their drafts. The official Checkpoint 4 rubric and required submission channel still require human review.

## Live-report publication and deadline truthfulness

The separate [submission procedure](CHECKPOINT-4-SUBMISSION.md) preserves actual acceptance, completion and publication times. A run-start timestamp, local view timestamp or commit author date is not proof of public publication.

CRM accession **0001108524-26-000258** was accepted **2026-12-02 16:06:37 EST** (`2026-12-02T21:06:37.000Z`), verified in the immediately preceding pre-run check against [EDGAR submissions metadata](https://data.sec.gov/submissions/CIK0001108524.json). This offline draft transcribes that prior verified observation; it is not a newly downloaded SEC snapshot. Under the team's stated 24-hour rule, the deadline was **2026-12-03 16:06:37 EST**, already expired. **No timely Salesforce publication is claimed, and CRM was not launched.** The 11:59 PM checkpoint submission deadline does not extend that live window. Obtain an instructor exception or use an eligible filing under the actual course rules; never backdate a report.

NVDA's November 17 filing and December 3 completed run likewise provide a historical demonstration, not a timely first-24-hour publication. If the rubric requires a timely live report, that requirement remains unmet without an instructor-approved alternative or exception.

## Authorship and review

Documented roles come from the existing README/Checkpoint 3, not inferred commit authorship. The [member paragraphs](CHECKPOINT-4-CONTRIBUTIONS.md) are drafts requiring each named author's confirmation. OpenAI Codex assisted with implementation, testing and this documentation; no unrecorded member work, evaluation result or human review is invented.
