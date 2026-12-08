# AI Interview plug-in for the Staff Augmentation app

Puts the AI Interview Agent's builder inside Mahipal's app (`mahipal/`) **without changing his code**.
Recruiters stay in one app; the AI work and the candidate's camera interview stay in
[`../jd-interview-agent`](../jd-interview-agent).

What it adds to his app:

- **Interviews** in the sidebar: every JD with its interview status.
- An **AI screening interview** panel on each JD page.
- A **builder** per JD: seniority, generate questions, edit / reorder / remove, add a question by type,
  approve & go live, close / reopen, the shareable link, **Send interview** to matched candidates (their name
  and email are filled in, so they type nothing), scores and full reports.

## Try it

1. Start the interview agent (port 8020): `cd aman/jd-interview-agent` then `python -m uvicorn app.main:app --port 8020`
2. Start Mahipal's app with the plug-in (port 5000), using his venv:
   ```powershell
   cd aman\staffaug-interview-plugin
   ..\..\mahipal\.venv\Scripts\python.exe run_with_staffaug.py
   ```
3. Open http://localhost:5000, open a JD, and use the **AI screening interview** panel.

## Switching it on in his app for real (Mahipal's call)

One line in `mahipal/app/__init__.py`, at the end of `create_app()` (with this folder on the Python path):

```python
import interview_plugin; interview_plugin.register(app)
```

Settings, in his `.env`:

| Setting | Value |
|---|---|
| `INTERVIEW_AGENT_URL` | e.g. `http://localhost:8020`. Empty = plug-in off |
| `INTERVIEW_AGENT_KEY` | Only if the agent sets `INTEGRATION_KEY` (same value) |
| `INTERVIEW_AGENT_ADMIN_TOKEN` | Only if the agent sets `ADMIN_TOKEN` (same value) |

The sidebar link and the JD panel are added to his finished pages, so his templates stay as they are. If he'd
rather place the panel himself, use `register(app, inject=False)` and link to `/interviews/jobs/<jd id>`.

## Tests

With his venv: `..\..\mahipal\.venv\Scripts\python.exe -m unittest discover tests -v`
