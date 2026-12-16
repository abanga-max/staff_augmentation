"""Company name, job posting, careers page and multi-provider AI tests (no network)."""
import io
import json
import os
import re
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config  # noqa: E402


class FeatConfig(Config):
    TESTING = True
    INTERVIEW_AGENT_URL = ""  # no real interview agent in these tests
    WTF_CSRF_ENABLED = False
    _tmp = tempfile.mkdtemp()
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(_tmp, "feat.db").replace("\\", "/")
    UPLOAD_FOLDER = os.path.join(_tmp, "resumes")
    ADMIN_USERNAME = "admin"
    ADMIN_PASSWORD = "Admin12345"
    PUBLIC_BASE_URL = "https://jobs.example.com"


from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Candidate, JobDescription, JobPosting, MatchResult  # noqa: E402
from app.services import ai, ai_providers  # noqa: E402


def fake_response(status, payload):
    return SimpleNamespace(status_code=status, json=lambda: payload, text=json.dumps(payload), headers={})


class FeatureTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(FeatConfig)
        cls.c = cls.app.test_client()

    def login(self):
        self.c.post("/login", data={"username": "admin", "password": "Admin12345"})

    def test_1_jobs_posting_and_careers(self):
        c = self.c
        self.login()
        # Company name saved and remembered for the next JD
        c.post("/jobs/new", data={"title": "Python Developer", "company_name": "Acme Tech", "location": "Bengaluru",
                                  "status": "Open", "employment_type": "Full-time", "min_experience": "3",
                                  "description": "Build APIs with Python and Django on AWS. </script><b>x</b>"})
        with self.app.app_context():
            job = JobDescription.query.one()
            self.assertEqual(job.company_name, "Acme Tech")
            job_id = job.id
        self.assertIn(b'value="Acme Tech"', c.get("/jobs/new").data)
        self.assertIn(b"Acme Tech", c.get("/jobs/").data)

        # Post page: job text, portals
        r = c.get(f"/jobs/{job_id}/post")
        self.assertEqual(r.status_code, 200)
        for b in (b"Naukri.com", b"LinkedIn Jobs", b"Indeed", b"Company: Acme Tech", b"recruit.naukri.com"):
            self.assertIn(b, r.data)

        # Track a portal posting
        c.post(f"/jobs/{job_id}/post/portal", data={"portal": "naukri", "status": "Posted",
                                                    "listing_url": "https://www.naukri.com/job-listings-123"})
        with self.app.app_context():
            p = JobPosting.query.one()
            self.assertEqual((p.portal, p.status), ("naukri", "Posted"))
            self.assertIsNotNone(p.posted_at)

        # Careers page hidden until published
        c.post("/logout")
        self.assertEqual(c.get(f"/careers/{job_id}").status_code, 404)
        self.login()
        c.post(f"/jobs/{job_id}/publish", data={"public": "1"})
        r = c.get(f"/jobs/{job_id}/post")
        self.assertIn(b"Apply here: https://jobs.example.com/careers/", r.data)
        self.assertIn(b"linkedin.com/sharing/share-offsite", r.data)
        c.post("/logout")

        # Public pages, no login
        self.assertIn(b"Python Developer", c.get("/careers/").data)
        r = c.get(f"/careers/{job_id}")
        self.assertEqual(r.status_code, 200)
        html = r.data.decode()
        ld = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S).group(1)
        data = json.loads(ld)  # valid JSON, and the JD's "</script>" didn't break out of the tag
        self.assertEqual(data["@type"], "JobPosting")
        self.assertEqual(data["hiringOrganization"]["name"], "Acme Tech")
        self.assertEqual(data["employmentType"], "FULL_TIME")

        # Apply
        resume = b"Priya Nair\npriya@mail.com\nPython developer with 5 years of experience in Django and AWS."
        r = c.post(f"/careers/{job_id}/apply", data={"full_name": "Priya Nair", "email": "Priya@Mail.com",
                                                     "phone": "+91 90000 11111", "consent": "on",
                                                     "resume": (io.BytesIO(resume), "priya.txt")},
                   content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"Thank you for applying", r.data)
        with self.app.app_context():
            cand = Candidate.query.filter_by(email="priya@mail.com").one()
            self.assertEqual(cand.source, "career_site")
            self.assertEqual(cand.total_experience, 5)
            m = MatchResult.query.filter_by(candidate_id=cand.id, job_id=job_id).one()
            self.assertEqual(m.stage, "Applied")
            self.assertGreater(m.score, 0)
        # Missing consent rejected; honeypot silently ignored
        r = c.post(f"/careers/{job_id}/apply", data={"full_name": "X", "email": "x@x.com",
                                                     "resume": (io.BytesIO(b"cv"), "x.txt")},
                   content_type="multipart/form-data", follow_redirects=True)
        self.assertIn(b"agree to the processing", r.data)
        c.post(f"/careers/{job_id}/apply", data={"full_name": "Bot", "email": "bot@x.com", "website": "spam",
                                                 "consent": "on", "resume": (io.BytesIO(b"cv"), "b.txt")},
               content_type="multipart/form-data")
        with self.app.app_context():
            self.assertIsNone(Candidate.query.filter_by(email="bot@x.com").first())

        # Unpublish hides it again
        self.login()
        c.post(f"/jobs/{job_id}/publish", data={"public": "0"})
        c.post("/logout")
        self.assertEqual(c.get(f"/careers/{job_id}").status_code, 404)

    def test_2_multi_provider_ai(self):
        c = self.c
        self.login()
        # Admin page renders for every provider
        for key in ai_providers.PROVIDERS:
            self.assertEqual(c.get(f"/admin/ai?provider={key}").status_code, 200, key)

        # Load models for Groq: filters out non-chat models
        models_payload = {"data": [{"id": "llama-3.3-70b-versatile"}, {"id": "whisper-large-v3"},
                                   {"id": "meta-llama/llama-guard-4-12b"}, {"id": "qwen/qwen3-32b"}]}
        with mock.patch.object(ai_providers.requests, "get", return_value=fake_response(200, models_payload)) as g:
            r = c.post("/admin/ai", data={"provider": "groq", "action": "load_models", "api_key": "gsk_test"},
                       follow_redirects=True)
            self.assertIn(b"Loaded 2 models", r.data)
            self.assertEqual(g.call_args.kwargs["headers"]["Authorization"], "Bearer gsk_test")
        self.assertIn(b"qwen/qwen3-32b", r.data)
        self.assertNotIn(b"whisper-large-v3", r.data)

        # Save Groq as the active provider
        c.post("/admin/ai", data={"provider": "groq", "action": "save", "model": "llama-3.3-70b-versatile",
                                  "make_active": "on", "enabled": "on", "top_n": "5", "batch_size": "2",
                                  "resume_chars": "5000"})
        with self.app.app_context():
            s = ai.get_settings()
            self.assertEqual((s.provider, s.model), ("groq", "llama-3.3-70b-versatile"))
            self.assertTrue(s.ready)
            job = JobDescription.query.first()
            job_id = job.id

        # JD analysis through Groq: json_schema rejected (400) -> falls back to json_object; fenced JSON parsed
        analysis = {"role_summary": "Python role", "seniority": "Mid", "required_skills": "Python, Django",
                    "preferred_skills": [], "min_experience": "3", "max_experience": None,
                    "title_variants": ["Backend Developer"], "search_keywords": ["python"],
                    "key_responsibilities": []}
        responses = [fake_response(400, {"error": {"message": "response_format json_schema not supported"}}),
                     fake_response(200, {"choices": [{"finish_reason": "stop", "message": {
                         "content": "```json\n" + json.dumps(analysis) + "\n```"}}],
                         "usage": {"prompt_tokens": 500, "completion_tokens": 100}})]
        with mock.patch.object(ai_providers.requests, "post", side_effect=responses) as p:
            r = c.post(f"/jobs/{job_id}/ai/analyze", follow_redirects=True)
            self.assertIn(b"AI analysis ready", r.data)
            self.assertEqual(p.call_count, 2)
            self.assertEqual(p.call_args_list[0].kwargs["json"]["response_format"]["type"], "json_schema")
            self.assertEqual(p.call_args_list[1].kwargs["json"]["response_format"]["type"], "json_object")
            self.assertTrue(p.call_args_list[0].args[0].startswith("https://api.groq.com/openai/v1/chat/completions"))
        with self.app.app_context():
            a = db.session.get(JobDescription, job_id).ai_analysis_dict
            self.assertEqual(a["required_skills"], ["Python", "Django"])  # comma string normalised to a list
            self.assertEqual(a["min_experience"], 3.0)

        # Candidate evaluation through Groq with a sloppy answer (string score, bad verdict)
        with self.app.app_context():
            m = MatchResult.query.filter_by(job_id=job_id).first()
            cand_id, match_id = m.candidate_id, m.id
        evals = {"evaluations": [{"candidate_ref": str(cand_id), "score": "88", "verdict": "great",
                                  "summary": "Good fit", "strengths": "Python, Django", "gaps": [],
                                  "interview_questions": ["Q1"]}]}
        ok = fake_response(200, {"choices": [{"finish_reason": "stop", "message": {"content": json.dumps(evals)}}],
                                 "usage": {"prompt_tokens": 900, "completion_tokens": 150}})
        with mock.patch.object(ai_providers.requests, "post", return_value=ok) as p:
            c.post(f"/jobs/{job_id}/ai/evaluate", data={"match_id": match_id})
            sent = p.call_args.kwargs["json"]["messages"][1]["content"]
            for pii in ("Priya", "Nair", "priya@mail.com", "90000"):
                self.assertNotIn(pii, sent)
            self.assertIn("[candidate]", sent)
            self.assertIn("Python developer with 5 years", sent)
        with self.app.app_context():
            m = db.session.get(MatchResult, match_id)
            self.assertEqual((m.ai_score, m.ai_verdict), (88, "Strong match"))
            self.assertEqual(m.ai_strength_list, ["Python", "Django"])

        # Rate limit surfaces as a friendly message
        with mock.patch.object(ai_providers.requests, "post", return_value=fake_response(429, {"error": "slow down"})),                 mock.patch.object(ai_providers.time, "sleep"):
            r = c.post(f"/jobs/{job_id}/ai/analyze", follow_redirects=True)
            self.assertIn(b"rate limit or free quota reached", r.data)

        # Ollama needs no key; connection error explains what to check
        c.post("/admin/ai", data={"provider": "ollama", "action": "save", "model_custom": "llama3.1",
                                  "make_active": "on", "enabled": "on"})
        with self.app.app_context():
            self.assertTrue(ai.get_settings().ready)
        with mock.patch.object(ai_providers.requests, "post",
                               side_effect=ai_providers.requests.ConnectionError()):
            r = c.post(f"/jobs/{job_id}/ai/analyze", follow_redirects=True)
            self.assertIn(b"Is Ollama running?", r.data)


    def test_3_publish_feed_and_provider_quirks(self):
        c = self.c
        self.login()
        c.post("/jobs/new", data={"title": "Workday Trainee", "company_name": "Acme Tech", "location": "Pune",
                                  "status": "On Hold", "employment_type": "Internship",
                                  "description": "Learn Workday HCM & configuration <basics>."})
        with self.app.app_context():
            job_id = JobDescription.query.filter_by(title="Workday Trainee").one().id
        # Publishing an On Hold job makes it Open and visible
        r = c.post(f"/jobs/{job_id}/publish", data={"public": "1"}, follow_redirects=True)
        self.assertIn(b"status changed to Open", r.data)
        with self.app.app_context():
            self.assertEqual(db.session.get(JobDescription, job_id).status, "Open")
        # Put it on hold again -> post page warns it's hidden
        with self.app.app_context():
            db.session.get(JobDescription, job_id).status = "On Hold"
            db.session.commit()
        self.assertIn(b"Hidden: status is On Hold", c.get(f"/jobs/{job_id}/post").data)
        c.post(f"/jobs/{job_id}/publish", data={"public": "1"})
        c.post("/logout")
        # Listing, filters, job page
        r = c.get("/careers/")
        self.assertIn(b"Workday Trainee", r.data)
        self.assertIn(b"Build your career at Acme Tech", r.data)
        self.assertIn(b"NEW", r.data)
        self.assertIn(b"Workday Trainee", c.get("/careers/?type=Internship&location=Pune").data)
        self.assertNotIn(b"Workday Trainee", c.get("/careers/?q=kubernetes").data)
        self.assertIn(b"Share this job", c.get(f"/careers/{job_id}").data)
        # Feed and sitemap are valid XML with escaped content
        import xml.etree.ElementTree as ET
        feed = ET.fromstring(c.get("/careers/feed.xml").data)
        titles = [j.findtext("title") for j in feed.findall("job")]
        self.assertIn("Workday Trainee", titles)
        job_el = [j for j in feed.findall("job") if j.findtext("title") == "Workday Trainee"][0]
        self.assertIn("<basics>", job_el.findtext("description"))
        self.assertTrue(job_el.findtext("url").startswith("https://jobs.example.com/careers/"))
        ET.fromstring(c.get("/careers/sitemap.xml").data)

        # Provider quirks: Google's list-shaped error, system-message rejection, temporary 503
        from app.services.ai_providers import chat_json, ProviderError
        schema = {"type": "object", "properties": {"ok": {"type": "boolean"}}, "required": ["ok"],
                  "additionalProperties": False}
        ok = fake_response(200, {"choices": [{"finish_reason": "stop", "message": {"content": '{"ok": true}'}}]})
        gone = fake_response(404, [{"error": {"code": 404, "message": "This model is no longer available to new users."}}])
        with mock.patch.object(ai_providers.requests, "post", return_value=gone):
            with self.assertRaises(ProviderError) as ctx:
                chat_json("gemini", "k", None, "old-model", "sys", "hi", schema)
            self.assertIn("no longer available to new users", str(ctx.exception))
        no_system = fake_response(400, [{"error": {"message": "Developer instruction is not enabled for models/x"}}])
        with mock.patch.object(ai_providers.requests, "post", side_effect=[no_system, ok]) as p:
            data, _ = chat_json("gemini", "k", None, "x", "sys", "hi", schema)
            self.assertEqual(data, {"ok": True})
            second = p.call_args_list[1].kwargs["json"]
            self.assertEqual([m["role"] for m in second["messages"]], ["user"])
            self.assertEqual(second["response_format"]["type"], "json_schema")
        busy = fake_response(503, {"error": {"message": "high demand"}})
        busy.headers = {}
        with mock.patch.object(ai_providers.requests, "post", side_effect=[busy, ok]), \
                mock.patch.object(ai_providers.time, "sleep") as sleep:
            data, _ = chat_json("gemini", "k", None, "x", "sys", "hi", schema)
            self.assertEqual(data, {"ok": True})
            sleep.assert_called_once()


if __name__ == "__main__":
    unittest.main()
