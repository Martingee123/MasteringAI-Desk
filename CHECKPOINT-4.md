# One Desk Product Manual — Team 9

**Final-project working draft · December 8, 2026 · Team 9.**
Prepared from existing working code and saved evidence. The final-project deadline is December 11, 2026 at 11:59 PM Eastern. The published human audits retain unresolved findings; a fresh-clone test reached a provider timeout, and presentation completion is not established by a published session record; the contribution descriptions have been confirmed by their respective members, as reported by the user. No new issuer workflow or provider request was made to update this manual. Requirements are summarized in the [official project page](https://cinderzhang.github.io/FIN67110-Fall2026/project.html), [grading page](https://cinderzhang.github.io/FIN67110-Fall2026/grading.html) and [audit checklist](https://cinderzhang.github.io/FIN67110-Fall2026/reference/audit-checklist.html).

## Client and investment objective

Our documented client is a long-term equity investor seeking positive returns through disciplined stock selection, including U.S. companies that may trade below conservative estimates of fair value and overlooked spinoffs. One Desk organizes SEC evidence, deterministic financial calculations and a bounded investment consultation. It supports a decision; it does not establish investment returns, prove fair value or replace human judgment.

The worked example is the completed NVIDIA run `NVDA_2026-12-03_12-40-51_629123`. Its saved Advisor recommendation is **Hold**. See the [README](README.md), [Financial Health definitions](#sec-evidence-and-deterministic-financial-definitions), [human audits](audits.md), [client recommendation](CHECKPOINT-4-CLIENT-RECOMMENDATION.md), [three-column evaluation](CHECKPOINT-4-EVALUATION.md), [decision log](CHECKPOINT-4-DECISION-LOG.md), [confirmed contribution descriptions](CHECKPOINT-4-CONTRIBUTIONS.md), [validation record](CHECKPOINT-4-VALIDATION.md) and [submission plan](CHECKPOINT-4-SUBMISSION.md).

## Installation and saved-report use

From the repository root in PowerShell, using Python 3.13 as tested:

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
.\.venv\Scripts\python.exe -B -u optimized_agent_team_ui.py
```

For live LSEG Workspace pricing, install the separate LSEG environment as described in the [README](README.md#fresh-clone-setup-windows-powershell). Installing dependencies requires package access unless they are already installed or available in a local wheelhouse. The GUI binds to loopback, normally `http://127.0.0.1:8501`; `--port 0` selects an available port. Stop the server with Ctrl+C.

On the existing demo machine, choose **Saved analyses**, select `NVDA_2026-12-03_12-40-51_629123`, then **Open saved report**. Do not press **Run Analysis** to review saved evidence. The GUI validates the saved run and exposes financial KPIs, compatible historical comparisons, separate verification layers, report tabs and PDF/Markdown/JSON downloads. Technical Appendix and Original Artifacts read saved structured records; original Markdown, comments, evidence IDs and full precision remain accessible through raw-text and technical-details panels. Saved model content is untrusted text; source links allow only validated HTTP/HTTPS URLs.

The complete local run and its separate presentation edition are machine-local generated artifacts and are deliberately excluded from the default staging plan. The [curated NVIDIA review subset](evidence/checkpoint4/NVDA/README.md) is the tracked source for the report and saved evidence described below; it is not the complete run.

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

```mermaid
flowchart LR
  GUI[GUI launcher: optimized_agent_team_ui.py] --> OD[one_desk.py workflow]
  OD --> SEC[SEC filings and XBRL facts]
  OD --> PX[LSEG Workspace close reader]
  OD --> SEEK[Seeker skill: screening only]
  SEEK --> OD
  SEC --> TEAM[Four specialist roles and Strategy Manager]
  PX --> TEAM
  TEAM --> VER[Independent source, numeric and semantic verification]
  VER --> WS[Valuation Worksheet]
  WS --> NH[Numeric Hook]
  NH --> ASM[Final report assembly]
  ASM --> NH2[Final Numeric Hook acceptance]
  NH2 --> GUI
```

The saved-report GUI reads validated artifacts; opening a saved report does not run this workflow.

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

Financial Health uses five defined indicators. Prior/current comparisons require compatible periods and definitions. Unsupported financial-sector/unknown-SIC contexts, invalid denominators, missing inputs and other definition conflicts remain N/A. Annual debt/equity and quarterly Financial Health debt/equity are separate saved observations.

| Indicator | Definition used by the implementation | Period / boundary |
| --- | --- | --- |
| Current ratio | Current assets / current liabilities | Balance-sheet date; invalid or missing denominators produce N/A. |
| Quick ratio | (Cash + eligible current receivables) / current liabilities | Excludes inventory and investments. |
| Operating margin | Operating income / revenue | Same-period annual values for the annual indicator. |
| Debt/equity | Eligible current plus noncurrent carrying-value debt / equity | Annual and quarterly observations are kept separate. |
| Interest coverage | Operating income / interest expense | Annual values; missing or invalid inputs produce N/A. |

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

The full original run is necessary for replay and the interactive completed dashboard. The curated subset supports reading only. Fresh model/Workspace reliability on another issuer is not demonstrated by offline tests. The contribution descriptions are confirmed by their respective members, as reported by the user. The December 11 fresh-clone test demonstrated installation and GUI startup but stopped at Agent Team with a provider ConnectTimeout; end-to-end report generation remains unverified. The Ready Check is not claimed as passed. See the [test record](audits.md#fresh-clone-reproducibility-test).

## Live-report publication and deadline truthfulness

A run-start timestamp, local view timestamp or commit author date is not proof of public publication. The pinned GitHub commit timestamp and accessible report link are the publication evidence used here.

CRM accession **0001108524-26-000258** was accepted **2026-12-02 16:06:37 EST** (`2026-12-02T21:06:37.000Z`), verified in the immediately preceding pre-run check against [EDGAR submissions metadata](https://data.sec.gov/submissions/CIK0001108524.json). This offline draft transcribes that prior verified observation; it is not a newly downloaded SEC snapshot. Under the team's stated 24-hour rule, the deadline was **2026-12-03 16:06:37 EST**, already expired. **No timely Salesforce publication is claimed, and CRM was not launched.** The 11:59 PM checkpoint submission deadline does not extend that live window. Obtain an instructor exception or use an eligible filing under the actual course rules; never backdate a report.

NVDA's November 17 filing and December 3 completed run likewise provide a historical demonstration, not a timely first-24-hour publication. The VEEV publication below satisfies the first-24-hour publication window; earlier CRM and historical NVDA records do not change that VEEV result.

## Authorship and review

Documented roles come from the existing README/Checkpoint 3, not inferred commit authorship. The [member contribution descriptions](CHECKPOINT-4-CONTRIBUTIONS.md) have been reviewed and approved by each respective member, as reported by the user. OpenAI Codex assisted with implementation, testing and this documentation; no unrecorded member work, evaluation result or human review is invented.


## Final-project requirements and live-record ledger

The official project asks for five parts: the Desk, live record, human audits, Product Manual, and presentation. The live weeks are Weeks 4-7. This ledger records the available public Git evidence; "no qualifying publication located" does not claim that no private/local analysis was attempted. Commit timestamps are the publication-time evidence used here.

| Required part | Evidence / current state |
| --- | --- |
| Desk | [Repository and README](https://github.com/Martingee123/MasteringAI-Desk/tree/29237c1b95b4fce0517532f981c3d900aedfda93); fresh-clone installation and GUI startup passed; report generation remains unverified after a provider timeout. |
| Live record | [VEEV publication](https://github.com/Martingee123/MasteringAI-Desk/tree/e867bef7b2f0a19f558f59f5ce0fcfa6f0281fb2/publications/VEEV_2026-12-04); one timely publication evidenced in this ledger. |
| Human audits | [VEEV and NVIDIA human audits](audits.md); VEEV has two open findings and NVIDIA live-audit eligibility remains unconfirmed. |
| Product Manual | This file and its linked supporting documentation. |
| Presentation | December 8, 2026 session date supplied by the user; a published session-completion record was not located. |

| Course week and filing window | Company / ticker | SEC filing accession | Filing accepted (Eastern) | Git commit and timestamp (Eastern) | Public report permalink | Within 24 hours |
| --- | --- | --- | --- | --- | --- | --- |
| Week 4 - Nov 9-15 | No qualifying publication located in reviewed public Git record | Not recorded | Not recorded | Not recorded | - | No qualifying record evidenced |
| Week 5 - Nov 16-22 | Palo Alto Networks / PANW | `0001327567-26-000030` | Nov 18, 2026 16:37:04 | `1b9d3113aa6d4911faee11b74960235b8820acb5` - Nov 22, 2026 17:16:01 | [Archived PANW report](https://github.com/Martingee123/MasteringAI-Desk/blob/1b9d3113aa6d4911faee11b74960235b8820acb5/evidence/lab09/PANW/verified_report.md) | **No** - commit was 4 days 38 minutes 57 seconds after acceptance |
| Week 5 - Nov 16-22 | NVIDIA / NVDA | `0001045810-26-000088` | Nov 17, 2026 16:20:51 | `fa40b5a08a973b511968b4b22ce5cb6fc55ecc46` - Dec 6, 2026 19:40:02 | [Historical NVDA report](https://github.com/Martingee123/MasteringAI-Desk/blob/fa40b5a08a973b511968b4b22ce5cb6fc55ecc46/evidence/checkpoint4/NVDA/verified_report.md) | **No** - historical demonstration; published Dec 6 |
| Week 6 - Nov 23-29 | No qualifying publication located in reviewed public Git record | Not recorded | Not recorded | Not recorded | - | No qualifying record evidenced |
| Week 7 - Nov 30-Dec 6 | Veeva Systems / VEEV | `0001393052-26-000046` | Dec 3, 2026 16:05:19 | `e867bef7b2f0a19f558f59f5ce0fcfa6f0281fb2` - Dec 4, 2026 15:39:34 | [Published report and verification package](https://github.com/Martingee123/MasteringAI-Desk/tree/e867bef7b2f0a19f558f59f5ce0fcfa6f0281fb2/publications/VEEV_2026-12-04) | **Yes** - 25 minutes 45 seconds before deadline |

VEEV's deadline was Dec 4, 2026 at 16:05:19 Eastern. The pinned commit timestamp and accessible GitHub report establish publication 25 minutes 45 seconds before that deadline. The preserved [`verification_summary.json`](publications/VEEV_2026-12-04/verification_summary.json) still says `PENDING_PUSH_AND_PUBLIC_ACCESS_CHECK`; this is stale pre-publication metadata. Its recorded machine-verification results remain historical results for that exact published report. They are not human audits and do not approve any later revised draft. The report SHA-256 remains bound to the published file; neither that report nor its verification record is changed here.

## Client results and hit-rate status

The available saved recommendations in the reviewed report set are NVIDIA's historical **Hold** and VEEV's published **Hold**. These are Investment Advisor judgments, not return forecasts. The repository does not provide a predeclared post-recommendation measurement horizon, complete follow-up prices, or a scored outcome for either recommendation. Therefore no hit rate or client investment return is established.

| Report / ticker | Saved recommendation | Subsequent observed outcome in available evidence | Hit-rate outcome scored |
| --- | --- | --- | --- |
| Historical completed report - NVDA | Hold | No defined follow-up horizon or outcome measurement is recorded. | No |
| Published completed report - VEEV | Hold | No defined follow-up horizon or outcome measurement is recorded. | No |

For future measurement, define the forecast horizon and success rule before scoring, then apply it consistently to every eligible recommendation and record the outcome source and as-of date. Hit rate is recommendations meeting that predeclared rule divided by recommendations with complete eligible outcomes; unobserved cases cannot be counted as hits or silently dropped. Calculate a base rate using the same horizon, outcome rule and eligible population with a documented no-skill or unconditional reference. No such base-rate calculation is present. This report set lists two recommendations and zero scored outcomes; the sample is incomplete and insufficient to establish predictive performance.

## Human audit records

Machine verification is not a human audit. The [human audit index](audits.md) links the reviewer records, source filings, counts and remaining limitations. Both records name Francesco and the date 12/11/2026.

| Audited report | Wrong | Unsupported | Core checklist Missing | Remaining limitations |
| --- | ---: | ---: | ---: | --- |
| [VEEV](FINAL-HUMAN-AUDIT-VEEV.md) | 0 | 1 | 4 | Two qualitative findings require review; two Financial Health indicators are unavailable. |
| [NVIDIA](FINAL-HUMAN-AUDIT-NVDA.md) | 0 | 1 | 4 | Historical report; second live-audit eligibility unconfirmed. The FCF data-availability explanation requires clarification. |

These counts reflect the recorded human decisions, not model verification. VEEV's error count is a minimum because open findings could change it. See the audit index for Not in filings classifications and additional omissions.

## Decision log: implementation choices, corrections and boundaries

These entries distinguish implemented and tested behavior from known limits and proposed work. The [detailed decision log](CHECKPOINT-4-DECISION-LOG.md) records code references and rationale.

| Decision / issue | Implemented response and evidence | Status / boundary |
| --- | --- | --- |
| Fixed orchestration and explicit joins | `one_desk.py` and `agent_team.py` order data, specialist roles, Manager review, bounded owner revision, Advisor reconciliation, independent verification, Worksheet, Numeric Hook and final assembly. | Implemented; saved replay and contract-test evidence is recorded in the validation document. A model cannot route around gates. |
| Separate evidence, prices and financial calculations | SEC filing/accession contexts feed source-bound facts; LSEG close has exact instrument/currency and a strict pre-acceptance cutoff; Python computes eligible metrics. | Implemented; missing/conflicting data remains N/A. Workspace entitlement and live retrieval depend on the analysis machine/account. |
| Fiscal-period/table-context parser edge case | `research_context.py` and `test_research_table_context.py` cover wrapped fiscal-period context and captions such as "percent of total," retaining table context instead of guessing a period. | Implemented and committed; focused parser tests were run for that publication. This is a parser correction, not a new financial conclusion. |
| SEC fiscal-period matching | Facts are selected with dates, units, tags, forms and accessions; annual and quarterly contexts remain distinct and incompatible comparisons are rejected. | Implemented; period normalization cannot override filing context or source evidence. |
| Unsupported peer-relative wording | The saved NVDA Advisor used "premium" without a supplied peer benchmark. The client recommendation and evaluation disclose this as Advisor judgment, not an established peer-relative fact. | The human audit classifies the qualitative premium characterization as unsupported; the numerical P/E calculation is not classified as wrong. |
| Semantic false positives and false negatives | Target metadata, response association, fiscal-period context, and numerical/source checks are handled as distinct checks. | Risk remains: semantic review may reject a supported paraphrase or miss subtle unsupported meaning. Human audits test coverage; machine outcomes do not establish completeness. |
| Bounded human correction | A correction must stay within supplied evidence and authorized claim scope; it cannot alter frozen source files or turn a failed gate into approval. | Boundary; no unrecorded correction or verification pass is claimed. |
| Missing financial data | Missing, incompatible or invalid denominator inputs remain N/A with a reason; deterministic PP&E-only FCF is not replaced by worksheet owner cash flow. | Implemented; N/A means unavailable under this extraction/definition, not zero or necessarily undisclosed by the issuer. |
| What not to delegate to AI | Humans decide whether source lines support material claims, approve investment judgment, score outcomes, conduct audits, confirm their own contributions, and attest to publication timestamps. | AI may assist drafting and search; it cannot sign an audit/contribution statement or attest to a live-publication event. |
| Statistical performance, broader adversarial tests and fresh clone | The saved artifact-consistency evaluation is not a profitability study. | Fresh-clone installation and startup passed; the live workflow stopped at Agent Team with a provider timeout. Broader adversarial tests and end-to-end completion remain unverified. |

## Team contributions - descriptions confirmed

This table preserves the role descriptions in [CHECKPOINT-4-CONTRIBUTIONS.md](CHECKPOINT-4-CONTRIBUTIONS.md). The user reports that each respective member reviewed and approved their description. The confirmation applies to the description and does not add claims about hours or specific commits; no one may sign for another member.

| Member | Confirmed role description (confirmation reported by user) | Confirmation status |
| --- | --- | --- |
| Francesco Boscolo Sale | One Desk & Orchestration Lead: joining the existing pipeline and agent team, fixed execution order, replay and final-report integration. | Confirmed by Francesco, as reported by the user. |
| Martin Gee | Evaluation & Proposal Lead: three-column comparison, desk diagram, Checkpoint 3 documentation and evaluation of component-join changes. | Confirmed by Martin, as reported by the user. |
| Jose Antonio Jijon | Skills & Evidence Lead: seeker, worksheet, Numeric Hook and filing/source verification. | Confirmed by Jose, as reported by the user. |

OpenAI Codex assisted with implementation/debugging and documentation. Assistance and individual authorship must be disclosed under the course policy; confirmation of the descriptions does not infer hours or additional work from Git commit authorship.
