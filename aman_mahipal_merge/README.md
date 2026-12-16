# Aman + Mahipal merged

Mahipal's Staff Augmentation app with Aman's AI interviews built in. Two apps that run side by side:

| Folder | What it is | Port |
|---|---|---|
| [staffaug-app/](staffaug-app/) | Mahipal's app (JDs, candidates, matching, careers page) **plus** the interview builder (`interview_plugin/`) | 5000 |
| [interview-agent/](interview-agent/) | Aman's AI Interview Agent: writes the questions, runs the candidate's camera interview, scores it | 8020 |

Recruiters only use the Staff Augmentation app. On any JD: **AI screening interview → Create interview questions**,
pick the seniority, generate, edit / add questions by type, approve, then **Send interview** to matched candidates
(their name and email are filled in for them). Scores and reports show up in the same app.

Copied from `mahipal/` and `aman/jd-interview-agent/` on 8 Dec 2026. Changes to the originals don't flow in automatically.

## Run it (Windows / PowerShell)

1. Interview agent (needs an OpenAI key in its `.env`):
   ```powershell
   cd aman_mahipal_merge\interview-agent
   pip install -r requirements.txt
   copy .env.example .env      # then add OPENAI_API_KEY
   python -m uvicorn app.main:app --port 8020
   ```
2. Staff Augmentation app, in a second terminal:
   ```powershell
   cd aman_mahipal_merge\staffaug-app
   python -m venv .venv
   .\.venv\Scripts\python.exe -m pip install -r requirements.txt
   copy .env.example .env      # set ADMIN_PASSWORD
   .\.venv\Scripts\python.exe run.py
   ```
3. Open http://localhost:5000 and sign in as `admin`.

## Tests

- `staffaug-app`: `.\.venv\Scripts\python.exe -m unittest discover tests -v` (the interview test also starts the agent with mock AI)
- `interview-agent`: `python -m pytest -q`
