import io
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch

from config import Config
from app import create_app
from app.extensions import db
from app.models import Candidate, User


class ResumeConverterTest(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        db_path = os.path.join(self.temp_dir.name, "test.db").replace("\\", "/")
        upload_path = os.path.join(self.temp_dir.name, "resumes")
        test_config = type(
            "ResumeConverterTestConfig",
            (Config,),
            {
                "TESTING": True,
                "WTF_CSRF_ENABLED": False,
                "SECRET_KEY": "test-secret",
                "SQLALCHEMY_DATABASE_URI": "sqlite:///" + db_path,
                "UPLOAD_FOLDER": upload_path,
                "ADMIN_USERNAME": "admin",
                "ADMIN_PASSWORD": "Admin12345",
                "RESUME_CONVERTER_API_KEY": "test-api-key",
                "INTERVIEW_AGENT_URL": "",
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

    @staticmethod
    def _docx_bytes():
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            archive.writestr(
                "word/document.xml",
                "<w:document xmlns:w='http://schemas.openxmlformats.org/wordprocessingml/2006/main'>"
                "<w:body><w:p><w:r><w:t>Jordan Lee, software engineer with extensive Python experience.</w:t>"
                "</w:r></w:p></w:body></w:document>",
            )
        return buffer.getvalue()

    def test_dashboard_links_to_converter_and_conversion_downloads_docx(self):
        dashboard = self.client.get("/")
        self.assertEqual(dashboard.status_code, 200)
        self.assertIn(b"Resume Converter", dashboard.data)

        page = self.client.get("/resume-converter/")
        self.assertEqual(page.status_code, 200)
        self.assertIn(b"sent to OpenAI", page.data)

        parsed_profile = {
            "personal_info": {"full_name": "Jordan Lee"},
            "summary": "Software engineer with extensive Python experience.",
        }
        with patch(
            "app.services.cifl_resume_converter.parse_resume_with_openai",
            return_value=parsed_profile,
        ) as parse_resume:
            response = self.client.post(
                "/resume-converter/",
                data={
                    "confirm_external_processing": "yes",
                    "resume": (io.BytesIO(self._docx_bytes()), "Jordan Lee.docx"),
                },
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Jordan_Lee-CIFL-profile.docx", response.headers["Content-Disposition"])
        self.assertEqual(response.mimetype, "application/vnd.openxmlformats-officedocument.wordprocessingml.document")
        with zipfile.ZipFile(io.BytesIO(response.data)) as archive:
            self.assertIn("word/document.xml", archive.namelist())
        parse_resume.assert_called_once()
        self.assertIn("Jordan Lee", parse_resume.call_args.args[0])

    def test_conversion_requires_external_processing_confirmation(self):
        with patch("app.services.cifl_resume_converter.parse_resume_with_openai") as parse_resume:
            response = self.client.post(
                "/resume-converter/",
                data={"resume": (io.BytesIO(self._docx_bytes()), "resume.docx")},
                content_type="multipart/form-data",
                follow_redirects=True,
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn(b"Confirm that the resume text may be sent to OpenAI", response.data)
        parse_resume.assert_not_called()

    def test_candidate_resume_can_be_sent_to_converter_and_downloaded(self):
        stored_name = "0123456789abcdef0123456789abcdef_Jordan_Lee.docx"
        with self.app.app_context():
            candidate = Candidate(
                full_name="Jordan Lee",
                email="jordan@example.test",
                source="internal",
                resume_filename=stored_name,
            )
            db.session.add(candidate)
            db.session.commit()
            candidate_id = candidate.id
            with open(os.path.join(self.app.config["UPLOAD_FOLDER"], stored_name), "wb") as resume_file:
                resume_file.write(self._docx_bytes())

        page = self.client.get(f"/resume-converter/?candidate_id={candidate_id}")
        self.assertIn(b"Jordan Lee", page.data)
        self.assertIn(b"Saved resume", page.data)

        parsed_profile = {"personal_info": {"full_name": "Jordan Lee"}, "summary": "Software engineer."}
        with patch(
            "app.services.cifl_resume_converter.parse_resume_with_openai",
            return_value=parsed_profile,
        ) as parse_resume:
            response = self.client.post(
                "/resume-converter/",
                data={"candidate_id": str(candidate_id), "confirm_external_processing": "yes"},
                content_type="multipart/form-data",
            )

        self.assertEqual(response.status_code, 200)
        self.assertIn("Jordan_Lee-CIFL-profile.docx", response.headers["Content-Disposition"])
        self.assertIn("Jordan Lee", parse_resume.call_args.args[0])

    def test_managers_cannot_access_converter(self):
        with self.app.app_context():
            manager = User(
                username="manager",
                email="manager@example.test",
                full_name="Morgan Manager",
                role="manager",
            )
            manager.set_password("Manager123")
            db.session.add(manager)
            db.session.commit()

        self.client.post("/logout")
        self.client.post("/login", data={"username": "manager", "password": "Manager123"})
        self.assertEqual(self.client.get("/resume-converter/").status_code, 403)


if __name__ == "__main__":
    unittest.main()
