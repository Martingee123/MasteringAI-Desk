"""Future Standard Run entry point. Never used for historical continuation."""
import sys
import time

STARTED = time.monotonic()

if __name__ == '__main__':
    if len(sys.argv) == 3 and sys.argv[1] == '--replay':
        from pathlib import Path
        import course_evidence
        folder = Path(sys.argv[2])
        if not course_evidence.MARKER.search((folder/'compiled_report.md').read_text(encoding='utf-8')):
            raise SystemExit('Use one_desk.py for historical saved-run replay.')
        course_evidence.install_verifier()
        import one_desk
        raise SystemExit(one_desk.main(['--replay', str(folder)]))
    if any(arg in {'--continue', '--replay', '--finalize', '--reuse-desk', '--saved-screen'}
           for arg in sys.argv[1:]):
        raise SystemExit('Use the original saved-run entry point for historical workflows.')
    import course_workflow
    raise SystemExit(course_workflow.main(STARTED))
