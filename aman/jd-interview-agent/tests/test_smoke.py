"""Smoke test: create an interview with mock AI, add a question by type, approve it, open the candidate link.

Runs with fake AI output and a temporary data folder, so it needs no API key and never touches real data.
Run from the interview-agent folder:  python -m pytest -q
"""
import os
import sys
import tempfile
from pathlib import Path

os.environ["AI_MOCK"] = "1"
os.environ["ADMIN_TOKEN"] = ""
os.environ["DATA_DIR"] = tempfile.mkdtemp(prefix="interview-agent-test-")
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from fastapi.testclient import TestClient  # noqa: E402

from app.main import app  # noqa: E402

JD = "Workday HCM consultant configuring core HCM, business processes, security and integrations."


def test_full_draft_flow():
    with TestClient(app) as client:
        cfg = client.get("/api/admin/config").json()
        assert cfg["ai_mock"] is True
        assert "principal" in [lvl["key"] for lvl in cfg["seniority_levels"]]

        iv = client.post("/api/admin/interviews", json={
            "candidate_name": "Test Candidate", "role_title": "Workday HCM Consultant",
            "job_description": JD, "num_questions": 2, "seniority": "senior",
        }).json()
        assert iv["status"] == "draft" and iv["seniority"] == "senior"
        assert len(iv["questions"]) == 2

        extra = client.post(f"/api/admin/interviews/{iv['id']}/questions/generate",
                            json={"category": "experience", "existing": [q["text"] for q in iv["questions"]]})
        assert extra.status_code == 200 and extra.json()["category"] == "experience"

        published = client.post(f"/api/admin/interviews/{iv['id']}/publish", json={"expiry_days": 1}).json()
        assert published["status"] == "ready"
        token = published["link"].rsplit("/", 1)[-1]
        info = client.get(f"/api/interview/{token}").json()
        assert info["total_questions"] == 2
        assert "guide" not in str(info)  # scoring guide never reaches the candidate

        # No more AI questions once the link exists.
        late = client.post(f"/api/admin/interviews/{iv['id']}/questions/generate", json={"category": "technical"})
        assert late.status_code == 409

        assert client.delete(f"/api/admin/interviews/{iv['id']}").json() == {"ok": True}
