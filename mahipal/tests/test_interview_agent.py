"""Connection to the AI Interview Agent (aman/jd-interview-agent), with the agent faked in memory.

Run: python -m unittest tests.test_interview_agent -v
"""
import os
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config  # noqa: E402


class TestConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    _tmp = tempfile.mkdtemp()
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(_tmp, "test.db").replace("\\", "/")
    UPLOAD_FOLDER = os.path.join(_tmp, "resumes")
    ADMIN_USERNAME = "admin"
    ADMIN_PASSWORD = "Admin12345"
    INTERVIEW_AGENT_URL = "http://agent.test"
    INTERVIEW_AGENT_KEY = "k"


from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Candidate, JobDescription, MatchResult  # noqa: E402


class FakeAgent:
    """Just enough of the agent's /api/jobs API (see aman/docs/interfaces.md)."""

    def __init__(self):
        self.jobs, self.attempts, self.calls = {}, {}, []

    def __call__(self, method, url, headers=None, json=None, timeout=None):
        assert headers == {"X-Api-Key": "k"} and timeout
        path = url.replace("http://agent.test", "")
        self.calls.append((method, path, json))
        parts = path.strip("/").split("/")  # api, jobs, [jd_id], [action]
        if method == "POST" and path == "/api/jobs":
            job = self.jobs.setdefault(json["jd_id"], {"interview_status": "needs_questions"})
            job["payload"] = json
            return self._resp(200, self._status(json["jd_id"]))
        jd = parts[2]
        if jd not in self.jobs:
            return self._resp(404, {"detail": "Job not found"})
        if method == "GET" and len(parts) == 3:
            return self._resp(200, self._status(jd))
        if method == "POST" and parts[3] == "invite":
            if self.jobs[jd]["interview_status"] != "live":
                return self._resp(409, {"detail": "This interview isn't open right now."})
            link = f"http://agent.test/i/tok-{json['candidate_email']}"
            self.attempts.setdefault(jd, {})[json["candidate_email"]] = link
            return self._resp(200, {"interview_id": 1, "candidate_email": json["candidate_email"],
                                    "interview_link": link, "resumed": False, "expires_at": None})
        if method == "GET" and parts[3] == "results":
            return self._resp(200, [{"interview_id": i, "candidate_name": "x", "candidate_email": e,
                                     "status": "evaluated", "stage": "recommended", "stage_label": "Recommended",
                                     "overall_score": 7.5, "recommendation": "strong_fit", "submitted_at": None,
                                     "interview_link": link, "report_url": f"http://agent.test/admin/report/{i}"}
                                    for i, (e, link) in enumerate(self.attempts.get(jd, {}).items(), 1)])
        return self._resp(404, {"detail": "Not Found"})

    def _status(self, jd):
        st = self.jobs[jd]["interview_status"]
        return {"jd_id": jd, "role_title": self.jobs[jd]["payload"]["role_title"], "interview_status": st,
                "interview_ready": st == "live", "interview_link": "http://agent.test/j/x",
                "candidates_started": len(self.attempts.get(jd, {})), "candidates_completed": 0}

    @staticmethod
    def _resp(code, body):
        r = mock.Mock(status_code=code, ok=code < 400)
        r.json.return_value = body
        return r


class InterviewAgentTest(unittest.TestCase):
    def setUp(self):
        self.app = create_app(TestConfig)
        self.client = self.app.test_client()
        self.agent = FakeAgent()
        patcher = mock.patch("app.services.interview_agent.requests.request", self.agent)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.client.post("/login", data={"username": "admin", "password": "Admin12345"})

    def test_jd_to_interview_to_result(self):
        c = self.client
        # Saving a JD sends it to the agent, with seniority worked out from experience.
        c.post("/jobs/new", data={"title": "Senior Workday Consultant", "employment_type": "Full-time",
                                  "min_experience": "6", "description": "Lead Workday HCM implementations " * 3})
        with self.app.app_context():
            job = JobDescription.query.filter_by(title="Senior Workday Consultant").one()
            cand = Candidate(full_name="Ravi K", email="ravi@x.com")
            db.session.add(cand)
            db.session.flush()
            match = MatchResult(job_id=job.id, candidate_id=cand.id, score=80, stage="Shortlisted")
            db.session.add(match)
            db.session.commit()
            job_id, match_id = job.id, match.id
        payload = self.agent.jobs[f"staffaug-{job_id}"]["payload"]
        self.assertEqual(payload["seniority"], "senior")
        self.assertEqual(payload["employment_type"], "full_time")

        # Not live yet: page says so, no invite button.
        page = c.get(f"/jobs/{job_id}").get_data(as_text=True)
        self.assertIn("Questions", page.replace("Needs questions", "Questions"))
        self.assertNotIn(f"/match/{match_id}/interview", page)

        # TA approves in the agent -> live -> invite uses the candidate's own name and email.
        self.agent.jobs[f"staffaug-{job_id}"]["interview_status"] = "live"
        self.assertIn(f"/match/{match_id}/interview", c.get(f"/jobs/{job_id}").get_data(as_text=True))
        r = c.post(f"/jobs/{job_id}/match/{match_id}/interview", follow_redirects=True)
        self.assertIn("http://agent.test/i/tok-ravi@x.com", r.get_data(as_text=True))
        invite = next(j for m, p, j in self.agent.calls if p.endswith("/invite"))
        self.assertEqual(invite, {"candidate_name": "Ravi K", "candidate_email": "ravi@x.com"})
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, match_id).stage, "Interview")

        # Result shows on the candidate's row.
        self.assertIn("Interview 7.5/10", c.get(f"/jobs/{job_id}").get_data(as_text=True))

    def test_agent_down_shows_message(self):
        with mock.patch("app.services.interview_agent.requests.request",
                        side_effect=__import__("requests").ConnectionError):
            r = self.client.post("/jobs/new", follow_redirects=True,
                                 data={"title": "Data Analyst", "description": "Analyse data with SQL and Power BI daily."})
        self.assertIn("Can&#39;t reach the interview agent", r.get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
