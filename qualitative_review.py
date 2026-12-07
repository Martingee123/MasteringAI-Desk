"""Fail-closed acceptance checks for the mandatory Strategy Manager review."""

from pathlib import Path
import hashlib
import json


class QualitativeReviewError(ValueError):
    """A saved final review is missing, incomplete, or failed."""


# Only TeamManager's final gate raises this after persisting bounded revisions.
# Other missing evidence, malformed responses and provider errors remain errors.
from research_roles import RoleError


class ReviewRequired(RoleError):
    """The completed bounded qualitative review requires human correction."""


REVIEW_UNRESOLVED_MARKER = "**Mandatory qualitative review unresolved; this draft is not approved.**"


def section_disposition(check):
    """Derive acceptance from findings, never from a model-authored status label."""
    from claim_validation import PRESENTATION_NOTES
    if (not isinstance(check, dict) or type(check.get('passed')) is not bool
            or not isinstance(check.get('issues'), list)
            or not isinstance(check.get('notes', []), list)
            or any(field in check and type(check[field]) is not bool
                   for field in ('insight_present', 'insight_not_headline_restatement'))
            or any(not isinstance(note, str) or note not in PRESENTATION_NOTES
                   for note in check.get('notes', []))):
        return 'INCOMPLETE'
    if check['issues'] or not check['passed']:
        return 'UNAPPROVED'
    if any(check.get(field) is False for field in ('insight_present', 'insight_not_headline_restatement')):
        return 'UNAPPROVED'
    return 'APPROVED_WITH_NOTES' if check.get('notes') else 'APPROVED'


def review_disposition(review):
    status = review_status(review)
    if any(value in {'missing', 'incomplete'} for value in status.values()):
        return 'INCOMPLETE'
    if any(value != 'passed' for value in status.values()):
        return 'UNAPPROVED'
    return ('APPROVED_WITH_NOTES' if any(review['checks'][part].get('notes') for part in _parts())
            else 'APPROVED')


def record_dispositions(review):
    """Attach derived statuses to a new review; legacy saved reviews need no rewrite."""
    for check in review['checks'].values():
        check['disposition'] = section_disposition(check)
    review['disposition'] = review_disposition(review)
    return review


def _parts():
    # Import lazily so deterministic saved-run readers do not load agent code
    # unless they actually validate a review.
    import research_roles
    return research_roles.PARTS


def review_status(review):
    """Return required-section status without trusting malformed review data."""
    if (not isinstance(review, dict) or not isinstance(review.get("checks"), dict)
            or set(review['checks']) != set(_parts())):
        return {part: "missing" for part in _parts()}
    checks = review["checks"]
    status = {}
    for part in _parts():
        check = checks.get(part)
        disposition = section_disposition(check)
        if (disposition == 'INCOMPLETE' or
                check.get('disposition', disposition) != disposition):
            status[part] = "incomplete"
        elif disposition == 'UNAPPROVED':
            status[part] = "failed"
        else:
            status[part] = "passed"
    return status


def review_approved(review):
    return (all(value == "passed" for value in review_status(review).values())
            and review.get('disposition', review_disposition(review)) == review_disposition(review))


def require_review(review):
    status = review_status(review)
    if isinstance(review, dict) and review.get('disposition', review_disposition(review)) != review_disposition(review):
        raise QualitativeReviewError('Saved review disposition conflicts with its required section findings.')
    rejected = [part for part, result in status.items() if result != "passed"]
    if rejected:
        names = "; ".join(rejected)
        raise QualitativeReviewError(
            "Mandatory qualitative review was failed or incomplete for: " + names +
            ". Review the saved findings in review_final.json; no approved report was published."
        )
    return True


def require_saved_review(folder):
    folder = Path(folder)
    if ((folder / 'verification_integration.json').exists()
            or (folder / 'integration_source_history').exists()):
        from verification_integration import validate_review
        validate_review(folder)
    candidate_markers = ('human_correction_manifest.json', 'human_authorization.json',
                         'human_review_binding.json', 'human_review_started.json')
    if any((folder / name).exists() for name in candidate_markers):
        if not (folder / 'human_correction_manifest.json').is_file():
            raise QualitativeReviewError('Human candidate provenance manifest is missing.')
        from human_correction import validate_candidate
        validate_candidate(folder, require_review=True)
    if (folder / 'review_required_manifest.json').exists() or (folder / 'review_required_report.md').exists():
        raise QualitativeReviewError('REVIEW_REQUIRED draft cannot be promoted through verified replay or continuation.')
    path = folder / "review_final.json"
    try:
        review = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        raise QualitativeReviewError(
            "Mandatory qualitative review is missing or unreadable. Preserve the run and inspect review_final.json before reuse."
        ) from None
    require_review(review)
    compiled = folder / "compiled_report.md"
    if compiled.is_file():
        try:
            draft = compiled.read_text(encoding="utf-8")
        except (OSError, UnicodeError):
            raise QualitativeReviewError("Saved compiled report is unreadable; review approval cannot be confirmed.") from None
        if (REVIEW_UNRESOLVED_MARKER in draft
                or "Submitted recommendation (NOT APPROVED):" in draft):
            raise QualitativeReviewError(
                "Saved report records an unresolved qualitative review. Preserve the run and inspect its original findings."
            )
    manifest_path = folder / "desk_manifest.json"
    if manifest_path.is_file():
        try:
            manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            raise QualitativeReviewError("Saved desk manifest is unreadable; review provenance cannot be confirmed.") from None
        if not isinstance(manifest, dict):
            raise QualitativeReviewError("Saved desk manifest is malformed; review provenance cannot be confirmed.")
        if manifest.get("status") == "completed":
            evidence = manifest.get("evidence")
            expected = evidence.get("review_final.json") if isinstance(evidence, dict) else None
            actual = hashlib.sha256(path.read_bytes()).hexdigest()
            if not isinstance(expected, str) or expected != actual:
                raise QualitativeReviewError(
                    "Saved final review differs from completed-run evidence provenance; preserve the run for diagnosis."
                )
    return True
