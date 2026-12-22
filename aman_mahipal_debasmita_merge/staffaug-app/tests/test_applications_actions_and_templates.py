"""Applications lists every pipeline candidate with Quick actions; status emails come from per-stage templates."""
import os
import re
import sys
import tempfile
import unittest
from unittest.mock import patch

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config  # noqa: E402
from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import AppSetting, Candidate, JobDescription, MatchResult, User, utcnow  # noqa: E402
from app.services import email_templates as et  # noqa: E402


class ApplicationsActionsAndTemplatesTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.temp_dir.name, "apps.db").replace("\\", "/")
        self.app = create_app(type("AppsTestConfig", (Config,), {
            "TESTING": True, "WTF_CSRF_ENABLED": False, "SECRET_KEY": "apps-test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///" + db_path,
            "UPLOAD_FOLDER": os.path.join(self.temp_dir.name, "uploads"),
            "ADMIN_USERNAME": "admin", "ADMIN_PASSWORD": "Admin12345", "INTERVIEW_AGENT_URL": "",
            "INTERNAL_EMAIL_DOMAINS": ("cryptoinfoline.com",),
            "MAIL_SERVER": "smtp.example.test", "MAIL_PORT": 587, "MAIL_USERNAME": "ta@example.test",
            "MAIL_PASSWORD": "test-password", "MAIL_DEFAULT_SENDER": "ta@example.test",
            "MAIL_USE_TLS": True, "MAIL_USE_SSL": False, "MAIL_SIGNATURE": "CIFL Hiring Team",
        }))
        self.client = self.app.test_client()
        self.client.post("/login", data={"username": "admin", "password": "Admin12345"})
        with self.app.app_context():
            admin = User.query.filter_by(username="admin").one()
            job = JobDescription(title="Python Engineer", company_name="Acme", location="Pune",
                                 description="Python services.", required_skills="Python", status="Open",
                                 created_by_id=admin.id)
            applicant = Candidate(full_name="Ana Applicant", email="ana@example.com", source="career_site")
            found = Candidate(full_name="Sam Searched", email="sam@example.com", source="linkedin")
            employee = Candidate(full_name="Bina Bench", email="bina@cryptoinfoline.com", is_internal=True,
                                 on_bench=True)
            db.session.add_all([job, applicant, found, employee])
            db.session.flush()
            self.applied = MatchResult(job_id=job.id, candidate_id=applicant.id, score=80, stage="Applied",
                                       applied_at=utcnow())
            self.found = MatchResult(job_id=job.id, candidate_id=found.id, score=60, stage="Identified")
            self.internal = MatchResult(job_id=job.id, candidate_id=employee.id, score=70, stage="Identified")
            db.session.add_all([self.applied, self.found, self.internal])
            db.session.commit()
            self.job_id, self.applied_id, self.found_id = job.id, self.applied.id, self.found.id
            self.internal_id, self.employee_id = self.internal.id, employee.id

    def tearDown(self):
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    # ------------------------------------------------------------------ Applications page
    def test_applications_lists_all_pipeline_candidates_with_quick_actions(self):
        html = self.client.get("/applications/").get_data(as_text=True)
        for name in ("Ana Applicant", "Sam Searched", "Bina Bench"):
            self.assertIn(name, html)
        self.assertLess(html.index("Ana Applicant"), html.index("Sam Searched"))  # applicants first
        self.assertIn(f"/jobs/{self.job_id}/match/{self.found_id}/quick-action", html)
        self.assertIn('name="next" value="/applications/?', html)
        self.assertIn(f"/jobs/{self.job_id}/assign/{self.employee_id}", html)  # internal: assign, not email

        applied = self.client.get("/applications/?view=applied").get_data(as_text=True)
        self.assertIn("Ana Applicant", applied)
        self.assertNotIn("Sam Searched", applied)
        found = self.client.get("/applications/?view=found").get_data(as_text=True)
        self.assertNotIn("Ana Applicant", found)
        self.assertIn("Sam Searched", found)
        shortlisted = self.client.get("/applications/?stage=Shortlisted").get_data(as_text=True)
        self.assertNotIn("Sam Searched", shortlisted)

    def test_quick_action_from_applications_returns_to_applications(self):
        back = "/applications/?view=found&q=sam"
        preview = self.client.post(f"/jobs/{self.job_id}/match/{self.found_id}/quick-action",
                                   data={"action": "Shortlisted", "next": back})
        html = preview.get_data(as_text=True)
        self.assertEqual(preview.status_code, 200)
        self.assertIn("You&#39;ve been shortlisted for Python Engineer", html)  # from shortlisted.txt
        self.assertIn("Hello Sam,", html)
        self.assertIn("CIFL Hiring Team", html)  # MAIL_SIGNATURE
        self.assertIn(f'href="{back.replace("&", "&amp;")}" class="btn btn-outline-secondary">Cancel', html)
        draft_id = re.search(r'name="draft_id" value="([^"]+)"', html).group(1)

        with patch("app.routes.jobs.send_candidate_email") as send:
            done = self.client.post(f"/jobs/{self.job_id}/match/{self.found_id}/email-preview",
                                    data={"draft_id": draft_id, "subject": "Shortlisted", "body": "Hi Sam"})
        send.assert_called_once_with("sam@example.com", "Shortlisted", "Hi Sam")
        self.assertEqual(done.status_code, 302)
        self.assertTrue(done.headers["Location"].endswith(back))
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, self.found_id).stage, "Shortlisted")

    def test_unsafe_return_addresses_fall_back_to_the_job_page(self):
        for bad in ("https://evil.example/x", "//evil.example/x", "/\\evil.example", "javascript:alert(1)"):
            r = self.client.post(f"/jobs/{self.job_id}/match/{self.internal_id}/quick-action",
                                 data={"action": "Shortlisted", "next": bad})
            self.assertEqual(r.status_code, 302, bad)
            self.assertTrue(r.headers["Location"].endswith(f"/jobs/{self.job_id}"), (bad, r.headers["Location"]))

    def test_assign_directly_from_applications_returns_there(self):
        r = self.client.post(f"/jobs/{self.job_id}/assign/{self.employee_id}", data={"next": "/applications/"})
        self.assertTrue(r.headers["Location"].endswith("/applications/"))
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, self.internal_id).stage, "Assigned")

    # ------------------------------------------------------------------ email templates
    def test_every_stage_has_its_own_template(self):
        with self.app.test_request_context(), self.app.app_context():
            job = db.session.get(JobDescription, self.job_id)
            cand = db.session.get(Candidate, self.applied.candidate_id)
            subjects = set()
            for stage in et.STATUS_TEMPLATES:
                subject, body = et.status_email(cand, job, stage, interview_link="https://iv.example/abc")
                subjects.add(subject)
                self.assertIn("Hello Ana,", body)
                self.assertIn("CIFL Hiring Team", body)
                self.assertIn("Python Engineer", subject + body)
            self.assertEqual(len(subjects), len(et.STATUS_TEMPLATES))
            self.assertIn("https://iv.example/abc", et.status_email(cand, job, "Interview", "https://iv.example/abc")[1])
            self.assertIn("at Acme", et.status_email(cand, job, "Rejected")[1])

    def test_admin_edits_template_and_it_is_used(self):
        page = self.client.get("/admin/email-templates?t=rejected")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"Not selected", page.data)
        r = self.client.post("/admin/email-templates/rejected", data={
            "action": "save", "source": "Subject: About {{ job_title }}\n\nDear {{ first_name }}, sorry.\n"})
        self.assertEqual(r.status_code, 302)
        preview = self.client.post(f"/jobs/{self.job_id}/match/{self.found_id}/quick-action",
                                   data={"action": "Rejected"}).get_data(as_text=True)
        self.assertIn('value="About Python Engineer"', preview)
        self.assertIn("Dear Sam, sorry.", preview)
        self.assertIn(b"edited", self.client.get("/admin/email-templates").data)

        self.client.post("/admin/email-templates/rejected", data={"action": "reset"})
        with self.app.app_context():
            self.assertIsNone(AppSetting.get("email_template:rejected"))
        preview = self.client.post(f"/jobs/{self.job_id}/match/{self.found_id}/quick-action",
                                   data={"action": "Rejected"}).get_data(as_text=True)
        self.assertIn('value="Your application for Python Engineer"', preview)

    def test_bad_templates_are_refused(self):
        for source, message in (("Dear {{ first_name }}", b"Subject"),
                                ("Subject: Hi\n\n{% if %}", b"Template error"),
                                ("Subject: {{ ''.__class__.__mro__ }}\n\nx", b"Template error")):
            r = self.client.post("/admin/email-templates/shortlisted", data={"action": "save", "source": source})
            self.assertEqual(r.status_code, 400, source)
            self.assertIn(message, r.data)
        with self.app.app_context():
            self.assertIsNone(AppSetting.get("email_template:shortlisted"))

    def test_broken_stored_template_falls_back_to_default(self):
        with self.app.test_request_context(), self.app.app_context():
            AppSetting.put("email_template:on_hold", "Subject: x\n\n{{ job_title.missing_method() }}")
            db.session.commit()
            job = db.session.get(JobDescription, self.job_id)
            cand = db.session.get(Candidate, self.applied.candidate_id)
            subject, _ = et.status_email(cand, job, "On Hold")
        self.assertEqual(subject, "Update on your application for Python Engineer")

    def test_only_admins_can_edit_templates(self):
        self.client.post("/admin/users/new", data={"username": "ta1", "email": "ta1@x.com", "full_name": "Tara TA",
                                                    "role": "ta", "password": "TaPass123"})
        self.client.post("/logout")
        self.client.post("/login", data={"username": "ta1", "password": "TaPass123"})
        self.assertEqual(self.client.get("/admin/email-templates").status_code, 403)
        self.assertEqual(self.client.post("/admin/email-templates/hired", data={"source": "x"}).status_code, 403)
        self.assertEqual(self.client.get("/applications/").status_code, 200)


if __name__ == "__main__":
    unittest.main()
