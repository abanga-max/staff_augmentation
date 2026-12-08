"""Run Mahipal's Staff Augmentation app with the interview plug-in switched on, without changing his code.

    cd aman/staffaug-interview-plugin
    ..\..\mahipal\.venv\Scripts\python.exe run_with_staffaug.py

Needs the AI Interview Agent running too (aman/jd-interview-agent, port 8020).
"""
import os
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
HOST_APP = HERE.parents[1] / "mahipal"
sys.path[:0] = [str(HOST_APP), str(HERE)]
os.environ.setdefault("INTERVIEW_AGENT_URL", "http://localhost:8020")

from app import create_app  # noqa: E402  (Mahipal's app)

import interview_plugin  # noqa: E402

app = interview_plugin.register(create_app())

if __name__ == "__main__":
    app.run(host="127.0.0.1", port=int(os.environ.get("PORT", 5000)), debug=False)
