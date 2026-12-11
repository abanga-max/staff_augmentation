"""The interview invitation email: the default wording, and sending it (only if mail settings are filled in)."""
import smtplib
import ssl
from datetime import datetime
from email.message import EmailMessage

from flask import current_app


def configured() -> bool:
    c = current_app.config
    return bool(c.get("INTERVIEW_MAIL_SERVER") and c.get("INTERVIEW_MAIL_FROM"))


def _deadline(expires_at):
    try:
        return datetime.fromisoformat((expires_at or "").replace("Z", "+00:00")).strftime("%A %d %B").replace(" 0", " ")
    except ValueError:
        return None


def default_message(candidate_name, role_title, link, n_questions, minutes, expires_at, camera, proctoring, signer):
    """Same wording as the first interview agent's invitation, filled in for this candidate."""
    first = (candidate_name or "").strip().split()[0] if (candidate_name or "").strip() else "there"
    devices = "a working microphone and camera" if camera else "a working microphone"
    lines = [
        f"Hi {first},",
        "",
        f"Thank you for your interest in the {role_title} role. As the next step, please complete a short "
        "screening interview using this link:",
        "",
        link,
        "",
        f"- It has {n_questions} questions and takes about {minutes} minutes.",
        f"- Each question appears on screen and you answer out loud, so you'll need {devices}. There's no typing.",
        "- A laptop or desktop with Chrome or Edge, in a quiet place, works best.",
        "- You can listen back to each answer and re-record it before moving on. Once you move to the next "
        "question, you can't go back.",
    ]
    if proctoring:
        lines.append("- The interview runs in full screen. Automated camera checks note things like another person "
                     "or a phone in view; a recruiter reviews these and they don't affect your score.")
    lines += [
        "- Your answers are reviewed by our recruitment team, with AI assistance.",
        "- If you need an accommodation, just reply to this message before starting.",
        "",
    ]
    deadline = _deadline(expires_at)
    lines.append((f"Please complete it by {deadline}. " if deadline else "") +
                 "If you have any questions, just reply to this message.")
    lines += ["", "Best regards,", signer or "[Your name]"]
    return f"Screening interview: {role_title}", "\n".join(lines)


def round_message(candidate_name, role_title, rnd, signer):
    """Invitation to a scheduled round (a live interview with a person)."""
    first = (candidate_name or "").strip().split()[0] if (candidate_name or "").strip() else "there"
    when = rnd.scheduled_at.strftime("%A %d %B at %H:%M").replace(" 0", " ") if rnd.scheduled_at else "[date and time]"
    lines = [
        f"Hi {first},",
        "",
        f"Thank you for your time so far on the {role_title} role. We'd like to invite you to the next round: "
        f"a {rnd.kind_label.lower()}.",
        "",
        f"- When: {when} (about {rnd.duration_minutes or 45} minutes)",
    ]
    if rnd.interviewer:
        lines.append(f"- With: {rnd.interviewer}")
    lines.append(f"- Where: {rnd.meeting_link}" if rnd.meeting_link else "- Where: we'll send the meeting link before the interview.")
    lines += [
        "",
        "If this time doesn't work for you, or you need an accommodation, just reply to this message and we'll "
        "find another time.",
        "",
        "Best regards,",
        signer or "[Your name]",
    ]
    return f"Interview round {rnd.number}: {role_title}", "\n".join(lines)


def send(to, subject, body, reply_to=None):
    """Send one plain-text email with the INTERVIEW_MAIL_* settings. Raises on failure."""
    c = current_app.config
    msg = EmailMessage()
    msg["From"] = c["INTERVIEW_MAIL_FROM"]
    msg["To"] = to
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    port = int(c.get("INTERVIEW_MAIL_PORT") or 587)
    with smtplib.SMTP(c["INTERVIEW_MAIL_SERVER"], port, timeout=20) as s:
        if str(c.get("INTERVIEW_MAIL_TLS", "1")) not in ("0", "false", "False", ""):
            s.starttls(context=ssl.create_default_context())
        if c.get("INTERVIEW_MAIL_USERNAME"):
            s.login(c["INTERVIEW_MAIL_USERNAME"], c.get("INTERVIEW_MAIL_PASSWORD") or "")
        s.send_message(msg)
