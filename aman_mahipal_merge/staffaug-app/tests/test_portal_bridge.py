"""Debasmita's candidate portal + this app, end to end: register on the portal, apply to a job posted here,
the applicant shows up on the JD (ready for TA and the AI interview), and the portal shows the real status.

Both apps run in-process; the portal's HTTP calls are routed to this app's test client.
"""
import importlib
import io
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
APP_DIR = os.path.dirname(HERE)
PORTAL_DIR = os.path.join(os.path.dirname(APP_DIR), "candidate-portal")
sys.path.insert(0, APP_DIR)

KEY = "portal-test-key"
STAFFAUG = "http://staffaug.test"


from config import Config  # noqa: E402


class TestConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    _tmp = tempfile.mkdtemp()
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(_tmp, "t.db").replace("\\", "/")
    UPLOAD_FOLDER = os.path.join(_tmp, "resumes")
    ADMIN_USERNAME = "admin"
    ADMIN_PASSWORD = "Admin12345"
    PORTAL_API_KEY = KEY
    INTERVIEW_AGENT_URL = ""
    INTERVIEW_MAIL_SERVER = INTERVIEW_MAIL_FROM = ""


def _docx_resume():
    import docx
    d = docx.Document()
    d.add_paragraph("Sam Tester")
    d.add_paragraph("Enterprise sales leader. Skills: Salesforce, Forecasting, Team Leadership")
    buf = io.BytesIO()
    d.save(buf)
    return buf.getvalue()


class _Resp:
    def __init__(self, r):
        self.status_code, self.ok, self._r = r.status_code, 200 <= r.status_code < 300, r

    def json(self):
        return self._r.get_json()


class PortalBridgeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app import create_app
        cls.app = create_app(TestConfig)
        cls.api = cls.app.test_client()
        from app.extensions import db
        from app.models import JobDescription, utcnow
        with cls.app.app_context():
            job = JobDescription(title="Regional Sales Director", description="Lead an enterprise sales team.",
                                 required_skills="Salesforce, Forecasting", location="Toronto",
                                 status="Open", is_public=True, published_at=utcnow())
            hidden = JobDescription(title="Not posted yet", description="x", status="Open", is_public=False)
            db.session.add_all([job, hidden])
            db.session.commit()
            cls.job_id, cls.hidden_id = job.id, hidden.id

        # The portal, on a throwaway database and upload folder.
        tmp = tempfile.mkdtemp(prefix="portal-")
        os.environ.update(SECRET_KEY="portal-test-secret", STAFFAUG_URL=STAFFAUG, PORTAL_API_KEY=KEY)
        sys.path.insert(0, PORTAL_DIR)
        import database
        database.DATABASE_PATH = __import__("pathlib").Path(tmp) / "portal.db"
        spec = importlib.util.spec_from_file_location("portal_app", os.path.join(PORTAL_DIR, "app.py"))
        portal = importlib.util.module_from_spec(spec)
        sys.modules["portal_app"] = portal   # Flask finds the portal's templates from this
        spec.loader.exec_module(portal)
        portal.UPLOAD_DIR = __import__("pathlib").Path(tmp) / "uploads"
        portal.app.config["TESTING"] = True
        cls.portal = portal
        cls.web = portal.app.test_client()

        def route(method, url, headers=None, timeout=None, params=None, data=None, files=None):
            assert url.startswith(STAFFAUG), url
            form = dict(data or {})
            for name, (filename, fh) in (files or {}).items():
                form[name] = (io.BytesIO(fh.read()), filename)
            r = cls.api.open(url[len(STAFFAUG):], method=method, headers=headers, query_string=params,
                             data=form, content_type="multipart/form-data" if method == "POST" else None)
            return _Resp(r)
        cls.patch = mock.patch("staffaug_link.requests.request", side_effect=route)
        cls.patch.start()

    @classmethod
    def tearDownClass(cls):
        cls.patch.stop()
        for k in ("SECRET_KEY", "STAFFAUG_URL", "PORTAL_API_KEY"):
            os.environ.pop(k, None)

    def text(self, r):
        return r.get_data(as_text=True)

    def test_api_needs_the_key(self):
        self.assertEqual(self.api.get("/api/portal/jobs").status_code, 401)
        self.assertEqual(self.api.get("/api/portal/jobs", headers={"X-Portal-Key": "wrong"}).status_code, 401)
        self.app.config["PORTAL_API_KEY"] = ""
        try:
            self.assertEqual(self.api.get("/api/portal/jobs", headers={"X-Portal-Key": ""}).status_code, 404)
        finally:
            self.app.config["PORTAL_API_KEY"] = KEY

    def test_candidate_applies_through_the_portal(self):
        w = self.web
        r = w.post("/register", data={"full_name": "Sam Tester", "email": "sam.portal.test@gmail.com",
                                      "phone": "4165550100", "password": "Passw0rd!", "confirm_password": "Passw0rd!",
                                      "account_type": "External",
                                      "resume": (io.BytesIO(_docx_resume()), "sam.docx")},
                   content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        w.post("/profile", data={"full_name": "Sam Tester", "phone": "4165550100",
                                 "skills": "Salesforce, Forecasting, Coaching", "experience": "9 years"},
               content_type="multipart/form-data")

        # Jobs come from this app: only the publicly posted one.
        page = self.text(w.get("/opportunities"))
        self.assertIn("Regional Sales Director", page)
        self.assertNotIn("Not posted yet", page)
        self.assertIn("Regional Sales Director", self.text(w.get("/matching")))

        # Apply -> a candidate and an "Applied" row on the JD here.
        r = w.post(f"/apply/{self.job_id}", follow_redirects=True)
        self.assertIn("sent to the recruitment team", self.text(r))
        self.assertIn("Received", self.text(r))
        from app.extensions import db
        from app.models import Candidate, MatchResult
        with self.app.app_context():
            cand = Candidate.query.filter_by(email="sam.portal.test@gmail.com").one()
            self.assertEqual(cand.source, "candidate_portal")
            self.assertEqual(cand.total_experience, 9.0)
            self.assertTrue(cand.resume_filename)
            self.assertIn("Salesforce", cand.skills)
            m = MatchResult.query.filter_by(job_id=self.job_id, candidate_id=cand.id).one()
            self.assertEqual(m.stage, "Applied")
            self.assertIsNotNone(m.applied_at)
            self.assertGreater(m.score, 0)
            self.assertIn("Salesforce", m.matched_skills)
            m_id = m.id
        self.assertIn("Application submitted", self.text(w.get("/opportunities")))
        self.assertEqual(w.post(f"/apply/{self.hidden_id}").status_code, 302)   # not posted: refused
        with self.app.app_context():
            self.assertEqual(MatchResult.query.filter_by(job_id=self.hidden_id).count(), 0)

        # TA moves them to Interview -> the portal shows it.
        with self.app.app_context():
            db.session.get(MatchResult, m_id).stage = "Interview"
            db.session.commit()
        self.assertIn("Interview", self.text(w.get("/applications")))

        # Withdraw -> out of the pipeline here, "Withdrawn" there; applying again brings it back.
        r = w.post(f"/applications/{m_id}/withdraw", follow_redirects=True)
        self.assertIn("Withdrawn", self.text(r))
        with self.app.app_context():
            m = db.session.get(MatchResult, m_id)
            self.assertEqual(m.stage, "Rejected")
            self.assertTrue(m.notes.startswith("[Withdrawn by the candidate"))
        w.post(f"/apply/{self.job_id}")
        with self.app.app_context():
            m = db.session.get(MatchResult, m_id)
            self.assertEqual(m.stage, "Applied")
            self.assertFalse((m.notes or "").startswith("[Withdrawn"))

        # Someone else's email can't see or withdraw it.
        r = self.api.post("/api/portal/withdraw", headers={"X-Portal-Key": KEY},
                          data={"email": "other.person@gmail.com", "id": m_id})
        self.assertEqual(r.status_code, 404)

    def test_new_job_shows_on_portal_and_status_email_shows_as_message(self):
        import re
        ta = self.app.test_client()
        ta.post("/login", data={"username": "admin", "password": "Admin12345"})

        # TA adds a job (the "Show to candidates" box is ticked by default) -> on the portal straight away.
        form = {"title": "Cloud Sales Manager", "description": "Sell cloud.", "status": "Open",
                "required_skills": "Salesforce", "employment_type": "Full-time"}
        self.assertIn('name="show_to_candidates" value="1" id="showCand"\n             checked',
                      self.text(ta.get("/jobs/new")))
        ta.post("/jobs/new", data={**form, "show_to_candidates": "1"})
        ta.post("/jobs/new", data={**form, "title": "Kept internal"})   # box unticked: stays off the portal
        w = self.web
        w.post("/register", data={"full_name": "Kim Offer", "email": "kim.portal.test@gmail.com",
                                  "phone": "4165550111", "password": "Passw0rd!", "confirm_password": "Passw0rd!",
                                  "account_type": "External"}, content_type="multipart/form-data")
        page = self.text(w.get("/opportunities"))
        self.assertIn("Cloud Sales Manager", page)
        self.assertNotIn("Kept internal", page)

        from app.models import JobDescription, MatchResult
        with self.app.app_context():
            job_id = JobDescription.query.filter_by(title="Cloud Sales Manager").one().id
        w.post(f"/apply/{job_id}")
        with self.app.app_context():
            m_id = MatchResult.query.filter_by(job_id=job_id).one().id

        # TA makes an offer and sends the status email -> the candidate sees the same email in the portal.
        r = ta.post(f"/jobs/{job_id}/match/{m_id}/quick-action", data={"action": "Offered"})
        draft = re.search(r'name="draft_id" value="([^"]+)"', self.text(r)).group(1)
        with mock.patch("app.routes.jobs.smtp_is_configured", return_value=True), \
                mock.patch("app.routes.jobs.send_candidate_email") as send:
            ta.post(f"/jobs/{job_id}/match/{m_id}/email-preview",
                    data={"draft_id": draft, "subject": "Your offer for Cloud Sales Manager",
                          "body": "Hello Kim,\n\nWe would like to offer you the role."})
        send.assert_called_once()
        page = self.text(w.get("/applications"))
        self.assertIn("Offer", page)
        self.assertIn("Messages from the recruitment team (1)", page)
        self.assertIn("Your offer for Cloud Sales Manager", page)
        self.assertIn("We would like to offer you the role.", page)

    def test_status_emails_use_the_interview_mail_account(self):
        import portal_bridge

        class Fake:
            config = {"MAIL_SERVER": "", "INTERVIEW_MAIL_SERVER": "smtp.example.test", "INTERVIEW_MAIL_PORT": "587",
                      "INTERVIEW_MAIL_USERNAME": "u", "INTERVIEW_MAIL_PASSWORD": "p",
                      "INTERVIEW_MAIL_FROM": "Talent Acquisition <ta@example.test>", "INTERVIEW_MAIL_TLS": ""}
        portal_bridge._share_mail_settings(Fake)
        c = Fake.config
        self.assertEqual((c["MAIL_SERVER"], c["MAIL_PORT"], c["MAIL_DEFAULT_SENDER"], c["MAIL_USE_TLS"]),
                         ("smtp.example.test", 587, "ta@example.test", True))
        Fake.config = {"TESTING": True, "MAIL_SERVER": "", "INTERVIEW_MAIL_SERVER": "smtp.example.test"}
        portal_bridge._share_mail_settings(Fake)   # never in tests
        self.assertEqual(Fake.config["MAIL_SERVER"], "")


if __name__ == "__main__":
    unittest.main()
