# Checkpoint 4 Validation Record

**Executed December 3, 2026 during offline submission preparation.** No production Python, JavaScript, role prompt, financial formula, semantic rule or frozen source artifact was changed for this documentation task. Only documentation, an explicit staging path list, scoped review-bundle Git attributes and a curated byte-identical review subset were prepared. No ticker workflow, SEC/LSEG/model request, installation, commit, push or submission was performed.

## Environment and executed checks

- Windows PowerShell; Python **3.13.14**, Node **v24.20.0**.
- Installed CrewAI **1.15.34**, lseg-data **2.1.1**, pypdf **6.21.3**, pandas **2.3.3**. This is the observed environment, not a lockfile or a claim that a clean installation was performed today.
- **310 Python tests passed** using discovery of root `test_*.py` files with external socket connections and DNS blocked. Negative fixture cases deliberately reject unsupported output and provider failures; their diagnostic messages are expected test output.
- **Four JavaScript suites passed:** audit-tab saved-contract/security tests, dashboard status/security tests, presentation GUI tests and REVIEW_REQUIRED GUI tests. Their inert DOM/fetch fixtures do not contact providers.
- The actual complete NVDA folder passed saved verification provenance, saved worksheet provenance and read-only `one_desk.replay`, including exact final-report composition and Numeric Hook validation. No analyst, Manager, semantic model or worksheet judgment was called during replay.
- **110/110 original manifest-bound evidence hashes** matched. All 22 curated source copies matched their originals and their separate review-subset hash inventory. Client thesis/reason quotations were checked against the saved `view.json`.
- Documentation relative paths, local heading anchors, evaluation values, staging allowlist, exact configured credential-value absence, source immutability, protected run/cache/presentation immutability and `git diff --check` are checked before handoff. Nothing was actually staged.

Packaging checks completed: **109 local document links/anchors**, **95 explicit staging candidates**, **22 original-byte evidence copies** and their hash inventory, and **24 review-bundle files** checked against Git's computed raw blob bytes with conversions disabled. All **2,196 pre-existing run/research-data/cache/presentation files** and all original root Python files remained unchanged. The Git index was empty at handoff. The count of 95 is a candidate allowlist, not a claim that anything was staged or approved.

The completed historical run separately records **5/5 qualitative sections APPROVED, 40/40 correct marks and 8/8 supported semantic decisions**. Those are saved production outcomes; this preparation does not invent a new live approval or a human financial review. Marks include source/semantic checks and are not 40 independent numerical tests.

## Reproduce the offline Python suite

From the repository root with dependencies installed, use PowerShell:

```powershell
@'
import contextlib, io, os, socket, sys, unittest
from unittest.mock import patch
os.environ['CREWAI_TELEMETRY_DISABLED'] = 'true'
os.environ['OTEL_SDK_DISABLED'] = 'true'
original = socket.socket.connect
def connect(sock, *args, **kwargs):
    caller = sys._getframe(1)
    if caller.f_code.co_name == '_fallback_socketpair' and caller.f_globals.get('__name__') == 'socket':
        return original(sock, *args, **kwargs)
    raise AssertionError('External networking blocked')
def blocked(*args, **kwargs):
    raise AssertionError('External networking blocked')
with patch.object(socket.socket, 'connect', connect), patch.object(socket.socket, 'connect_ex', blocked), patch.object(socket, 'getaddrinfo', blocked), contextlib.redirect_stdout(io.StringIO()):
    result = unittest.TextTestRunner(verbosity=1).run(unittest.defaultTestLoader.discover('.', pattern='test_*.py'))
raise SystemExit(not result.wasSuccessful())
'@ | python -B -
```

The narrow Windows exception permits only the standard-library internal socket-pair constructor used by the event loop. It does not allow external destinations. Fictional integration tests create temporary issuers/runs and substitute external service boundaries. They exercise real production validators and final assembly; they are not new real-ticker runs. A future added test may change the test count; retain the actual command output, not a copied stale count.

## Reproduce JavaScript checks

```powershell
node --check ui/app.js
node test_audit_tabs.js
node test_dashboard_ui.js
node test_presentation_reports.js
node test_review_required_report.js
git diff --check
```

The audit-tab test uses the actual saved NVDA contracts if that original local run and presentation exist; on a fresh clone without them it explicitly reports fictional-fixture coverage instead. Do not claim the full saved-contract test was reproduced on a machine where the full artifacts were not transferred. The current preparation used the actual local artifacts. Previous desktop screenshot QA is local under `diagnostics/structured_audit_ui_qa/`; it is not indiscriminately included in staging, and no new browser run is claimed for this documentation task.

## Saved replay and evidence boundaries

The working saved-run replay command, executed for this preparation under blocked external networking, is equivalent to:

```powershell
python -B -u one_desk.py --replay "runs/desk/NVDA_2026-12-03_12-40-51_629123"
```

Replay validates saved output; it does not regenerate a model verdict or certify current investment conditions. The 22-file [review subset](evidence/checkpoint4/NVDA/README.md) cannot replay the 110-file original evidence contract. The [Product Manual](CHECKPOINT-4.md) explains a fresh clone's full-run transfer requirement.

The table's mid-case and capitalization-detail omissions were verified against the actual final report and worksheet; they are disclosed, not normalized into a claimed pass on exhaustive report coverage. The contribution descriptions have been confirmed by their respective members, as reported by the user; official-rubric compliance remains a human task. The expired CRM live-publication window remains unresolved by any test result.

## December 6, 2026 package audit addendum

This is a documentation and path-integrity audit only; it does not rerun the suites listed above. The Dec. 3 validation record remains a historical record of that execution. The current worktree has 27 modified tracked files and 112 untracked entries (139 status rows); the index is empty. The previous 25/39/64 inventory and 95-path staging count describe the Dec. 3 snapshot and are stale for the current tree.

The explicit allowlist now contains 148 exact paths. It includes the documented optimized_agent_team_ui.py launcher, its resh_research_context.py workflow dependency, other current course/correction/verification runtime modules, and matching offline tests, while keeping VEEV correction artifacts, backups, authorizations, diagnostics, full runs, and bulk presentations excluded. All allowlist paths existed at audit time; no wildcard or directory path is present. This is a candidate list for human review, not approval to stage. Review the complete diff and confirm runtime dependency closure before staging.

git diff --check passes; Git reports only its configured LF-to-CRLF notices for four files. Local Markdown links and anchors in the package and review-bundle README resolve. The 22 copied NVDA files match their saved source bytes and SHA-256 inventory. No sensitive-path names were found in the allowlist. A path-name check cannot establish that a file's contents are safe for public release; the human release review remains required.

The checkpoint deadline has passed. The CRM 24-hour live-publication window is documented as expired based on the prior saved preflight; this audit made no SEC request and found no local public-publication URL, Brightspace receipt, or new event timestamp. The NVDA run is a historical demonstration, not a timely live publication. Do not represent this package as satisfying the live-publication requirement without an instructor-approved alternative.
