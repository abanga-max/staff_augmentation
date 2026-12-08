"""Plug-in + Mahipal's app + a real AI Interview Agent (mock AI, throwaway data), end to end.

Run with Mahipal's venv:  ..\\..\\mahipal\\.venv\\Scripts\\python.exe -m unittest discover tests -v
The agent is started with the system `python` (needs the agent's requirements); set AGENT_PYTHON to change it.
"""
import os
import re
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path

import requests

HERE = Path(__file__).resolve().parents[1]
REPO = HERE.parents[1]
sys.path[:0] = [str(REPO / "mahipal"), str(HERE)]

from config import Config  # noqa: E402  (Mahipal's)


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


PORT = _free_port()
AGENT = f"http://127.0.0.1:{PORT}"


class TestConfig(Config):
    TESTING = True
    WTF_CSRF_ENABLED = False
    _tmp = tempfile.mkdtemp()
    SQLALCHEMY_DATABASE_URI = "sqlite:///" + os.path.join(_tmp, "t.db").replace("\\", "/")
    UPLOAD_FOLDER = os.path.join(_tmp, "resumes")
    ADMIN_USERNAME = "admin"
    ADMIN_PASSWORD = "Admin12345"
    INTERVIEW_AGENT_URL = AGENT
    INTERVIEW_AGENT_KEY = "plugin-test-key"


from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Candidate, JobDescription, MatchResult  # noqa: E402

import interview_plugin  # noqa: E402


class PluginTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = {**os.environ, "AI_MOCK": "1", "DATA_DIR": tempfile.mkdtemp(prefix="plugin-agent-"),
               "INTEGRATION_KEY": "plugin-test-key", "ADMIN_TOKEN": "", "SEED_SAMPLE_JOBS": "0",
               "PUBLIC_BASE_URL": AGENT}
        cls.agent = subprocess.Popen([os.environ.get("AGENT_PYTHON", "python"), "-m", "uvicorn", "app.main:app",
                                      "--host", "127.0.0.1", "--port", str(PORT)],
                                     cwd=REPO / "aman" / "jd-interview-agent", env=env,
                                     stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        for _ in range(60):
            try:
                requests.get(AGENT + "/api/jobs", headers={"X-Api-Key": "plugin-test-key"}, timeout=1)
                break
            except requests.RequestException:
                time.sleep(0.25)
        else:
            cls.agent.kill()
            raise unittest.SkipTest("Couldn't start the interview agent")
        cls.app = interview_plugin.register(create_app(TestConfig))
        cls.c = cls.app.test_client()
        cls.c.post("/login", data={"username": "admin", "password": "Admin12345"})

    @classmethod
    def tearDownClass(cls):
        cls.agent.kill()
        cls.agent.wait()

    def page(self, url):
        r = self.c.get(url)
        self.assertEqual(r.status_code, 200, url)
        return r.get_data(as_text=True)

    def test_full_flow(self):
        c = self.c
        c.post("/jobs/new", data={"title": "Principal Managing Partner", "min_experience": "1", "max_experience": "3",
                                  "description": "Own client relationships and grow the technology consulting practice."})
        with self.app.app_context():
            job = JobDescription.query.filter_by(title="Principal Managing Partner").one()
            cand = Candidate(full_name="Priya S", email="priya@x.com")
            no_mail = Candidate(full_name="No Mail")
            db.session.add_all([cand, no_mail])
            db.session.flush()
            m = MatchResult(job_id=job.id, candidate_id=cand.id, score=72, stage="Shortlisted")
            m2 = MatchResult(job_id=job.id, candidate_id=no_mail.id, score=50, stage="Identified")
            db.session.add_all([m, m2])
            db.session.commit()
            jid, mid = job.id, m.id

        # His JD page gets the panel + sidebar link; the JD reached the agent with the title's level.
        jd_page = self.page(f"/jobs/{jid}")
        self.assertIn("AI screening interview", jd_page)
        self.assertIn('href="/interviews/"', jd_page)
        self.assertLess(jd_page.index("AI screening interview"), jd_page.index("Matched candidates"))
        builder = self.page(f"/interviews/jobs/{jid}")
        self.assertIn('value="principal" selected', builder)
        self.assertIn("Generate questions", builder)

        # Generate 3 junior questions -> in review.
        c.post(f"/interviews/jobs/{jid}/generate", data={"seniority": "junior", "num_questions": "3",
                                                         "think_seconds": "20", "answer_seconds": "90"})
        builder = self.page(f"/interviews/jobs/{jid}")
        self.assertIn("Questions in review", builder)
        self.assertIn('name="count" value="3"', builder)
        self.assertIn('value="junior" selected', builder)

        # Edit: change Q1 text, remove Q3, move Q2 first; then add one by type.
        form = {"count": "3", "seniority": "junior", "briefing": "Welcome!", "action": "save"}
        for i in range(3):
            form.update({f"q-{i}-text": f"Question number {i} for the role?", f"q-{i}-category": "technical",
                         f"q-{i}-pos": str(i + 1), f"q-{i}-think": "20", f"q-{i}-answer": "90",
                         f"q-{i}-keys": "point a\npoint b", f"q-{i}-flags": "[]"})
        form.update({"q-1-pos": "0", "q-2-remove": "on"})
        c.post(f"/interviews/jobs/{jid}/questions", data=form)
        builder = self.page(f"/interviews/jobs/{jid}")
        self.assertIn('name="count" value="2"', builder)
        self.assertLess(builder.index("Question number 1"), builder.index("Question number 0"))
        self.assertNotIn("Question number 2", builder)
        form2 = {k: v for k, v in form.items() if not k.startswith("q-")}
        form2.update({"count": "2", "action": "add", "add_category": "motivation"})
        for i, n in enumerate((1, 0)):
            form2.update({f"q-{i}-text": f"Question number {n} for the role?", f"q-{i}-category": "technical",
                          f"q-{i}-pos": str(i + 1), f"q-{i}-think": "20", f"q-{i}-answer": "90",
                          f"q-{i}-keys": "point a", f"q-{i}-flags": "[]"})
        c.post(f"/interviews/jobs/{jid}/questions", data=form2)
        builder = self.page(f"/interviews/jobs/{jid}")
        self.assertIn('name="count" value="3"', builder)
        self.assertIn('<option value="motivation" selected', builder)

        # Approve -> live; share link shown; send to the candidate (name/email filled in).
        form2.update({"action": "publish", "count": "2"})
        c.post(f"/interviews/jobs/{jid}/questions", data=form2)
        builder = self.page(f"/interviews/jobs/{jid}")
        self.assertIn("Close interview", builder)
        self.assertIn(f"{AGENT}/j/", builder)
        self.assertIn(f"/interviews/jobs/{jid}/invite/{mid}", builder)
        r = c.post(f"/interviews/jobs/{jid}/invite/{mid}", follow_redirects=True).get_data(as_text=True)
        link = re.search(re.escape(AGENT) + r"/i/[\w-]+", r).group(0)
        info = requests.get(AGENT + "/api/interview/" + link.rsplit("/", 1)[1]).json()
        self.assertEqual(info["candidate_name"], "Priya S")
        self.assertFalse(info["details_pending"])
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, mid).stage, "Interview")
        self.assertIn("Copy link", self.page(f"/interviews/jobs/{jid}"))

        # Interviews list + report page for an attempt with no report yet.
        self.assertIn("Principal Managing Partner", self.page("/interviews/"))
        iv_id = requests.get(f"{AGENT}/api/jobs/staffaug-{jid}/results",
                             headers={"X-Api-Key": "plugin-test-key"}).json()[0]["interview_id"]
        self.assertIn("No report yet", self.page(f"/interviews/report/{iv_id}?job={jid}"))

        # Close, then reopen.
        c.post(f"/interviews/jobs/{jid}/status", data={"to": "closed"})
        self.assertIn("Reopen", self.page(f"/interviews/jobs/{jid}"))
        c.post(f"/interviews/jobs/{jid}/status", data={"to": "live"})
        self.assertIn("Close interview", self.page(f"/interviews/jobs/{jid}"))

    def test_his_pages_still_work(self):
        for url in ["/", "/jobs/", "/candidates/", "/admin/users"]:
            self.assertEqual(self.c.get(url).status_code, 200, url)
        self.assertNotIn("/interviews/", self.c.get("/careers/").get_data(as_text=True))


if __name__ == "__main__":
    unittest.main()
