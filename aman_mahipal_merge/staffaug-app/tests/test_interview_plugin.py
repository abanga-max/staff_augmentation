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

HERE = Path(__file__).resolve().parents[1]          # staffaug-app
AGENT_DIR = HERE.parent / "interview-agent"
sys.path.insert(0, str(HERE))

from config import Config  # noqa: E402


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
    # Never use the real mail settings from .env in tests (that would send real emails).
    INTERVIEW_MAIL_SERVER = INTERVIEW_MAIL_PORT = INTERVIEW_MAIL_USERNAME = ""
    INTERVIEW_MAIL_PASSWORD = INTERVIEW_MAIL_FROM = INTERVIEW_MAIL_TLS = ""


from app import create_app  # noqa: E402
from app.extensions import db  # noqa: E402
from app.models import Candidate, JobDescription, MatchResult  # noqa: E402



class PluginTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        env = {**os.environ, "AI_MOCK": "1", "DATA_DIR": tempfile.mkdtemp(prefix="plugin-agent-"),
               "INTEGRATION_KEY": "plugin-test-key", "ADMIN_TOKEN": "", "SEED_SAMPLE_JOBS": "0",
               "PUBLIC_BASE_URL": AGENT}
        cls.agent = subprocess.Popen([os.environ.get("AGENT_PYTHON", "python"), "-m", "uvicorn", "app.main:app",
                                      "--host", "127.0.0.1", "--port", str(PORT)],
                                     cwd=AGENT_DIR, env=env,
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
        cls.app = create_app(TestConfig)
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
        self.assertNotIn(f"{AGENT}/j/", builder)   # no public sign-up link
        self.assertIn("Sending interviews", builder)
        self.assertIn(f"/interviews/jobs/{jid}/invite/{mid}", builder)
        r = c.post(f"/interviews/jobs/{jid}/invite/{mid}", follow_redirects=True).get_data(as_text=True)
        link = re.search(re.escape(AGENT) + r"/i/[\w-]+", r).group(0)
        info = requests.get(AGENT + "/api/interview/" + link.rsplit("/", 1)[1]).json()
        self.assertEqual(info["candidate_name"], "Priya S")
        self.assertFalse(info["details_pending"])
        with self.app.app_context():
            self.assertEqual(db.session.get(MatchResult, mid).stage, "Interview")
        self.assertIn("Copy link", self.page(f"/interviews/jobs/{jid}"))

        # Send interview lands on the invitation email: filled in for this candidate, with their own link.
        self.assertIn("Interview invitation", r)
        self.assertIn("Hi Priya,", r)
        self.assertIn("Screening interview: Principal Managing Partner", r)
        self.assertIn("set up yet (it needs a company email account", r)   # no mail settings -> copy
        email_url = f"/interviews/jobs/{jid}/email/{mid}"
        form = {"subject": "Screening interview", "body": f"Hi Priya,\n\n{link}"}
        self.assertEqual(c.post(email_url, data={**form, "method": "copied"}).status_code, 204)
        r = c.post(email_url, data={**form, "method": "sent"}, follow_redirects=True).get_data(as_text=True)
        self.assertIn("Use Copy message and paste it", r)      # can't "send" without settings; not logged
        from unittest import mock
        self.app.config.update(INTERVIEW_MAIL_SERVER="smtp.test", INTERVIEW_MAIL_FROM="ta@test.com")
        try:
            with mock.patch("smtplib.SMTP") as smtp:
                c.post(email_url, data={**form, "method": "sent"})
                sent = smtp.return_value.__enter__.return_value.send_message.call_args[0][0]
        finally:
            self.app.config.update(INTERVIEW_MAIL_SERVER="", INTERVIEW_MAIL_FROM="")
        self.assertEqual(sent["To"], "priya@x.com")
        self.assertIn(link, sent.get_content())
        page = self.page(email_url)
        self.assertEqual(page.count("Sent from the app"), 1)
        self.assertEqual(page.count("<b>Copied</b>"), 1)
        self.assertIn("Invitation: sent from the app", self.page(f"/interviews/jobs/{jid}"))
        # Sending again keeps the same link: nothing new is created.
        r = c.post(f"/interviews/jobs/{jid}/invite/{mid}", follow_redirects=True).get_data(as_text=True)
        self.assertIn("already has an interview", r)
        self.assertIn(link, r)

        # Interview Pipeline page: in the sidebar, lists the candidate with their interview and invitation.
        apps = self.page("/interviews/applications")
        self.assertIn('href="/interviews/applications"', apps)
        self.assertIn("Priya S", apps)
        self.assertIn("No Mail", apps)
        self.assertIn("Last email: sent from the app", apps)
        self.assertIn("Email again", apps)
        self.assertNotIn("Priya S", self.page("/interviews/applications?stage=Identified"))
        self.assertIn("No Mail", self.page("/interviews/applications?q=mail"))

        # Rounds: the AI screening is round 1; schedule round 2, email it, record results, remove one.
        self.assertIn("R1</span> AI screening", apps)
        rounds = self.page(f"/interviews/rounds/{mid}")
        self.assertIn("Round 1 · AI screening", rounds)
        self.assertIn("Add round 2", rounds)
        r = c.post(f"/interviews/rounds/{mid}/add", data={"kind": "live", "scheduled_at": "2026-12-12T14:00",
                                                          "duration": "60", "interviewer": "Deepesh",
                                                          "meeting_link": "https://teams.example.com/abc",
                                                          "action": "email"}, follow_redirects=True)
        page = r.get_data(as_text=True)
        self.assertIn("Round 2 invitation", page)
        self.assertIn("Saturday 12 December at 14:00 EST, about 60 minutes", page)
        self.assertIn("calendar.ics", page)
        self.assertIn("https://teams.example.com/abc", page)
        self.assertNotIn(f"{AGENT}/i/", page.split("<textarea")[1].split("</textarea>")[0])  # no AI link in it
        self.assertIn("Round 2 · Live interview", self.page(f"/interviews/rounds/{mid}"))
        self.assertIn("Pick a date and time", c.post(f"/interviews/rounds/{mid}/add", data={"kind": "live"},
                                                     follow_redirects=True).get_data(as_text=True))
        self.assertIn("should start with https://", c.post(f"/interviews/rounds/{mid}/add", data={
            "kind": "live", "scheduled_at": "2026-12-12T14:00", "meeting_link": "javascript:alert(1)"},
            follow_redirects=True).get_data(as_text=True))
        c.post(f"/interviews/rounds/{mid}/add", data={"kind": "final", "scheduled_at": "2026-12-15T10:00"})
        from interview_plugin.models import InterviewRound
        with self.app.app_context():
            r2, r3 = (InterviewRound.query.filter_by(match_id=mid, number=n).one().id for n in (2, 3))
            ai_round = InterviewRound.query.filter_by(match_id=mid, number=1).one().id
        c.post(f"/interviews/rounds/round/{r2}", data={"status": "scheduled", "notes": "Strong on forecasting"})

        # "Add to calendar" file: right time (14:00 Toronto = 19:00 UTC), link, no internal notes; none for the AI round.
        r = c.get(f"/interviews/rounds/round/{r2}/calendar.ics")
        self.assertEqual(r.status_code, 200)
        self.assertTrue(r.mimetype == "text/calendar")
        ics = r.get_data(as_text=True)
        for part in ("BEGIN:VEVENT", f"UID:interview-round-{r2}@staff-augmentation", "DTSTART:20261212T190000Z",
                     "DTEND:20261212T200000Z", "LOCATION:https://teams.example.com/abc", "STATUS:CONFIRMED"):
            self.assertIn(part, ics)
        self.assertNotIn("forecasting", ics)
        self.assertTrue(all(len(l.encode()) <= 75 for l in ics.split("\r\n")))
        self.assertEqual(c.get(f"/interviews/rounds/round/{ai_round}/calendar.ics").status_code, 404)
        self.assertIn("Add to calendar", self.page(f"/interviews/rounds/{mid}"))
        # Sending the round invitation attaches the calendar file.
        self.app.config.update(INTERVIEW_MAIL_SERVER="smtp.test", INTERVIEW_MAIL_FROM="ta@test.com")
        try:
            with mock.patch("smtplib.SMTP") as smtp:
                c.post(f"/interviews/jobs/{jid}/email/{mid}?round={r2}",
                       data={"method": "sent", "subject": "Interview round 2", "body": "See you then"})
                sent = smtp.return_value.__enter__.return_value.send_message.call_args[0][0]
        finally:
            self.app.config.update(INTERVIEW_MAIL_SERVER="", INTERVIEW_MAIL_FROM="")
        att = [p for p in sent.iter_attachments()]
        self.assertEqual([a.get_filename() for a in att], ["interview-round-2.ics"])
        self.assertIn("DTSTART:20261212T190000Z", att[0].get_content())
        c.post(f"/interviews/rounds/round/{r2}", data={"status": "cancelled"})
        self.assertIn("STATUS:CANCELLED", c.get(f"/interviews/rounds/round/{r2}/calendar.ics").get_data(as_text=True))
        c.post(f"/interviews/rounds/round/{r2}", data={"status": "passed", "notes": "Strong on forecasting"})
        c.post(f"/interviews/rounds/round/{r3}", data={"action": "delete"})
        c.post(f"/interviews/rounds/round/{ai_round}", data={"action": "delete"})   # the AI round can't be removed
        rounds = self.page(f"/interviews/rounds/{mid}")
        self.assertIn("Strong on forecasting", rounds)
        self.assertIn("Round 1 · AI screening", rounds)
        self.assertNotIn("Round 3 · Final", rounds)
        self.assertIn("R2</span> Live interview · passed", self.page("/interviews/applications"))

        # Interviews list + report page for an attempt with no report yet.
        self.assertIn("Principal Managing Partner", self.page("/interviews/"))
        iv_id = requests.get(f"{AGENT}/api/jobs/staffaug-{jid}/results",
                             headers={"X-Api-Key": "plugin-test-key"}).json()[0]["interview_id"]
        self.assertIn("No report yet", self.page(f"/interviews/report/{iv_id}?job={jid}"))

        # The candidate answers with video, finishes, and gets scored (mock AI).
        token = link.rsplit("/", 1)[1]
        api = f"{AGENT}/api/interview/{token}"
        self.assertTrue(requests.post(api + "/start", json={"consent": True}).ok)
        video = b"\x1aE\xdf\xa3" + b"v" * 5000   # stand-in webm bytes
        while not (nxt := requests.get(api + "/next").json())["done"]:
            r = requests.post(api + "/answer", data={"question_id": nxt["question"]["id"], "duration_seconds": "12"},
                              files={"audio": ("a.webm", b"a" * 3000, "audio/webm"),
                                     "video": ("v.webm", video, "video/webm")})
            self.assertTrue(r.ok, r.text)
        self.assertTrue(requests.post(api + "/finish").ok)
        for _ in range(80):
            if requests.get(f"{AGENT}/api/admin/interviews/{iv_id}").json()["status"] == "evaluated":
                break
            time.sleep(0.25)

        # The full report, recordings included, is on this app's page; videos come through this app.
        rep = self.page(f"/interviews/report/{iv_id}?job={jid}")
        self.assertIn("Overall score", rep)
        self.assertIn("Integrity review", rep)
        self.assertNotIn(f"{AGENT}/admin/report", rep)
        src = re.search(r'<video id="vid-1"[^>]*src="([^"]+)"', rep).group(1)
        self.assertTrue(src.startswith("/interviews/media/"))
        whole = c.get(src)
        self.assertEqual(whole.status_code, 200)
        self.assertEqual(whole.data, video)
        part = c.get(src, headers={"Range": "bytes=0-99"})   # what the player asks for when jumping to a moment
        self.assertEqual(part.status_code, 206)
        self.assertEqual(len(part.data), 100)
        self.assertEqual(c.get("/interviews/media/999999/video").status_code, 404)
        self.assertEqual(c.get(src.replace("/video", "/bogus")).status_code, 404)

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
