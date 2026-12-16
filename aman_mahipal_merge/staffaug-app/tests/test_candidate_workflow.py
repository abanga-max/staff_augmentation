import os
import re
import tempfile
import unittest
from unittest.mock import patch

from config import Config
from app import create_app
from app.extensions import db
from app.models import Candidate, JobDescription, MatchResult, SourceConfig, User
from app.services.candidate_email import send_candidate_email
from app.services.search import run_search
from app.services.sources import REGISTRY


class CandidateWorkflowTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.temp_dir.name, "workflow.db").replace("\\", "/")
        upload_path = os.path.join(self.temp_dir.name, "uploads")
        test_config = type(
            "CandidateWorkflowTestConfig",
            (Config,),
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "workflow-test-secret",
                "SQLALCHEMY_DATABASE_URI": "sqlite:///" + db_path,
                "UPLOAD_FOLDER": upload_path,
                "ADMIN_USERNAME": "admin",
                "ADMIN_PASSWORD": "Admin12345",
                "MIN_MATCH_SCORE": 0,
                "MAIL_SERVER": "smtp.example.test",
                "MAIL_PORT": 587,
                "MAIL_USERNAME": "recruitment@example.test",
                "MAIL_PASSWORD": "test-password",
                "MAIL_DEFAULT_SENDER": "recruitment@example.test",
                "MAIL_USE_TLS": True,
                "MAIL_USE_SSL": False,
            },
        )
        self.app = create_app(test_config)
        self.client = self.app.test_client()
        self.client.post("/login", data={"username": "admin", "password": "Admin12345"})

    def tearDown(self):
        self.client.post("/logout")
        with self.app.app_context():
            db.session.remove()
            db.engine.dispose()
        self.temp_dir.cleanup()

    def _create_match(self, email="candidate@example.com", source="linkedin", external_id="profile-1"):
        with self.app.app_context():
            admin = User.query.filter_by(username="admin").one()
            candidate = Candidate(
                full_name="Taylor Candidate",
                email=email,
                source=source,
                external_id=external_id,
                created_by_id=admin.id,
            )
            job = JobDescription(
                title="Python Engineer",
                description="Build Python services.",
                required_skills="Python",
                status="Open",
                created_by_id=admin.id,
            )
            db.session.add_all([candidate, job])
            db.session.flush()
            match = MatchResult(job_id=job.id, candidate_id=candidate.id, score=75, stage="Identified")
            db.session.add(match)
            db.session.commit()
            return job.id, match.id, candidate.id

    def test_external_search_saves_and_deduplicates_api_candidate(self):
        class FakeSource:
            name = "Test API"

            @staticmethod
            def is_ready(_config):
                return True

            @staticmethod
            def search(_query, _config, _limit):
                return [{
                    "external_id": "test-profile-1",
                    "full_name": "Casey Internal",
                    "email": "casey@cryptoinfoline.com",
                    "current_title": "Python Engineer",
                    "current_company": "Example",
                    "location": "Remote",
                    "total_experience": 5,
                    "skills": "Python",
                }]

        with self.app.app_context():
            admin = User.query.filter_by(username="admin").one()
            job = JobDescription(
                title="Python Engineer",
                description="Build Python services with Python.",
                required_skills="Python",
                status="Open",
                created_by_id=admin.id,
            )
            db.session.add_all([job, SourceConfig(key="test_api", enabled=True)])
            db.session.commit()
            job_id, admin_id = job.id, admin.id

        with self.app.app_context(), patch.dict(REGISTRY, {"test_api": FakeSource()}):
            job = db.session.get(JobDescription, job_id)
            first = run_search(job, ["test_api"], admin_id, include_internal=False)
            second = run_search(job, ["test_api"], admin_id, include_internal=False)
            first_counts = (first.fetched, first.new_candidates)
            second_counts = (second.fetched, second.new_candidates)

        with self.app.app_context():
            candidate = Candidate.query.filter_by(email="casey@cryptoinfoline.com").one()
            # Company email -> internal; the source it was found in is kept.
            self.assertTrue(candidate.is_internal)
            self.assertEqual((candidate.source, candidate.external_id), ("test_api", "test-profile-1"))
            self.assertEqual(Candidate.query.filter_by(email="casey@cryptoinfoline.com").count(), 1)
            self.assertEqual(first_counts, (1, 1))
            self.assertEqual(second_counts, (1, 0))
            self.assertEqual(MatchResult.query.filter_by(candidate_id=candidate.id).count(), 1)

    def test_existing_company_email_candidates_are_reclassified(self):
        from app.services.candidate_classification import reclassify_existing_candidates

        with self.app.app_context():
            candidate = Candidate(
                full_name="Morgan Employee",
                email="morgan@vcloudify.com",
                source="linkedin",
                external_id="legacy-profile",
            )
            db.session.add(candidate)
            db.session.commit()
            candidate_id = candidate.id

            reclassify_existing_candidates()

            candidate = db.session.get(Candidate, candidate_id)
            self.assertTrue(candidate.is_internal)
            self.assertEqual((candidate.source, candidate.external_id), ("linkedin", "legacy-profile"))

    def test_status_action_requires_email_preview_and_commits_on_send(self):
        job_id, match_id, candidate_id = self._create_match()
        preview = self.client.post(
            f"/jobs/{job_id}/match/{match_id}/quick-action",
            data={"action": "Shortlisted"},
        )
        self.assertEqual(preview.status_code, 200)
        self.assertIn(b"Review email", preview.data)
        draft_id = re.search(rb'name="draft_id" value="([^"]+)"', preview.data).group(1).decode()

        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, match_id).stage, "Identified")

        with patch("app.routes.jobs.send_candidate_email") as send_email:
            response = self.client.post(
                f"/jobs/{job_id}/match/{match_id}/email-preview",
                data={"draft_id": draft_id, "subject": "Shortlisted", "body": "We would like to speak with you."},
                follow_redirects=True,
            )

        self.assertIn(b"Email sent to candidate@example.com", response.data)
        send_email.assert_called_once_with(
            "candidate@example.com",
            "Shortlisted",
            "We would like to speak with you.",
        )
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, match_id).stage, "Shortlisted")

    def test_legacy_stage_update_requires_email_preview(self):
        job_id, match_id, _ = self._create_match()
        response = self.client.post(
            f"/jobs/{job_id}/match/{match_id}",
            data={"stage": "Shortlisted"},
        )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Review email", response.data)
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, match_id).stage, "Identified")

    def test_failed_email_does_not_change_match_stage(self):
        job_id, match_id, _ = self._create_match()
        preview = self.client.post(
            f"/jobs/{job_id}/match/{match_id}/quick-action",
            data={"action": "Rejected"},
        )
        draft_id = re.search(rb'name="draft_id" value="([^"]+)"', preview.data).group(1).decode()

        from app.services.candidate_email import EmailDeliveryError

        with patch("app.routes.jobs.send_candidate_email", side_effect=EmailDeliveryError("SMTP unavailable")):
            response = self.client.post(
                f"/jobs/{job_id}/match/{match_id}/email-preview",
                data={"draft_id": draft_id, "subject": "Update", "body": "A message."},
                follow_redirects=True,
            )

        self.assertIn(b"SMTP unavailable", response.data)
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, match_id).stage, "Identified")

    def test_interview_action_creates_link_for_email_preview(self):
        job_id, match_id, _ = self._create_match()
        link = "https://interview.example.test/candidate/one-time"
        with patch("interview_plugin.client.sync", return_value={"id": "staffaug-1"}), \
                patch("interview_plugin.client.invite", return_value={"interview_link": link}):
            preview = self.client.post(
                f"/jobs/{job_id}/match/{match_id}/quick-action",
                data={"action": "interview"},
            )

        self.assertEqual(preview.status_code, 200)
        self.assertIn(link.encode(), preview.data)
        self.assertIn(b"Interview", preview.data)
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, match_id).stage, "Identified")

    def test_smtp_sender_uses_tls_and_delivers_previewed_content(self):
        with self.app.app_context(), patch("app.services.candidate_email.smtplib.SMTP") as smtp_factory:
            smtp = smtp_factory.return_value.__enter__.return_value
            send_candidate_email("candidate@example.com", "Subject", "Approved email body.")

        smtp_factory.assert_called_once_with("smtp.example.test", 587, timeout=20)
        smtp.starttls.assert_called_once()
        smtp.login.assert_called_once_with("recruitment@example.test", "test-password")
        message = smtp.send_message.call_args.args[0]
        self.assertEqual(message["To"], "candidate@example.com")
        self.assertEqual(message["From"], "recruitment@example.test")
        self.assertEqual(message["Subject"], "Subject")
        self.assertEqual(message.get_content().strip(), "Approved email body.")

    def test_unconfigured_smtp_blocks_stage_update(self):
        job_id, match_id, _ = self._create_match()
        self.app.config["MAIL_SERVER"] = ""
        preview = self.client.post(
            f"/jobs/{job_id}/match/{match_id}/quick-action",
            data={"action": "On Hold"},
        )
        self.assertIn(b"SMTP is not configured", preview.data)

        draft_id = re.search(rb'name="draft_id" value="([^"]+)"', preview.data).group(1).decode()
        with patch("app.routes.jobs.send_candidate_email") as send_email:
            response = self.client.post(
                f"/jobs/{job_id}/match/{match_id}/email-preview",
                data={"draft_id": draft_id, "subject": "Update", "body": "A message."},
                follow_redirects=True,
            )

        self.assertIn(b"SMTP is not configured", response.data)
        send_email.assert_not_called()
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, match_id).stage, "Identified")


if __name__ == "__main__":
    unittest.main()
