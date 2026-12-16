"""Internal bench assignment, Applications page, CIFL resumes saved to profiles, internal/external labels."""
import io
import os
import sys
import tempfile
import unittest
import zipfile
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config  # noqa: E402
from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Candidate, JobDescription, MatchResult, User  # noqa: E402


class BenchAndApplicationsTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.temp_dir.name, "bench.db").replace("\\", "/")
        self.app = create_app(type("BenchTestConfig", (Config,), {
            "TESTING": True,
            "WTF_CSRF_ENABLED": False,
            "SECRET_KEY": "bench-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///" + db_path,
            "UPLOAD_FOLDER": os.path.join(self.temp_dir.name, "uploads"),
            "ADMIN_USERNAME": "admin",
            "ADMIN_PASSWORD": "Admin12345",
            "RESUME_CONVERTER_API_KEY": "test-api-key",
            "INTERVIEW_AGENT_URL": "",
            "INTERNAL_EMAIL_DOMAINS": ("cryptoinfoline.com", "vcloudify.com"),
        }))
        self.client = self.app.test_client()
        self.client.post("/login", data={"username": "admin", "password": "Admin12345"})
        with self.app.app_context():
            admin = User.query.filter_by(username="admin").one()
            job = JobDescription(title="Python Engineer", description="Build Python and Django services.",
                                 required_skills="Python, Django", status="Open", is_public=True,
                                 created_by_id=admin.id)
            employee = Candidate(full_name="Bina Bench", email="bina@cryptoinfoline.com", skills="Python, Django",
                                 total_experience=5, is_internal=True, on_bench=True)
            outsider = Candidate(full_name="Ezra External", email="ezra@example.com", skills="Python",
                                 source="linkedin")
            db.session.add_all([job, employee, outsider])
            db.session.commit()
            self.job_id, self.employee_id, self.outsider_id = job.id, employee.id, outsider.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    def _match(self, cand_id, stage="Identified"):
        with self.app.app_context():
            m = MatchResult(job_id=self.job_id, candidate_id=cand_id, score=70, stage=stage)
            db.session.add(m)
            db.session.commit()
            return m.id

    # ------------------------------------------------------------------ internal bench
    def test_bench_employee_is_shown_on_jd_and_assigned_directly(self):
        page = self.client.get(f"/jobs/{self.job_id}")
        self.assertIn(b"Internal bench", page.data)
        self.assertIn(b"Bina Bench", page.data)
        self.assertIn(b"kind-internal", page.data)
        self.assertIn(b"kind-bench", page.data)

        r = self.client.post(f"/jobs/{self.job_id}/assign/{self.employee_id}", follow_redirects=True)
        self.assertIn(b"assigned to Python Engineer", r.data)
        with self.app.app_context():
            m = MatchResult.query.filter_by(job_id=self.job_id, candidate_id=self.employee_id).one()
            cand = db.session.get(Candidate, self.employee_id)
            self.assertEqual((m.stage, cand.on_bench, cand.status), ("Assigned", False, "Assigned"))
            self.assertIsNone(m.ai_evaluated_at)

    def test_external_candidates_cannot_be_assigned_directly(self):
        r = self.client.post(f"/jobs/{self.job_id}/assign/{self.outsider_id}", follow_redirects=True)
        self.assertIn(b"is an external candidate", r.data)
        with self.app.app_context():
            self.assertIsNone(MatchResult.query.filter_by(candidate_id=self.outsider_id).first())

    def test_closed_jd_refuses_assignment(self):
        with self.app.app_context():
            db.session.get(JobDescription, self.job_id).status = "Closed"
            db.session.commit()
        r = self.client.post(f"/jobs/{self.job_id}/assign/{self.employee_id}", follow_redirects=True)
        self.assertIn(b"Reopen it before assigning", r.data)
        with self.app.app_context():
            self.assertTrue(db.session.get(Candidate, self.employee_id).on_bench)

    def test_internal_candidates_skip_email_interview_and_ai_screening(self):
        internal_match = self._match(self.employee_id)
        external_match = self._match(self.outsider_id)
        for action in ("Shortlisted", "interview"):
            r = self.client.post(f"/jobs/{self.job_id}/match/{internal_match}/quick-action",
                                 data={"action": action}, follow_redirects=True)
            self.assertIn(b"internal employee", r.data)
            self.assertNotIn(b"Send email", r.data)

        sent = []

        def fake_rescore(_job, matches, _settings):
            sent.extend(m.id for m in matches)
            return len(matches), {"input": 1, "output": 1}, []

        with patch("app.routes.jobs.ai.get_settings") as settings, \
                patch("app.routes.jobs.ai_rescore", side_effect=fake_rescore):
            settings.return_value.ready, settings.return_value.top_n = True, 10
            self.client.post(f"/jobs/{self.job_id}/ai/evaluate", data={})
            self.client.post(f"/jobs/{self.job_id}/ai/evaluate", data={"match_id": internal_match})
        self.assertEqual(sent, [external_match])

    def test_bench_switch_and_form_flags(self):
        external = self.client.get("/candidates/?kind=external").data
        self.assertIn(f'/candidates/{self.outsider_id}"'.encode(), external)
        self.assertNotIn(f'/candidates/{self.employee_id}"'.encode(), external)
        self.assertIn(f'/candidates/{self.employee_id}"'.encode(), self.client.get("/candidates/?kind=bench").data)

        r = self.client.post(f"/candidates/{self.outsider_id}/bench", data={"on_bench": "1"}, follow_redirects=True)
        self.assertIn(b"Only internal employees", r.data)
        self.client.post(f"/candidates/{self.employee_id}/bench", data={"on_bench": "0"})
        with self.app.app_context():
            self.assertFalse(db.session.get(Candidate, self.employee_id).on_bench)

        # A non-company email can be marked internal by TA; bench needs internal.
        self.client.post(f"/candidates/{self.outsider_id}/edit", data={
            "full_name": "Ezra External", "email": "ezra@example.com", "status": "New", "on_bench": "1"})
        with self.app.app_context():
            c = db.session.get(Candidate, self.outsider_id)
            self.assertEqual((c.is_internal, c.on_bench), (False, False))
        self.client.post(f"/candidates/{self.outsider_id}/edit", data={
            "full_name": "Ezra External", "email": "ezra@example.com", "status": "New",
            "is_internal": "1", "on_bench": "1"})
        with self.app.app_context():
            c = db.session.get(Candidate, self.outsider_id)
            self.assertEqual((c.is_internal, c.on_bench), (True, True))

    # ------------------------------------------------------------------ applications
    def test_careers_application_appears_under_applications(self):
        r = self.client.post(f"/careers/{self.job_id}/apply", data={
            "full_name": "Ana Applicant", "email": "ana@example.com", "phone": "+91 90000 00000", "consent": "on",
            "resume": (io.BytesIO(b"Ana Applicant\nana@example.com\nPython developer, 4 years, Django."),
                       "ana.txt")}, content_type="multipart/form-data")
        self.assertEqual(r.status_code, 302)
        page = self.client.get("/applications/")
        self.assertEqual(page.status_code, 200)
        for text in (b"Ana Applicant", b"Python Engineer", b"ana@example.com", b"kind-external"):
            self.assertIn(text, page.data)
        self.assertNotIn(b"Bina Bench", page.data)  # not an applicant
        self.assertIn(b"Applications", self.client.get("/").data)
        self.assertNotIn(b"Ana Applicant", self.client.get("/applications/?kind=internal").data)

    def test_sidebar_has_one_applications_item_when_interviews_are_on(self):
        self.app.config["INTERVIEW_AGENT_URL"] = "http://agent.test"
        html = self.client.get("/").get_data(as_text=True)
        self.assertEqual(html.count("</i> Applications"), 1)
        self.assertIn('href="/interviews/applications"><i class="bi bi-diagram-3"></i> Interview pipeline', html)

    def test_existing_applied_matches_are_backfilled(self):
        self._match(self.outsider_id, stage="Applied")
        with self.app.app_context():
            from app.services.candidate_classification import reclassify_existing_candidates
            reclassify_existing_candidates()
            self.assertIsNotNone(MatchResult.query.filter_by(candidate_id=self.outsider_id).one().applied_at)

    def test_managers_cannot_open_applications(self):
        self.client.post("/admin/users/new", data={"username": "mgr", "email": "mgr@x.com", "full_name": "Mo Mgr",
                                                    "role": "manager", "password": "Manager123"})
        self.client.post("/logout")
        self.client.post("/login", data={"username": "mgr", "password": "Manager123"})
        self.assertEqual(self.client.get("/applications/").status_code, 403)

    # ------------------------------------------------------------------ CIFL resume on profile
    def _docx(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("[Content_Types].xml", "<Types/>")
            z.writestr("word/document.xml", '<w:document xmlns:w="http://schemas.openxmlformats.org/'
                                            'wordprocessingml/2006/main"><w:body><w:p><w:r><w:t>Ezra External '
                                            'Python developer</w:t></w:r></w:p></w:body></w:document>')
        return buf.getvalue()

    def test_cifl_resume_is_saved_to_profile_and_replaced(self):
        stored = "0123456789abcdef0123456789abcdef_ezra.docx"
        with self.app.app_context():
            db.session.get(Candidate, self.outsider_id).resume_filename = stored
            db.session.commit()
        with open(os.path.join(self.app.config["UPLOAD_FOLDER"], stored), "wb") as f:
            f.write(self._docx())
        detail = self.client.get(f"/candidates/{self.outsider_id}")
        self.assertIn(b"Convert to CIFL resume and save here", detail.data)

        files = []
        for content in (b"first-docx", b"second-docx"):
            with patch("app.routes.resume_converter.convert_resume_bytes", return_value=content):
                r = self.client.post("/resume-converter/", data={
                    "candidate_id": str(self.outsider_id), "confirm_external_processing": "yes",
                    "save_to_profile": "1"})
            self.assertEqual(r.status_code, 302)
            self.assertIn(f"/candidates/{self.outsider_id}", r.headers["Location"])
            with self.app.app_context():
                files.append(db.session.get(Candidate, self.outsider_id).cifl_resume_filename)

        download = self.client.get(f"/candidates/{self.outsider_id}/cifl-resume")
        self.assertEqual(download.data, b"second-docx")
        self.assertIn("Ezra_External-CIFL-profile.docx", download.headers["Content-Disposition"])
        download.close()
        uploads = self.app.config["UPLOAD_FOLDER"]
        self.assertFalse(os.path.exists(os.path.join(uploads, files[0])))  # old one removed
        self.assertTrue(os.path.exists(os.path.join(uploads, files[1])))


if __name__ == "__main__":
    unittest.main()
