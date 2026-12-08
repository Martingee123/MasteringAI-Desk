# Checkpoint 4 — safe staging and human submission plan

**Draft prepared offline. Nothing has been staged, committed, pushed or submitted.** Branch: `feature/lseg-closes-reader`. Never run the commands below before reviewing the candidate changes and obtaining the required human approvals. Do not modify `main`.

## Package and known open requirements

The [Product Manual](CHECKPOINT-4.md), [evaluation](CHECKPOINT-4-EVALUATION.md), [client recommendation](CHECKPOINT-4-CLIENT-RECOMMENDATION.md), [decision log](CHECKPOINT-4-DECISION-LOG.md), [confirmed member contribution descriptions](CHECKPOINT-4-CONTRIBUTIONS.md) and [validation](CHECKPOINT-4-VALIDATION.md) form the current documentation draft. A small [NVDA review subset](evidence/checkpoint4/NVDA/README.md) provides portable, original-byte sources; the large original run and bulk presentation exports remain excluded.

Before release, retain the confirmed member descriptions as reported by the user; the team must review the financial recommendation, evaluation and complete source diff; and a human must check the official Checkpoint 4 rubric, required evaluation coverage, submission channel and AI-disclosure policy. None of those reviews is assumed complete. There is no CRM report to publish: its stated 24-hour window expired, and no timely publication is claimed.

## Inventory and allowed staging scope

At the start of preparation, `git status --short` contained **25 modified tracked files and 39 untracked entries**, including two generated directories. These were existing working-tree changes, not authored by this documentation task. The inventory below classifies every entry; it does not establish individual authorship or replace human code review. Diff statistics/hunk scopes, existing role instructions and current test/source contracts were inspected. Python source syntax and actual offline tests provide technical validation, not a blanket human endorsement of every pre-existing change.

The new [CHECKPOINT-4-STAGING.txt](CHECKPOINT-4-STAGING.txt) is an **explicit file-path allowlist**, not a staging action. It includes the candidate production/dependency/prompt changes and their tests, manual diagnostic-tool source (not its outputs), current documentation, the scoped `.gitattributes`, and only the explicitly selected review-subset files. It contains no wildcard directory staging. Regenerate/review the list if any further files change; do not silently broaden it.

This checkout uses `core.autocrlf=true`. `.gitattributes` disables text/identity/filter conversions **only under `evidence/checkpoint4/NVDA/`**, preserving copied bytes when Git stores/checks out the review subset. The copied files themselves and every original run/presentation remain unchanged. Do not remove this rule while claiming the supplied hashes reproduce in another clone.

## Always exclude from this submission candidate

- `.env`, `.env.*`, real keys/tokens, SEC identification credentials, private workbooks and local credentials/configuration.
- Full `runs/`, `research_data/`, `.cache/`, `.crewai/`, `.venv/`, Python bytecode and installed dependencies.
- `diagnostics/` (including screenshots, copied browser payloads and temporary rendering harnesses), raw provider traffic and model-request/response directories.
- Bulk `presentations/`, older PDF editions, rendered page images and temporary export folders. The existing PDFs work locally; including specific PDFs later requires a separate, explicit reviewed decision.
- Unrelated team changes not in the reviewed allowlist, temporary files, and Git internals.

Do not use `git add .`, `git add -A`, broad globs, or force-add ignored generated runs. The curator scanned copied/candidate content for exact configured local secrets without printing them; that is not a substitute for a human public-release/privacy review.

## Commands for a human, after review and approval

From the repository root, first confirm the branch and inspect any existing staged work. If the branch is wrong or unexpected staged files exist, stop and resolve ownership; do not reset a teammate's index.

```powershell
git branch --show-current
git status --short
git diff --check
git diff --cached --name-only
git add --dry-run --pathspec-from-file=CHECKPOINT-4-STAGING.txt
```

Review the actual diff and the 25-file/39-entry inventory below, confirm all member paragraphs, verify the documented test output and artifact hashes, and inspect the included public/source evidence. After that approval, the **bounded staging command** is:

```powershell
git add --pathspec-from-file=CHECKPOINT-4-STAGING.txt
git diff --cached --check
git diff --cached --stat
git diff --cached --name-only
```

Compare every staged path to the allowlist. Recheck that no credential, cache, environment, full run or bulk presentation directory entered the index. Review the staged diff privately; do not paste potentially sensitive content into a public channel. If a staged file fails review, stop and make a deliberate correction; no automatic reset is prescribed here.

Only after the human approves the staged contents, the exact proposed commit is:

```powershell
git commit -m "Prepare Team 9 Checkpoint 4 draft and verified NVDA review evidence"
```

**This document does not authorize executing that command.** A draft commit must retain pending-review labels for any review items that remain outstanding; confirmed contribution descriptions do not make the package a final approved submission. Do not claim the code was newly authored by any particular member based on this commit.

After a separate publication approval and confirmation of the intended remote/repository:

```powershell
git push -u origin feature/lseg-closes-reader
git rev-parse HEAD
```

Do not merge or push to `main`. Build a commit-specific repository permalink from the actual pushed commit, check it from the reviewer's access context, and submit the manual, client recommendation, evaluation, decisions, confirmed contributions and evidence links through the **official course channel**. The exact course portal/upload requirements were not available locally and must be supplied/confirmed by a human; no portal or completed submission is invented. Record the actual public publication/submission time and receipt, not a planned timestamp or merely a local commit date. Nothing has been pushed or submitted by this preparation.

## Honest live-report procedure

For any future authorized eligible release: identify the exact accession and authoritative EDGAR acceptance timestamp with timezone, calculate acceptance + 24 hours in America/New_York under the actual course rule, record the deadline before starting, and allow enough time for required verification and publication. Save the real run/view/completion evidence and public artifact URL/time. If qualitative or independent checks remain unresolved, retain their real disposition and do not label a draft verified. If the window is missed, disclose it and obtain an instructor decision; never backdate, overwrite evidence or equate run-start/commit-author times with public publication.

For CRM accession 0001108524-26-000258, the preceding preflight verified acceptance at **2026-12-02 16:06:37 EST**, giving **2026-12-03 16:06:37 EST** as the team's 24-hour deadline. This deadline has expired. No CRM workflow or timely report exists in this preparation. The checkpoint deadline of **December 3, 2026 at 11:59 PM Eastern** is separate. NVDA's completed historical report and earlier PANW evidence do not establish a timely Checkpoint 4 Salesforce publication.

The reference NVDA filing was accepted November 17 and its completed run was generated December 3. It is therefore historical verified-analysis evidence, not proof of publication within that filing's first 24 hours. A required timely live-publication deliverable remains unmet unless an instructor explicitly accepts an alternative or exception; an approved historical analysis does not cure the timing gap.

## Fresh-clone and demo handoff

The allowlist intentionally excludes full runs. The committed review subset supports offline reading and evaluation, not the full GUI/replay demonstration. A teammate who needs the identical interactive saved NVDA view needs a separately approved, secret-reviewed private transfer of the complete original folder and matching presentation edition, preserving all files and paths. Do not alter the original manifest or promote the curated subset as a complete run. The alternative is to present the included Markdown/JSON evidence directly and explicitly disclose that a full GUI archive was not distributed.

## Initial working-tree inventory

The generated table below records all 64 initial status entries. “Candidate” always means review before the explicit staging command; it does not mean already staged or approved. New documentation/evidence/attributes are separately enumerated in the path allowlist.

| Initial status | Path | Classification | Staging treatment |
| --- | --- | --- | --- |
| `M` | `README.md` | Documentation | Candidate: updated Checkpoint 4 entry point |
| `M` | `agent_team.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `agent_team_ui.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `claim_validation.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `closes_reader.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `desk_continuation.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `desk_evidence.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `desk_verifier.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `equity_desk.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `insight_contract.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `one_desk.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `requirements.txt` | Dependency specification | Candidate: production dependency change; no environments/wheels included |
| `M` | `research_roles.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `roles/financial_analyst.txt` | Production prompt | Candidate: pre-existing role/Verifier changes; unchanged by this preparation |
| `M` | `roles/investment_advisor.txt` | Production prompt | Candidate: pre-existing role/Verifier changes; unchanged by this preparation |
| `M` | `roles/research_analyst.txt` | Production prompt | Candidate: pre-existing role/Verifier changes; unchanged by this preparation |
| `M` | `roles/strategy_manager.txt` | Production prompt | Candidate: pre-existing role/Verifier changes; unchanged by this preparation |
| `M` | `roles/verifier.txt` | Production prompt | Candidate: pre-existing role/Verifier changes; unchanged by this preparation |
| `M` | `semantic_evidence.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `spinoff_worksheet.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `M` | `test_semantic_request_provenance.py` | Tests | Candidate: offline regression source, not generated results |
| `M` | `ui/app.js` | Production GUI / presentation source | Candidate: existing dashboard/rendering/export implementation |
| `M` | `ui/index.html` | Production GUI / presentation source | Candidate: existing dashboard/rendering/export implementation |
| `M` | `ui/style.css` | Production GUI / presentation source | Candidate: existing dashboard/rendering/export implementation |
| `M` | `verify_spinoff_worksheet.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `??` | `dashboard_views.py` | Production GUI / presentation source | Candidate: existing dashboard/rendering/export implementation |
| `??` | `diagnostics/` | Generated artifacts | EXCLUDE: screenshots, exports, QA payloads; not production source |
| `??` | `lseg_closes_reader.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `??` | `lseg_handshake_check.py` | Manual diagnostic tool source | Candidate: network-capable if explicitly run; no executions/results included |
| `??` | `lseg_resolution_check.py` | Manual diagnostic tool source | Candidate: network-capable if explicitly run; no executions/results included |
| `??` | `market_price_provenance.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `??` | `presentation_design.py` | Production GUI / presentation source | Candidate: existing dashboard/rendering/export implementation |
| `??` | `presentation_pdf.py` | Production GUI / presentation source | Candidate: existing dashboard/rendering/export implementation |
| `??` | `presentation_reports.py` | Production GUI / presentation source | Candidate: existing dashboard/rendering/export implementation |
| `??` | `presentations/` | Generated artifacts | EXCLUDE: screenshots, exports, QA payloads; not production source |
| `??` | `qualitative_review.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `??` | `render_presentation_pages.ps1` | Offline presentation tool source | Candidate: local Windows PDF rasterizer; no rendered pages included |
| `??` | `review_required_report.py` | Production Python source | Candidate: existing orchestration, evidence, pricing or verification implementation |
| `??` | `test_advisor_revision_fiscal_year.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_agent_contract_integration.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_agent_evidence_discipline.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_agent_generation_guide.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_audit_tabs.js` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_claim_contract_repairs.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_claim_revision_feedback.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_dashboard_ui.js` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_dashboard_views.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_fiscal_year_insight_spacing.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_insight_verifier_compatibility.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_lab05_scope.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_lseg_closes_reader.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_lseg_connection.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_lseg_handshake_check.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_one_desk_end_to_end.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_presentation_design.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_presentation_reports.js` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_presentation_reports.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_qualitative_review_gate.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_research_market_evidence.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_review_required_report.js` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_review_required_report.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_review_responsibilities.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_semantic_target_reliability.py` | Tests | Candidate: offline regression source, not generated results |
| `??` | `test_valuation_input_extraction.py` | Tests | Candidate: offline regression source, not generated results |

Initial count: 64 entries (25 tracked modifications and 39 untracked entries). Proposed allowlist: **95 exact file paths**, including the new documentation/configuration and 24 review-bundle files (22 original copies, their review manifest and README). The two generated directory entries are excluded. No index mutation has been performed.

## December 6 audit correction

The initial inventory above is historical, not current. The current worktree has 27 modified tracked files, 112 untracked entries and no staged paths. The exact-path candidate allowlist in CHECKPOINT-4-STAGING.txt now has 148 entries and includes the README's documented launcher/workflow code and related tests. It excludes VEEV-specific files and artifacts, backups, authorization material, generated directories, full runs and bulk presentations. The list is not yet human-approved: inspect every path and diff, especially the newly included workflow and correction modules, before using the staging command. Do not use the old 25/39/64 counts or 95-path count as current facts.

No remote push, public artifact or Brightspace submission receipt was found in the local materials inspected. The live-window facts below are historical saved preflight facts, not freshly verified in this audit.
