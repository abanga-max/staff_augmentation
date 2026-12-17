"""On-screen integrity checks: validating what the browser sends, and summarising it for the report.

The checks themselves run in the candidate's browser (static/proctor.js). The server only receives short event
notes (type, time, duration) and a few small snapshots of flagged moments. Nothing here identifies a person
(no face recognition / biometric templates) and nothing here changes the interview score.
"""
import base64
import json
from collections import Counter
from pathlib import Path

LABELS = {
    "looked_away": "Looked away from the screen",
    "reading_pattern": "Eye movement like reading",
    "head_turned": "Head turned away",
    "no_face": "Face not visible",
    "multiple_faces": "More than one person in view",
    "phone": "Phone visible",
    "voice_no_lips": "Voice heard while lips weren't moving",
    "long_silence": "Long silence while recording",
    "noisy": "Noisy background",
    "fullscreen_exit": "Left full screen",
    "copy_paste": "Copy / paste or right-click attempt",
    "focus_lost": "Clicked away from the interview window",
}
HIGH = {"multiple_faces", "phone", "voice_no_lips"}
ATTENTION = {"looked_away", "head_turned", "no_face"}
BROWSER = {"fullscreen_exit", "copy_paste", "focus_lost"}

LEVELS = {
    "high": ("High concern: review the recordings", "bad"),
    "medium": ("Some concern: worth a look", "warn"),
    "low": ("Low concern", "ok"),
    "none": ("No concerns found", "ok"),
    "unchecked": ("Camera checks were not available", ""),
}

MAX_EVENTS = 300
MAX_SNAPSHOTS = 8
MAX_SNAPSHOT_CHARS = 120_000
JPEG_PREFIX = "data:image/jpeg;base64,"


def _num(value):
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    return round(min(max(n, 0.0), 3600.0), 1)


def parse_events(raw: str, audio_path: Path) -> dict:
    """Validate the browser's JSON and save snapshots next to the audio file. Returns what to store."""
    try:
        data = json.loads(raw) if raw else {}
    except (ValueError, TypeError):
        data = {}
    if not isinstance(data, dict):
        data = {}
    status = data.get("status") if data.get("status") in {"ready", "unavailable", "off", "loading"} else "off"
    events, snaps = [], 0
    for e in (data.get("events") or [])[:MAX_EVENTS]:
        if not isinstance(e, dict) or e.get("type") not in LABELS:
            continue
        ev = {"type": e["type"], "t": _num(e.get("t")), "d": _num(e.get("d"))}
        snap = e.get("snap")
        if isinstance(snap, str) and snap.startswith(JPEG_PREFIX) and len(snap) <= MAX_SNAPSHOT_CHARS and snaps < MAX_SNAPSHOTS:
            try:
                data_bytes = base64.b64decode(snap[len(JPEG_PREFIX):], validate=True)
                if data_bytes[:3] == b"\xff\xd8\xff":           # real JPEG
                    snapshot_path(audio_path, snaps).write_bytes(data_bytes)
                    ev["snap"] = snaps
                    snaps += 1
            except (ValueError, OSError):
                pass
        events.append(ev)
    return {"status": "unavailable" if status == "loading" else status, "events": events}


def snapshot_path(audio_path: Path, n: int) -> Path:
    audio_path = Path(audio_path)
    return audio_path.with_name(f"{audio_path.stem}_snap{n}.jpg")


def load(raw) -> dict | None:
    if not raw:
        return None
    try:
        return json.loads(raw)
    except (ValueError, TypeError):
        return None


def describe(ev: dict) -> str:
    text = LABELS.get(ev["type"], ev["type"])
    if ev.get("d") and ev["d"] >= 1:
        text += f" ({ev['d']:.0f}s)"
    if ev.get("t") is not None and ev["type"] != "noisy":
        m, s = divmod(int(ev["t"]), 60)
        text += f" at {m}:{s:02d}"
    return text


def question_counts(proctor: dict | None) -> Counter:
    return Counter(e["type"] for e in (proctor or {}).get("events", []))


def summarise(proctors: list[dict | None], tab_switches: int) -> dict:
    """Overall integrity picture for the report. Never used in scoring."""
    checked = any(p and p.get("status") == "ready" for p in proctors)
    counts = Counter()
    for p in proctors:
        counts += question_counts(p)

    attention = sum(counts[t] for t in ATTENTION)
    browser = sum(counts[t] for t in BROWSER)
    if any(counts[t] for t in HIGH):
        level = "high"
    elif attention >= 4 or counts["reading_pattern"] >= 2 or browser >= 2 or tab_switches >= 2:
        level = "medium"
    elif counts or tab_switches:
        level = "low"
    else:
        level = "none" if checked else "unchecked"
    label, badge = LEVELS[level]

    items = [{"type": t, "label": LABELS[t], "count": counts[t], "serious": t in HIGH}
             for t in LABELS if counts[t]]
    if tab_switches:
        items.append({"type": "tab_switch", "label": "Switched browser tab", "count": tab_switches, "serious": False})
    items.sort(key=lambda i: (not i["serious"], -i["count"]))
    return {"level": level, "label": label, "badge": badge, "checked": checked, "counts": items}
