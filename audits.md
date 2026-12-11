# Team 9 Human Audits

FIN 67110 - Mastering AI for Finance

**Ready Check: NOT YET PERFORMED.**

## Fresh-clone reproducibility test

On December 11, 2026, Francesco tested a fresh clone on a clean Windows virtual machine using Python 3.13. The results were reported as follows:

| Check | Result |
| --- | --- |
| Git clone | PASS |
| Dependency installation | PASS |
| Main environment pip check | PASS |
| LSEG environment pip check | PASS |
| GUI startup | PASS |
| Seeker | PASS |
| Selection | PASS |
| Agent Team | BLOCKED - provider ConnectTimeout |
| Final report generation | NOT COMPLETED |

TCP connectivity to the Purdue gateway `genai.rcac.purdue.edu:443` failed from both the virtual machine and the development PC. Installation and application startup reproducibility were demonstrated; end-to-end report generation remains unverified in the fresh-clone environment. The Ready Check is not claimed as passed.

## Methodology and review status

The audit worksheets compare the cited research reports with the saved 10-K, 10-Q, earnings release, and available price provenance. They distinguish reported values from calculations and investment judgments; saved machine-verification marks are not a substitute for human review. Reviewer Francesco recorded 12/11/2026 and FINISH in both worksheets. VEEV retains two findings marked REQUIRES REVIEW; NVIDIA identifies an FCF limitation requiring clarification. The NVIDIA qualitative section's introductory text still says decisions are pending, although its table now contains recorded decisions.

Counts cover individually identified claims with recorded human decisions. Errors are Wrong plus Unsupported; an unavailable ratio or a Not in filings classification is reported separately. Open findings may change the final totals. The VEEV historical PENDING_PUSH_AND_PUBLIC_ACCESS_CHECK label is publication metadata, not a pending reviewer decision.

## VEEV

[Open the VEEV human audit](FINAL-HUMAN-AUDIT-VEEV.md). VEEV is a qualifying timely live report. The saved Advisor recommendation was Hold. The audit identifies missing free cash flow and three missing latest-release claims among the eleven core rows; a separate Financial Health row covering two ratios is also marked Missing, without separately classifying each ratio.

- **Errors: 1 confirmed minimum:** 0 Wrong and 1 Unsupported qualitative claim. The reviewer identifies the characterization of the P/E as "high" as unsupported; the P/E calculation is not classified as wrong.
- **Core checklist Missing: 4 claims:** free cash flow and the three latest-release claims.
- **Financial Health unavailable: 2 indicators:** total debt / equity and interest coverage are N/A in a single row marked Missing; they are separate from the four core checklist claims.
- **Additional material omissions:** none separately classified as Missing in the worksheet.
- **Not in filings: 2 recorded rows:** annual debt / equity and the investment recommendation.
- **Unresolved: 2 qualitative findings:** market positioning and future developments remain REQUIRES REVIEW for attribution and forward-looking wording; their outcomes could affect the final count.
- **Sources:** 10-K accession `0001393052-26-000014`, 10-Q accession `0001393052-26-000036`, and 8-K earnings release accession `0001393052-26-000046`; see the [source inventory](FINAL-HUMAN-AUDIT-VEEV.md#filing-and-source-inventory) for saved paths and periods.

## NVIDIA

[Open the NVIDIA human audit](FINAL-HUMAN-AUDIT-NVDA.md). NVIDIA is a historical completed report, not a qualifying 24-hour live publication. Its eligibility as the second required live-report audit remains unconfirmed. The saved Advisor recommendation was Hold.

- **Errors: 1 recorded:** 0 Wrong and 1 Unsupported qualitative claim. The reviewer identifies the characterization of the P/E as premium or high as unsupported; the P/E calculation is not classified as wrong.
- **Core checklist Missing: 4 claims:** free cash flow and three latest-release claims.
- **Financial Health unavailable: 1 prior-period value:** debt / equity is N/A because a required prior current-debt input is absent. The reviewer marked the ratio row Correct; this is not counted as a missing core claim.
- **Additional material omission:** Q4 revenue guidance and the no-China-compute assumption are noted as omitted in the future-developments discussion, separately from the core Missing count; the row is classified NOT IN FILINGS, not Missing.
- **Not in filings: 2 recorded rows:** future developments and strategic recommendations, and the investment recommendation.
- **Unresolved limitation: 1:** the reviewer says the free-cash-flow data-availability explanation requires clarification. This is not counted as an additional error or Missing claim.
- **Sources:** 10-K accession `0001045810-26-000021`, 10-Q accession `0001045810-26-000075`, and 8-K earnings release accession `0001045810-26-000088`; see the [source inventory](FINAL-HUMAN-AUDIT-NVDA.md#saved-filing-and-evidence-inventory) for saved paths and periods.

## Known limitations

- VEEV has two qualitative findings marked REQUIRES REVIEW. NVIDIA's FCF data-availability explanation requires clarification; its qualitative table contains recorded decisions despite the stale introductory pending language.
- NVIDIA's previous-period full 10-Q text is not included in its review subset; prior-period inputs are retained as XBRL provenance.
- The NVIDIA worksheet records that the official checklist page could not be opened during preparation. It should be checked directly as stated in that audit.
- Historical LSEG observations are not live prices. Advisor recommendations are judgments, not verified outcomes.
- Ready Check has not been performed; NVIDIA's second-live-audit eligibility remains unconfirmed.
