"""Resume upload tests: every format, review-before-save, duplicates, ZIP bulk import, AI merge, scanned, careers."""
import io
import os
import re
import sys
import tempfile
import unittest
import zipfile
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from config import Config  # noqa: E402
from resume_samples import build_all  # noqa: E402


class ResumeConfig(Config):
    TESTING = True
    INTERVIEW_AGENT_URL = ""  # no real interview agent in these tests
    WTF_CSRF_ENABLED = False
    _tmp = tempfile.mkdtemp()
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(_tmp, "resumes.db").replace("\\", "/")
    UPLOAD_FOLDER = os.path.join(_tmp, "uploads")
    ADMIN_USERNAME = "admin"
    ADMIN_PASSWORD = "Admin12345"


from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import AppSetting, Candidate, JobDescription, MatchResult  # noqa: E402
from app.services import ai, resume_intake  # noqa: E402
from app.services.resume_parser import experience_from_dates, extract_text, parse_resume  # noqa: E402

SAMPLES = build_all(os.path.join(ResumeConfig._tmp, "samples"))


def sample(name):
    with open(os.path.join(SAMPLES, name), "rb") as f:
        return f.read()


class ResumeTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(ResumeConfig)
        cls.c = cls.app.test_client()
        cls.c.post("/login", data={"username": "admin", "password": "Admin12345"})

    def setUp(self):
        with self.app.app_context():
            for m in MatchResult.query.all():
                db.session.delete(m)
            for c in Candidate.query.all():
                db.session.delete(c)
            AppSetting.put("ai_parse_resumes", "0")
            AppSetting.put("ai_parse_scanned", "0")
            AppSetting.put("ai_enabled", "0")
            db.session.commit()

    # ---------------------------------------------------------------- parser
    def test_parser_all_formats(self):
        for name in ("priya_sharma.pdf", "priya_sharma.rtf"):
            d = parse_resume(extract_text(os.path.join(SAMPLES, name)))
            self.assertEqual(d["full_name"], "Priya Sharma", name)
            self.assertEqual(d["email"], "priya.sharma.dev@example.com")
            self.assertEqual(d["current_title"], "Senior Software Engineer")
            self.assertEqual(d["current_company"], "Fintrix Technologies Pvt Ltd")
            self.assertEqual(d["location"], "Bengaluru")
            self.assertEqual(d["total_experience"], 6.0)
            self.assertIn("B.Tech", d["education"])
            self.assertEqual((d["notice_period"], d["current_ctc"], d["expected_ctc"]), ("30 days", "24 LPA", "32 LPA"))
            self.assertTrue(d["linkedin_url"].endswith("linkedin.com/in/priya-sharma-demo"))
            self.assertTrue(d["profile_url"].endswith("github.com/priyademo"))
            self.assertIn("Django", d["skills"])
            self.assertIn("payment platforms", d["summary"])
        # DOCX with the name only in the page header, and labelled TXT
        for name in ("rahul_menon.docx", "rahul_menon.txt"):
            d = parse_resume(extract_text(os.path.join(SAMPLES, name)))
            self.assertEqual(d["full_name"], "Rahul Menon", name)
            self.assertEqual(d["current_title"], "Workday Consultant")
            self.assertEqual(d["current_company"], "Infosys Limited")
            self.assertEqual(d["location"], "Pune")
            self.assertIn("MBA", d["education"])
            self.assertIn("Workday HCM", d["skills"])
            self.assertIn("Immediate", d["notice_period"])
            self.assertGreater(d["total_experience"], 4)  # computed from Jun 2020 - Till Date

    def test_labelled_lines_after_skills_are_not_skills(self):
        d = parse_resume("Asha Rao\nKey Skills\nPython, SQL\nNotice Period: 60 days\nCurrent CTC: 14 LPA\n")
        self.assertEqual(d["skills"], ["Python", "SQL"])
        self.assertEqual((d["notice_period"], d["current_ctc"]), ("60 days", "14 LPA"))

    def test_experience_from_dates_counts_overlap_once(self):
        lines = ["Engineer, A Corp, Jan 2018 - Dec 2019", "Consultant, B Ltd, Jun 2019 - Dec 2020"]
        self.assertEqual(experience_from_dates(lines), 3.0)

    # ---------------------------------------------------------------- review-before-save flow
    def test_create_from_resume_flow_and_duplicate(self):
        c = self.c
        r = c.post("/candidates/from-resume", data={"source": "referral",
                                                    "resume": (io.BytesIO(sample("priya_sharma.pdf")), "Priya CV.pdf")},
                   content_type="multipart/form-data")
        html = r.data.decode()
        self.assertEqual(r.status_code, 200)
        self.assertIn("fields filled in", html)
        for v in ('value="Priya Sharma"', 'value="Fintrix Technologies Pvt Ltd"', 'value="24 LPA"', 'value="6"'):
            self.assertIn(v, html)
        token = re.search(r'name="resume_token" value="([^"]+)"', html).group(1)
        with self.app.app_context():
            self.assertEqual(Candidate.query.count(), 0)  # nothing saved until the recruiter confirms

        # Recruiter corrects the title and saves
        form = {k: v for k, v in re.findall(r'<input name="(\w+)"[^>]*value="([^"]*)"', html)}
        form.update(resume_token=token, current_title="Staff Engineer", source="referral", status="New",
                    summary="Backend engineer")
        r = c.post("/candidates/new", data=form, follow_redirects=True)
        self.assertIn(b"The resume is attached", r.data)
        with self.app.app_context():
            cand = Candidate.query.one()
            self.assertEqual((cand.current_title, cand.source, cand.current_company),
                             ("Staff Engineer", "referral", "Fintrix Technologies Pvt Ltd"))
            self.assertEqual(cand.resume_filename, token)
            self.assertIn("Fintrix", cand.resume_text)

        # Same person again -> duplicate warning on the review screen
        r = c.post("/candidates/from-resume", data={"resume": (io.BytesIO(sample("priya_sharma.rtf")), "p.rtf")},
                   content_type="multipart/form-data")
        self.assertIn(b"looks like an existing candidate", r.data)

        # Bad tokens are refused
        r = c.post("/candidates/new", data={"full_name": "X", "resume_token": "../../config.py", "status": "New"},
                   follow_redirects=True)
        self.assertIn(b"couldn&#39;t be found", r.data)

        # Unsupported type
        r = c.post("/candidates/from-resume", data={"resume": (io.BytesIO(b"x"), "virus.exe")},
                   content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"supported resume type", r.data)

    # ---------------------------------------------------------------- bulk + ZIP
    def test_bulk_zip_import(self):
        buf = io.BytesIO()
        with zipfile.ZipFile(buf, "w") as z:
            z.writestr("folder/rahul_menon.docx", sample("rahul_menon.docx"))
            z.writestr("priya.pdf", sample("priya_sharma.pdf"))
            z.writestr("notes.exe", b"nope")
            z.writestr("__MACOSX/._priya.pdf", b"junk")
        buf.seek(0)
        r = self.c.post("/candidates/bulk", data={"source": "naukri", "resumes": [(buf, "batch.zip")]},
                        content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"2 added", r.data)
        self.assertIn(b"not a supported resume type", r.data)
        with self.app.app_context():
            rahul = Candidate.query.filter_by(email="rahul.menon.demo@example.com").one()
            self.assertEqual((rahul.source, rahul.current_company, rahul.location), ("naukri", "Infosys Limited", "Pune"))
            self.assertTrue(rahul.resume_filename.endswith("rahul_menon.docx"))
            priya = Candidate.query.filter_by(email="priya.sharma.dev@example.com").one()
            self.assertEqual((priya.notice_period, priya.expected_ctc), ("30 days", "32 LPA"))

    def test_bulk_resume_import_uses_ai_fields_when_enabled(self):
        self._enable_ai()
        answer = {"full_name": "", "email": "", "phone": "", "linkedin_url": "", "current_title": "Lead Workday Consultant",
                  "current_company": "Infosys", "location": "Pune", "total_experience": 4.1,
                  "skills": ["Workday Integrations"], "education": "MBA (HR), Symbiosis, 2020",
                  "summary": "Workday consultant with HCM focus.", "notice_period": "", "current_ctc": "",
                  "expected_ctc": ""}
        with mock.patch.object(ai, "_call", return_value=(answer, {"input": 1, "output": 1})) as call:
            response = self.c.post(
                "/candidates/bulk",
                data={"source": "naukri", "resumes": [(io.BytesIO(sample("rahul_menon.txt")), "rahul.txt")]},
                content_type="multipart/form-data",
                follow_redirects=True,
            )

        self.assertIn(b"1 added", response.data)
        call.assert_called_once()
        with self.app.app_context():
            candidate = Candidate.query.filter_by(email="rahul.menon.demo@example.com").one()
            self.assertEqual(candidate.source, "naukri")
            self.assertEqual(candidate.current_title, "Lead Workday Consultant")
            self.assertEqual(candidate.current_company, "Infosys")
            self.assertIn("Workday Integrations", candidate.skill_list)

    # ---------------------------------------------------------------- AI reading
    def _enable_ai(self, scanned=False):
        with self.app.app_context():
            for k, v in {"ai_enabled": "1", "ai_provider": "gemini", "ai_key_gemini": "test-key",
                         "ai_model_gemini": "gemini-flash-lite-latest", "ai_parse_resumes": "1",
                         "ai_parse_scanned": "1" if scanned else "0"}.items():
                AppSetting.put(k, v)
            db.session.commit()

    def test_ai_reading_merge_and_privacy(self):
        self._enable_ai()
        ai_answer = {"full_name": "", "email": "", "phone": "", "linkedin_url": "", "current_title": "Lead Workday Consultant",
                     "current_company": "Infosys", "location": "Pune, Maharashtra", "total_experience": 4.1,
                     "skills": ["Workday Integrations"], "education": "MBA (HR), Symbiosis, 2020",
                     "summary": "Workday consultant with HCM focus.", "notice_period": "", "current_ctc": "",
                     "expected_ctc": ""}
        with mock.patch.object(ai, "_call", return_value=(ai_answer, {"input": 1, "output": 1})) as call:
            with self.app.app_context():
                text, fields, notes = resume_intake.read_resume(os.path.join(SAMPLES, "rahul_menon.txt"))
            sent = call.call_args.args[2]
            for pii in ("rahul.menon.demo@example.com", "9876543210", "Rahul", "Menon"):
                self.assertNotIn(pii, sent)
            self.assertIn("Today's date is", call.call_args.args[1])
        self.assertEqual(fields["current_title"], "Lead Workday Consultant")  # AI preferred
        self.assertEqual(fields["email"], "rahul.menon.demo@example.com")  # contacts from local parser
        self.assertEqual(fields["full_name"], "Rahul Menon")
        self.assertGreater(fields["total_experience"], 6)  # rules' date maths kept over the AI's 4.1
        self.assertIn("Workday Integrations", fields["skills"])
        self.assertIn("Workday HCM", fields["skills"])
        self.assertTrue(any("Read with AI" in n for n in notes))

        # AI failure falls back to the built-in parser with a note
        with mock.patch.object(ai, "_call", side_effect=ai.AIError("quota reached")):
            with self.app.app_context():
                _, fields, notes = resume_intake.read_resume(os.path.join(SAMPLES, "rahul_menon.txt"))
        self.assertEqual(fields["current_title"], "Workday Consultant")
        self.assertTrue(any("quota reached" in n for n in notes))

    def test_scanned_resume_with_ai_vision(self):
        from PIL import Image
        img = io.BytesIO()
        Image.new("RGB", (60, 80), "white").save(img, format="PNG")
        img_path = os.path.join(SAMPLES, "scan.png")
        with open(img_path, "wb") as f:
            f.write(img.getvalue())
        # Without the scanned setting: helpful note, no AI call
        with self.app.app_context():
            _, fields, notes = resume_intake.read_resume(img_path)
        self.assertTrue(any("image" in n for n in notes))
        self.assertFalse(fields.get("full_name"))
        # With it: page images are sent and contacts are taken from the AI
        self._enable_ai(scanned=True)
        answer = {k: "" for k in ai.RESUME_SCHEMA["properties"]}
        answer.update(full_name="ANITA DESAI", email="anita.demo@example.com", phone="+91 90000 22222",
                      current_title="HR Executive", total_experience=3, skills=["Recruitment"])
        with mock.patch.object(ai, "_call", return_value=(answer, {"input": 1, "output": 1})) as call:
            with self.app.app_context():
                _, fields, notes = resume_intake.read_resume(img_path)
            parts = call.call_args.args[2]
            self.assertEqual(parts[0]["type"], "image_url")
            self.assertTrue(parts[0]["image_url"]["url"].startswith("data:image/jpeg;base64,"))
        self.assertEqual((fields["full_name"], fields["email"], fields["current_title"]),
                         ("Anita Desai", "anita.demo@example.com", "HR Executive"))

    # ---------------------------------------------------------------- careers apply
    def test_careers_apply_uses_full_reader(self):
        with self.app.app_context():
            job = JobDescription(title="Workday Consultant", description="Workday HCM consultant", status="Open",
                                 is_public=True, required_skills="Workday HCM")
            db.session.add(job)
            db.session.commit()
            job_id = job.id
        c = self.app.test_client()
        r = c.post(f"/careers/{job_id}/apply", data={"full_name": "Rahul Menon", "email": "rahul.menon.demo@example.com",
                                                    "consent": "on", "location": "Mumbai",
                                                    "resume": (io.BytesIO(sample("rahul_menon.docx")), "cv.docx")},
                   content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"Thank you for applying", r.data)
        with self.app.app_context():
            cand = Candidate.query.filter_by(email="rahul.menon.demo@example.com").one()
            self.assertEqual(cand.location, "Mumbai")  # applicant's own answer wins
            self.assertEqual((cand.current_company, cand.notice_period), ("Infosys Limited", "Immediate joiner"))
            self.assertIn("MBA", cand.education)


if __name__ == "__main__":
    unittest.main()
