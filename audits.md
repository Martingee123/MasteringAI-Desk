# Team 9 Human Audits

FIN 67110 - Mastering AI for Finance

**Ready Check: NOT YET PERFORMED.**

## Methodology and review status

The audit worksheets compare the cited research reports with the saved 10-K, 10-Q, earnings release, and available price provenance. They distinguish reported values from calculations and investment judgments; saved machine-verification marks are not a substitute for human review. Reviewer Francesco recorded the date 12/11/2026 and the status FINISH in both worksheets. The tables also retain findings marked REQUIRES REVIEW, so final counts and completion of those findings remain unresolved.

Counts below include only individually identified claims with an unambiguous recorded human decision; they are confirmed minimums, not final totals. Wrong + Unsupported means Wrong plus Unsupported. Findings marked REQUIRES REVIEW and the partial finding are excluded until their claim-level classifications are clear. NOT IN FILINGS remains a separate recorded category and is not automatically an error or Missing. The VEEV historical PENDING_PUSH_AND_PUBLIC_ACCESS_CHECK label is publication metadata, not a pending reviewer decision.

## VEEV

[Open the VEEV human audit](FINAL-HUMAN-AUDIT-VEEV.md). VEEV is a qualifying timely live report. The saved Advisor recommendation was Hold. The audit identifies missing free cash flow and three missing latest-release claims among the eleven core rows; a separate Financial Health row covering two ratios is also marked Missing, without separately classifying each ratio.

- **Confirmed minimum Wrong:** 0 claims.
- **Confirmed minimum Unsupported:** 0 claims. Confirmed minimum errors (Wrong + Unsupported): 0.
- **Confirmed minimum Missing:** 4 individually identified core claims: free cash flow and the three latest-release claims. A fifth Missing row combines total debt / equity and interest coverage; its individual-claim count is unresolved and excluded from the minimum.
- **Unresolved findings:** 3 qualitative rows marked REQUIRES REVIEW: market positioning, valuation, and future developments. Their final claim classifications are not recorded. The combined Financial Health Missing row also needs claim-level clarification. The valuation prompt contains a preliminary unsupported flag, not a final human Unsupported decision.
- **Recorded Not in filings:** 2 rows, including the saved investment judgment.
- **Sources:** 10-K accession `0001393052-26-000014`, 10-Q accession `0001393052-26-000036`, and 8-K earnings release accession `0001393052-26-000046`; see the [source inventory](FINAL-HUMAN-AUDIT-VEEV.md#filing-and-source-inventory) for saved paths and periods.

## NVIDIA

[Open the NVIDIA human audit](FINAL-HUMAN-AUDIT-NVDA.md). NVIDIA is a historical completed report, not a qualifying 24-hour live publication. Its eligibility as the second required live-report audit remains unconfirmed. The saved Advisor recommendation was Hold.

- **Confirmed minimum Wrong:** 0 claims.
- **Confirmed minimum Unsupported:** 0 claims. Confirmed minimum errors (Wrong + Unsupported): 0.
- **Confirmed minimum Missing:** 4 individually identified core claims: free cash flow and three latest-release claims.
- **Unresolved findings:** 3 qualitative rows: market positioning and future developments are marked REQUIRES REVIEW; valuation is marked UNSUPPORTED/ PARTIAL. The valuation row identifies a premium/high P/E concern alongside a separate FCF concern, but the partial finding does not unambiguously classify individual claims. It is excluded from the confirmed Unsupported count pending clarification; the whole section is not counted as Wrong.
- **Recorded Not in filings:** 1 row, concerning the investment judgment.
- **Sources:** 10-K accession `0001045810-26-000021`, 10-Q accession `0001045810-26-000075`, and 8-K earnings release accession `0001045810-26-000088`; see the [source inventory](FINAL-HUMAN-AUDIT-NVDA.md#saved-filing-and-evidence-inventory) for saved paths and periods.

## Known limitations

- Both audits contain qualitative findings explicitly requiring review. NVIDIA's partial unsupported finding needs a claim-level count before a final error total can be established.
- NVIDIA's previous-period full 10-Q text is not included in its review subset; prior-period inputs are retained as XBRL provenance.
- The NVIDIA worksheet records that the official checklist page could not be opened during preparation. It should be checked directly as stated in that audit.
- Historical LSEG observations are not live prices. Advisor recommendations are judgments, not verified outcomes.
- Ready Check has not been performed; NVIDIA's second-live-audit eligibility remains unconfirmed.
