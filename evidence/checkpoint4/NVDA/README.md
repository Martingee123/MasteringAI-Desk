# NVIDIA — curated Checkpoint 4 review evidence

Source: `runs/desk/NVDA_2026-12-03_12-40-51_629123`.

This directory contains **22 explicitly selected, byte-identical copies**, approximately 1.47 MB before this README and the review manifest. It is a review subset, **not a complete replay/continuation archive or a new completed run**. The original desk manifest references 110 evidence files; many are intentionally omitted. Do not place this subset under `runs/desk/` and expect the production completion validator to accept it.

- [Final desk report](desk_report.md), [verified team report](verified_report.md) and [compiled specialist report](compiled_report.md).
- [Facts](facts.json), [metrics](metrics.json), [Financial Health](financial_health.json), [evidence catalog](evidence_catalog.json) and [run metadata](run.json).
- [Market price](market_price.json), [filing cutoff](filing_time.json) and [frozen Advisor view](view.json).
- [Final qualitative review](review_final.json), [verification marks](verification_marks.json), [semantic decisions](verifier_semantic_results.json) and [approved structured role output](role_outputs.json). These normalized records are not raw provider response envelopes.
- [Original worksheet](spinoff_worksheet_20261203_124256_957725_44506684.md) and [worksheet JSON](spinoff_worksheet_20261203_124256_957725_44506684.json).
- [10-K](10-K.txt), [10-Q](10-Q.txt), [8-K](8-K.txt) and [earnings release](earnings_release.txt), with original text line numbering preserved.
- [Original completed manifest](desk_manifest.json), unchanged, and a separate [review-subset inventory](review_bundle_manifest.json) listing exactly which original files were copied and their SHA-256 hashes.

The evidence copies passed an exact-match scan for the configured local API keys and SEC identification string without displaying those values. No `.env`, credentials, raw API request/response envelopes, cache, model-request folder, PDF export or bulk run directory was copied. Human review of source redistribution and privacy remains required before public publication. The machine checks do not assert a new human review or investment guarantee.

See [evaluation](../../../CHECKPOINT-4-EVALUATION.md) and [client recommendation](../../../CHECKPOINT-4-CLIENT-RECOMMENDATION.md). Full saved-run and presentation transfer requirements are described in the [Product Manual](../../../CHECKPOINT-4.md).
