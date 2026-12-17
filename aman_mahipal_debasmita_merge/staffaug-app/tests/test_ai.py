"""AI matching tests with a fake Anthropic client (no network, no API key needed)."""
import json
import os
import sys
import tempfile
import unittest
from types import SimpleNamespace
from unittest import mock

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from config import Config  # noqa: E402


class AITestConfig(Config):
    TESTING = True
    INTERVIEW_AGENT_URL = ""  # no real interview agent in these tests
    WTF_CSRF_ENABLED = False
    _tmp = tempfile.mkdtemp()
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(_tmp, "ai.db").replace("\\", "/")
    UPLOAD_FOLDER = os.path.join(_tmp, "resumes")
    ADMIN_USERNAME = "admin"
    ADMIN_PASSWORD = "Admin12345"


from app import create_app  # noqa: E402
from app.models import Candidate, JobDescription, MatchResult, SearchRun  # noqa: E402
from app.services import ai  # noqa: E402


class FakeMessages:
    def __init__(self, calls):
        self.calls = calls

    def create(self, **kwargs):
        self.calls.append(kwargs)
        system = kwargs["system"]
        system_text = system if isinstance(system, str) else system[0]["text"]
        user = kwargs["messages"][0]["content"]
        if "Analyse the job description" in system_text:
            data = {"role_summary": "Backend Python role.", "seniority": "Senior",
                    "required_skills": ["Python", "Django", "AWS"], "preferred_skills": ["Docker"],
                    "min_experience": 4, "max_experience": -1,
                    "title_variants": ["Backend Engineer"], "search_keywords": ["python django"],
                    "key_responsibilities": ["Build APIs"]}
        else:
            payload = json.loads(user.split("\n\n", 1)[1])
            evs = []
            for c in payload["candidates"]:
                strong = "Django" in (c.get("skills") or "")
                evs.append({"candidate_ref": c["candidate_ref"], "score": 150 if strong else 30,
                            "verdict": "Strong match" if strong else "Weak match",
                            "summary": "Fits." if strong else "Different stack.",
                            "strengths": ["Django"] if strong else [], "gaps": [] if strong else ["No Python"],
                            "interview_questions": ["Q1", "Q2"]})
            data = {"evaluations": evs}
        return SimpleNamespace(stop_reason="end_turn",
                               content=[SimpleNamespace(type="thinking", thinking=""),
                                        SimpleNamespace(type="text", text=json.dumps(data))],
                               usage=SimpleNamespace(input_tokens=1000, output_tokens=200))


class FakeClient:
    def __init__(self, calls):
        self.messages = FakeMessages(calls)
        self.beta = SimpleNamespace(messages=FakeMessages(calls))


class AITest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = create_app(AITestConfig)
        cls.c = cls.app.test_client()
        cls.c.post("/login", data={"username": "admin", "password": "Admin12345"})

    def test_ai_flow(self):
        c, calls = self.c, []
        # Settings page + enable with a (fake) key
        self.assertEqual(c.get("/admin/ai").status_code, 200)
        c.post("/admin/ai", data={"enabled": "on", "api_key": "sk-ant-test", "model": "claude-opus-5-5",
                                  "effort": "medium", "top_n": "10", "batch_size": "2", "resume_chars": "5000"})
        with self.app.app_context():
            s = ai.get_settings()
            self.assertTrue(s.ready)
            self.assertEqual(s.batch_size, 2)

        # Data: 3 candidates + a JD
        for name, email, skills, title in [
                ("Rahul Verma", "r@x.com", "Python, Django, AWS", "Senior Python Developer"),
                ("Anita Rao", "a@x.com", "Java, Spring Boot", "Java Developer"),
                ("Vikram S", "v@x.com", "Python, Django, Docker", "Backend Engineer")]:
            c.post("/candidates/new", data={"full_name": name, "email": email, "skills": skills,
                                            "current_title": title, "location": "Bengaluru",
                                            "phone": "+91 99999 00000", "source": "internal", "status": "New"})
        c.post("/jobs/new", data={"title": "Python Developer", "location": "Bengaluru", "status": "Open",
                                  "description": "Python developer with Django and AWS. Docker nice to have.",
                                  "employment_type": "Full-time"})
        with self.app.app_context():
            job_id = JobDescription.query.one().id

        with mock.patch.object(ai, "_client", return_value=FakeClient(calls)):
            # JD analysis -> apply
            r = c.post(f"/jobs/{job_id}/ai/analyze", follow_redirects=True)
            self.assertIn(b"AI analysis ready", r.data)
            self.assertIn(b"Backend Engineer", r.data)
            c.post(f"/jobs/{job_id}/ai/apply")
            with self.app.app_context():
                job = JobDescription.query.one()
                self.assertEqual(job.min_experience, 4)
                self.assertIsNone(job.max_experience)
                self.assertIn("Docker", job.preferred_skill_list)

            # Search with AI
            n_before = len(calls)
            r = c.post(f"/jobs/{job_id}/search", data={"internal": "on", "use_ai": "on"}, follow_redirects=True)
            self.assertIn(b"AI evaluated", r.data)
            self.assertIn(b"Strong match", r.data)
            eval_calls = calls[n_before:]
            self.assertTrue(eval_calls)
            req = eval_calls[0]
            # Request shape: default model, fallbacks, structured output, effort, cached system prompt
            self.assertEqual(req["model"], "claude-opus-5-5")
            self.assertEqual(req["fallbacks"], "default")
            self.assertEqual(req["output_config"]["effort"], "medium")
            self.assertEqual(req["output_config"]["format"]["type"], "json_schema")
            self.assertEqual(req["system"][0]["cache_control"], {"type": "ephemeral"})
            # Privacy: no names / emails / phones sent
            sent = " ".join(k["messages"][0]["content"] for k in eval_calls)
            for pii in ("Rahul", "r@x.com", "99999", "Anita"):
                self.assertNotIn(pii, sent)

            with self.app.app_context():
                ms = MatchResult.query.filter_by(job_id=job_id).all()
                evaluated = [m for m in ms if m.ai_score is not None]
                self.assertTrue(evaluated)
                top = max(ms, key=lambda m: m.score)
                self.assertEqual(top.ai_score, 100)  # clamped from 150
                self.assertEqual(top.ai_verdict, "Strong match")
                self.assertEqual(top.ai_question_list, ["Q1", "Q2"])
                self.assertIsNotNone(top.rule_score)
                run = SearchRun.query.order_by(SearchRun.id.desc()).first()
                self.assertEqual(run.ai_evaluated, len(evaluated))
                self.assertGreater(run.ai_input_tokens, 0)

            # Re-run: nothing changed -> no new AI calls
            n_before = len(calls)
            c.post(f"/jobs/{job_id}/search", data={"internal": "on", "use_ai": "on"})
            self.assertEqual(len(calls), n_before)

            # Candidate edited -> becomes stale -> re-evaluated on demand
            with self.app.app_context():
                cand = Candidate.query.filter_by(email="r@x.com").one()
                cand_id = cand.id
                mid = MatchResult.query.filter_by(job_id=job_id, candidate_id=cand_id).one().id
            c.post(f"/candidates/{cand_id}/edit", data={"full_name": "Rahul Verma", "email": "r@x.com",
                                                        "skills": "Python, Django, AWS, Kubernetes",
                                                        "status": "New"})
            n_before = len(calls)
            r = c.post(f"/jobs/{job_id}/ai/evaluate", data={"match_id": mid}, follow_redirects=True)
            self.assertEqual(len(calls), n_before + 1)
            self.assertEqual(c.get(f"/jobs/{job_id}/export.csv").status_code, 200)

        # API errors surface as friendly messages, not crashes
        import anthropic
        import httpx2
        req = httpx2.Request("POST", "https://api.anthropic.com/v1/messages")
        err = anthropic.AuthenticationError("bad key", response=httpx2.Response(401, request=req), body=None)
        bad = FakeClient([])
        bad.beta.messages.create = mock.Mock(side_effect=err)
        with mock.patch.object(ai, "_client", return_value=bad):
            r = c.post(f"/jobs/{job_id}/ai/analyze", follow_redirects=True)
            self.assertIn(b"Invalid Anthropic API key", r.data)


if __name__ == "__main__":
    unittest.main()
