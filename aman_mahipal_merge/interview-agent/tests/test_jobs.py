"""JD-based flow: job board sends a JD -> TA generates + approves -> candidate opens the job link -> own attempt.

Mock AI + temporary data folder: no API key, never touches real data.  Run:  python -m pytest -q
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["AI_MOCK"] = "1"
os.environ["ADMIN_TOKEN"] = ""
os.environ["INTEGRATION_KEY"] = "test-key"
os.environ["OPEN_JOB_LINKS"] = "1"   # this test covers the open link; off by default
os.environ.setdefault("DATA_DIR", tempfile.mkdtemp(prefix="jd-agent-test-"))
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

KEY = {"X-Api-Key": "test-key"}
JD = {"jd_id": "board-42", "role_title": "Cloud Network Engineer", "seniority": "senior", "location": "Remote",
      "job_description": "Design hybrid network connectivity between on-prem data centres and Azure/AWS with PCI DSS."}


def test_job_board_to_candidate_flow():
    with TestClient(app) as c:
        # Sample JDs are loaded on first start.
        assert any(j["jd_id"] == "sample-001" for j in c.get("/api/jobs", headers=KEY).json())

        # Job board side: key required, then add a JD.
        assert c.post("/api/jobs", json=JD).status_code == 401
        status = c.post("/api/jobs", json=JD, headers=KEY).json()
        assert status["interview_status"] == "needs_questions" and status["interview_ready"] is False
        link_token = status["interview_link"].rsplit("/", 1)[-1]

        # Candidate can't start before it's live.
        assert c.get(f"/api/job/{link_token}").json()["open"] is False
        assert c.post(f"/api/job/{link_token}/start", json={"candidate_name": "A", "candidate_email": "a@x.com"}).status_code == 409

        # TA: generate, add one, approve.
        job = next(j for j in c.get("/api/admin/jobs").json() if j["jd_id"] == "board-42")
        job = c.post(f"/api/admin/jobs/{job['id']}/generate", json={"num_questions": 2}).json()
        assert job["status"] == "in_review" and len(job["questions"]) == 2 and job["seniority"] == "senior"
        extra = c.post(f"/api/admin/jobs/{job['id']}/questions/generate", json={"category": "experience"}).json()
        saved = c.put(f"/api/admin/jobs/{job['id']}", json={"questions": job["questions"] + [extra], "briefing": "Hi"}).json()
        assert len(saved["questions"]) == 3
        assert c.post(f"/api/admin/jobs/{job['id']}/publish").json()["status"] == "live"
        assert c.get("/api/jobs/board-42", headers=KEY).json()["interview_ready"] is True

        # Candidate: bad email rejected; good one gets their own attempt; same email resumes it.
        assert c.post(f"/api/job/{link_token}/start", json={"candidate_name": "A", "candidate_email": "nope"}).status_code == 422
        first = c.post(f"/api/job/{link_token}/start", json={"candidate_name": "Ana", "candidate_email": "ana@x.com"}).json()
        again = c.post(f"/api/job/{link_token}/start", json={"candidate_name": "Ana", "candidate_email": "ANA@x.com"}).json()
        other = c.post(f"/api/job/{link_token}/start", json={"candidate_name": "Bo", "candidate_email": "bo@x.com"}).json()
        assert first["link"] == again["link"] and again["resumed"] is True and other["link"] != first["link"]
        info = c.get(f"/api/interview/{first['link'].rsplit('/', 1)[-1]}").json()
        assert info["total_questions"] == 3 and info["candidate_name"] == "Ana" and info["details_pending"] is False

        # Same jd_id with new text -> back to needs_questions; closing blocks new candidates.
        changed = c.post("/api/jobs", json={**JD, "job_description": JD["job_description"] + " Also Terraform."}, headers=KEY).json()
        assert changed["interview_status"] == "needs_questions"
        c.post(f"/api/admin/jobs/{job['id']}/close")
        assert c.get(f"/api/job/{link_token}").json()["closed"] is True


def test_job_board_invites_candidate_and_reads_results():
    """Staff Augmentation app side: it already knows the candidate, so it asks for their link (no form)."""
    jd = {**JD, "jd_id": "staffaug-7", "role_title": "Workday Integration Lead"}
    with TestClient(app) as c:
        c.post("/api/jobs", json=jd, headers=KEY)
        body = {"candidate_name": "Ravi K", "candidate_email": "ravi@x.com"}
        assert c.post("/api/jobs/staffaug-7/invite", json=body).status_code == 401          # key required
        assert c.post("/api/jobs/nope/invite", json=body, headers=KEY).status_code == 404
        assert c.post("/api/jobs/staffaug-7/invite", json=body, headers=KEY).status_code == 409  # not live yet

        job = next(j for j in c.get("/api/admin/jobs").json() if j["jd_id"] == "staffaug-7")
        c.post(f"/api/admin/jobs/{job['id']}/generate", json={"num_questions": 2})
        c.post(f"/api/admin/jobs/{job['id']}/publish")

        first = c.post("/api/jobs/staffaug-7/invite", json=body, headers=KEY).json()
        again = c.post("/api/jobs/staffaug-7/invite", json=body, headers=KEY).json()
        assert first["interview_link"] == again["interview_link"] and again["resumed"] is True
        token = first["interview_link"].rsplit("/", 1)[-1]
        info = c.get(f"/api/interview/{token}").json()
        assert info["candidate_name"] == "Ravi K" and info["details_pending"] is False

        rows = c.get("/api/jobs/staffaug-7/results", headers=KEY).json()
        assert len(rows) == 1 and rows[0]["candidate_email"] == "ravi@x.com"
        assert rows[0]["interview_link"] == first["interview_link"] and rows[0]["overall_score"] is None
        assert c.get("/api/jobs/nope/results", headers=KEY).status_code == 404


def test_open_job_link_is_off_unless_switched_on():
    from app import config
    with TestClient(app) as c:
        token = c.post("/api/jobs", json={**JD, "jd_id": "board-closed-link"}, headers=KEY).json()["interview_link"].rsplit("/", 1)[-1]
        config.OPEN_JOB_LINKS = False
        try:
            assert c.get(f"/api/job/{token}").json()["invite_only"] is True
            r = c.post(f"/api/job/{token}/start", json={"candidate_name": "Walk In", "candidate_email": "walk@in.com"})
            assert r.status_code == 403 and "invitation only" in r.json()["detail"]
        finally:
            config.OPEN_JOB_LINKS = True
