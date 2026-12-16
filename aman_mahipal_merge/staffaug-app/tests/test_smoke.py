"""End-to-end smoke test. Run: python -m unittest discover tests  (or pytest)"""
import io
import os
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config  # noqa: E402


class TestConfig(Config):
    TESTING = True
    INTERVIEW_AGENT_URL = ""  # no real interview agent in these tests
    WTF_CSRF_ENABLED = False
    _tmp = tempfile.mkdtemp()
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(_tmp, "test.db").replace("\\", "/")
    UPLOAD_FOLDER = os.path.join(_tmp, "resumes")
    ADMIN_USERNAME = "admin"
    ADMIN_PASSWORD = "Admin12345"


from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Candidate, MatchResult, SourceConfig, User  # noqa: E402


class SmokeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(TestConfig)
        cls.client = cls.app.test_client()

    def login(self, u, p):
        return self.client.post("/login", data={"username": u, "password": p}, follow_redirects=True)

    def logout(self):
        self.client.post("/logout", follow_redirects=True)

    def test_flow(self):
        c = self.client
        # Not logged in -> redirected
        self.assertEqual(c.get("/").status_code, 302)
        self.assertIn(b"Invalid username", self.login("admin", "wrong").data)
        r = self.login("admin", "Admin12345")
        self.assertIn(b"Welcome", r.data)

        # Admin pages render
        for url in ["/admin/users", "/admin/users/new", "/admin/sources", "/admin/audit", "/candidates/",
                    "/candidates/new", "/candidates/bulk", "/jobs/", "/jobs/new", "/account/password",
                    "/candidates/template.csv"]:
            self.assertEqual(c.get(url).status_code, 200, url)

        # Create TA account
        r = c.post("/admin/users/new", data={"username": "ta1", "email": "ta1@x.com", "full_name": "Tara Ali",
                                             "role": "ta", "password": "TaPass123"}, follow_redirects=True)
        self.assertIn(b"account &#39;ta1&#39; created", r.data)
        # Weak password rejected
        r = c.post("/admin/users/new", data={"username": "ta2", "email": "ta2@x.com", "full_name": "T2",
                                             "role": "ta", "password": "short"}, follow_redirects=True)
        self.assertIn(b"at least 8", r.data)

        # Add internal candidate with resume (auto-parse)
        resume = (b"Rahul Verma\nrahul.verma@mail.com | +91 98765 12345\nlinkedin.com/in/rahulv\n"
                  b"Senior Python Developer with 7 years of experience in Django, FastAPI, AWS, Docker, PostgreSQL.")
        r = c.post("/candidates/new", data={"source": "internal", "status": "New", "location": "Bengaluru",
                                            "current_title": "Senior Python Developer",
                                            "resume": (io.BytesIO(resume), "rahul.txt")},
                   content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"Rahul Verma", r.data)
        with self.app.app_context():
            cand = Candidate.query.filter_by(email="rahul.verma@mail.com").one()
            self.assertEqual(cand.total_experience, 7)
            self.assertIn("Django", cand.skill_list)
            self.assertIn("linkedin.com/in/rahulv", cand.linkedin_url)

        # Bulk CSV import
        csv_data = ("full_name,email,location,current_title,total_experience,skills\n"
                    "Anita Rao,anita@x.com,Pune,Java Developer,5,Java; Spring Boot; MySQL\n"
                    "Vikram S,vikram@x.com,Bengaluru,Backend Engineer,4,Python; Flask; AWS\n"
                    ",nobody@x.com,,,,\n")
        r = c.post("/candidates/bulk", data={"source": "naukri", "csv_file": (io.BytesIO(csv_data.encode()), "c.csv")},
                   content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"2 added", r.data)

        # Create JD (skills auto-extracted) and run internal-only search
        jd = ("We need a Python Developer in Bengaluru with Django, AWS and PostgreSQL experience. "
              "Docker is a plus. 4-8 years.")
        r = c.post("/jobs/new", data={"title": "Python Developer", "location": "Bengaluru", "min_experience": "4",
                                      "max_experience": "8", "description": jd, "status": "Open",
                                      "employment_type": "Full-time"}, follow_redirects=True)
        self.assertIn(b"Run search", r.data)
        with self.app.app_context():
            from app.models import JobDescription
            job = JobDescription.query.one()
            self.assertIn("Django", job.required_skill_list)
            job_id = job.id
        r = c.post(f"/jobs/{job_id}/search", data={"internal": "on"}, follow_redirects=True)
        self.assertIn(b"Search complete", r.data)
        with self.app.app_context():
            ms = MatchResult.query.filter_by(job_id=job_id).order_by(MatchResult.score.desc()).all()
            self.assertTrue(ms)
            self.assertEqual(ms[0].candidate.full_name, "Rahul Verma")
            names = [m.candidate.full_name for m in ms]
            self.assertNotIn("Anita Rao", names[:1])
            match_id = ms[0].id
        r = c.post(f"/jobs/{job_id}/match/{match_id}", data={"stage": "Shortlisted"}, follow_redirects=True)
        self.assertEqual(r.status_code, 200)
        self.assertEqual(c.get(f"/jobs/{job_id}/export.csv").status_code, 200)

        # Enabled-but-unkeyed source reports a friendly error rather than crashing
        with self.app.app_context():
            cfg = SourceConfig.query.filter_by(key="pdl").one()
            cfg.enabled = True
            db.session.commit()
        r = c.post(f"/jobs/{job_id}/search", data={"internal": "on", "sources": ["pdl"]}, follow_redirects=True)
        self.assertIn(b"Not configured", r.data)

        # TA permissions
        self.logout()
        self.assertIn(b"Welcome", self.login("ta1", "TaPass123").data)
        self.assertEqual(c.get("/admin/users").status_code, 403)
        self.assertEqual(c.get("/admin/sources").status_code, 403)
        self.assertEqual(c.get(f"/jobs/{job_id}").status_code, 200)
        self.assertEqual(c.post(f"/jobs/{job_id}/delete").status_code, 403)
        self.logout()

        # Deactivated user cannot log in
        self.login("admin", "Admin12345")
        with self.app.app_context():
            ta_id = User.query.filter_by(username="ta1").one().id
        c.post(f"/admin/users/{ta_id}/toggle")
        self.logout()
        self.assertIn(b"deactivated", self.login("ta1", "TaPass123").data)
        self.logout()

        # Managers can see candidate status and feedback, but no other application area.
        self.login("admin", "Admin12345")
        with self.app.app_context():
            candidate = Candidate.query.filter_by(email="rahul.verma@mail.com").one()
            candidate.status = "On Hold"
            match = MatchResult.query.filter_by(candidate_id=candidate.id).first()
            match.ai_verdict = "Strong fit"
            match.ai_summary = "Strong relevant backend experience."
            match.ai_strengths = '["Python", "Django"]'
            manager_job_id = match.job_id
            manager_candidate_email = candidate.email
            db.session.commit()
        r = c.post("/admin/users/new", data={"username": "manager1", "email": "manager1@x.com",
                                              "full_name": "Morgan Manager", "role": "manager",
                                              "password": "Manager123"}, follow_redirects=True)
        self.assertIn(b"Manager account", r.data)
        self.logout()
        self.assertIn(b"Candidate feedback", self.login("manager1", "Manager123").data)
        feedback = c.get("/manager/feedback")
        self.assertEqual(feedback.status_code, 200)
        self.assertIn(b"Rahul Verma", feedback.data)
        self.assertIn(b"On Hold", feedback.data)
        self.assertIn(b"Strong relevant backend experience.", feedback.data)
        self.assertNotIn(b"rahul.verma@mail.com", feedback.data)
        for url in ("/", "/admin/users", "/candidates/", "/candidates/new", "/jobs/", "/interviews/"):
            self.assertEqual(c.get(url).status_code, 403, url)
        self.assertEqual(c.post("/manager/feedback").status_code, 403)
        self.assertEqual(c.get("/account/password").status_code, 200)

        old_agent_url = self.app.config["INTERVIEW_AGENT_URL"]
        self.app.config["INTERVIEW_AGENT_URL"] = "http://agent.test"
        attempt = {"interview_id": 55, "candidate_email": manager_candidate_email,
                   "overall_score": 8.0, "recommendation": "proceed"}
        report = {"candidate_name": "Rahul Verma", "candidate_email": manager_candidate_email,
                  "role_title": "Python Developer", "seniority": "senior",
                  "stage_label": "AI screening - recommended",
                  "report": {"overall_score": 8.0, "recommendation_label": "Recommended",
                             "summary": "Good feedback.", "strengths": ["Python"], "concerns": [],
                             "follow_up_questions": [], "questions": []}}
        try:
            with patch("interview_plugin.views.client.results", return_value=[attempt]), \
                    patch("interview_plugin.views.client.interview", return_value=report):
                r = c.get(f"/interviews/report/55?job={manager_job_id}")
                self.assertEqual(r.status_code, 200)
                self.assertIn(b"Rahul Verma", r.data)
                self.assertNotIn(manager_candidate_email.encode(), r.data)
                self.assertNotIn(b"Recordings", r.data)

            with patch("interview_plugin.views.client.results",
                       return_value=[{**attempt, "candidate_email": "unmatched@example.com"}]), \
                    patch("interview_plugin.views.client.interview") as get_interview:
                self.assertEqual(c.get(f"/interviews/report/55?job={manager_job_id}").status_code, 404)
                get_interview.assert_not_called()
        finally:
            self.app.config["INTERVIEW_AGENT_URL"] = old_agent_url


if __name__ == "__main__":
    unittest.main()
