# SYNAPTA Staff Augmentation

Shared repository for the Staff Augmentation intern projects. Each part of the pipeline lives in its own
folder so people can work independently without touching each other's files.

## Pipeline

```
Job descriptions (database)  ──►  Candidate sourcing / matching  ──►  AI Interview Agent  ──►  TA review
         (teammate)                        (teammate)                   (Amanjot)             (reports)
```

| Folder | Part | Owner | Status |
|---|---|---|---|
| [`interview-agent/`](interview-agent/) | AI screening interviews: questions from a JD, recorded answers, AI scoring, camera checks, recruiter report | Amanjot | Working locally |
| `jd-database/` *(to add)* | Job descriptions found and stored for the team | _teammate_ | _to add_ |
| `docs/` | Shared notes, decisions, data shapes | Everyone | |

> Teammates: add your folder and a row to this table in your first PR.

## Rules

**Never commit secrets or candidate data.** This repo is **public**.
- API keys go in a local `.env` file (git-ignored). Commit a `.env.example` with empty values instead.
- Candidate recordings, databases and anything in `data/` are git-ignored. Keep it that way.
- Don't put real candidate names, emails, client names or rates in code, tests or examples.

**Branches**
- `main` is protected: every change goes through a pull request with **1 approval**.
- Branch names: `feature/<short-name>` for new work, `fix/<short-name>` for bug fixes,
  e.g. `feature/jd-interviews`, `fix/report-video`.
- Keep each PR to one thing, and inside your own folder where possible.

**Formatting** (to avoid messy merge conflicts)
- Python: [Black](https://black.readthedocs.io/) + [Ruff](https://docs.astral.sh/ruff/), config in `pyproject.toml`.
  `pip install black ruff`, then `black . && ruff check .`
- HTML / CSS / JS / JSON / Markdown: [Prettier](https://prettier.io/), config in `.prettierrc`.
- `.editorconfig` sets line endings, indentation and final newlines for every editor.

## Daily loop

```bash
git checkout main && git pull              # 1. start from the latest main
git checkout -b feature/your-task          # 2. branch out, commit small changes often
git add -A && git commit -m "Short summary"
git push -u origin feature/your-task       # 3. push and open a pull request on GitHub
```
4. A teammate reviews and merges. Do a quick check-in whenever someone merges a big change or gets stuck.

Task board: GitHub Projects with three columns: **To Do**, **In Progress**, **Done**. Pull one card at a time.

## Interfaces between the parts

Agree on these shapes before building, so everyone can code without waiting on each other.
Full details: [`docs/interfaces.md`](docs/interfaces.md).

- **Job description record** (from the JD database, used by the Interview Agent to build an interview)
- **Interview report** (from the Interview Agent, for TA and any dashboard)
