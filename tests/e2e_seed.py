"""Seed the browser review test (frontend/e2e/review.spec.ts): run the scripted 8-page report through the
real graph up to the reviewer's decision, with the scripted coverage reviewer, investigator and second
check from the backend tests. No API key and no model calls.

    python tests/e2e_seed.py data/e2e-review

The folder is emptied first, so it must be a test folder named e2e-*.
"""
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path[:0] = [str(ROOT / "tests"), str(ROOT / "backend")]

from fastapi.testclient import TestClient  # noqa: E402

from bursa import investigation, verification  # noqa: E402
from bursa.app import create_app  # noqa: E402
from bursa.coverage import HaikuReviewer  # noqa: E402
from bursa.settings import Settings  # noqa: E402
from pdf_fixtures import investigation_pdf  # noqa: E402
from test_evidence import Reviewer  # noqa: E402
from test_investigation import ScriptedInvestigator, SecondCheck, wait  # noqa: E402

ISSUER = "E2E review fixture"


def main(folder):
    data_dir = (ROOT / folder).resolve()
    if not data_dir.name.startswith("e2e-") or data_dir.parent != (ROOT / "data").resolve():
        raise SystemExit(f"Refusing to empty {data_dir}: use a data/e2e-* folder.")
    shutil.rmtree(data_dir, ignore_errors=True)
    reviewer = Reviewer()
    HaikuReviewer.review = lambda self, units: reviewer.review(units)
    investigation.HaikuInvestigator = ScriptedInvestigator
    verification.ModelVerifier = SecondCheck
    settings = Settings(bursa_data_dir=data_dir, bursa_workflow_mode="evidence", bursa_extraction_backend="native", anthropic_api_key="", _env_file=None)
    with TestClient(create_app(settings)) as client:
        assessment_id = client.post("/assessments", data={"issuer": ISSUER, "fiscal_year_end": "2025-12-31"},
                                    files={"file": ("report.pdf", investigation_pdf())}).json()["id"]
        client.post(f"/assessments/{assessment_id}/run")
        wait(client, assessment_id, "ready_for_review")
    print(f"Seeded {assessment_id} in {data_dir}: ready for review.")


if __name__ == "__main__":
    main(sys.argv[1] if len(sys.argv) > 1 else "data/e2e-review")
