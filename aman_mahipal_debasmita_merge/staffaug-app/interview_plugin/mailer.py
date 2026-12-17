"""The interview invitation email: the default wording, and sending it (only if mail settings are filled in)."""
import smtplib
import ssl
from datetime import datetime, timedelta, timezone
from email.message import EmailMessage
from zoneinfo import ZoneInfo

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


def _tz():
    """The time zone round times are entered in (INTERVIEW_TIMEZONE, default Toronto). None = unknown."""
    try:
        return ZoneInfo(current_app.config.get("INTERVIEW_TIMEZONE") or "America/Toronto")
    except Exception:
        return None


def round_when(rnd):
    """'Tuesday 16 December at 14:00 EST' for the email."""
    if not rnd.scheduled_at:
        return "[date and time]"
    tz = _tz()
    dt = rnd.scheduled_at.replace(tzinfo=tz) if tz else rnd.scheduled_at
    text = dt.strftime("%A %d %B at %H:%M").replace(" 0", " ")
    return f"{text} {dt.strftime('%Z')}" if tz else text


def _ics_text(value):
    return (value or "").replace("\\", "\\\\").replace(";", "\\;").replace(",", "\\,").replace("\n", "\\n")


def _ics_fold(line):
    """Calendar lines can be at most 75 bytes; longer ones continue on the next line after a space."""
    out, chunk = [], ""
    for ch in line:
        if len((chunk + ch).encode("utf-8")) > (75 if not out else 74):
            out.append(chunk)
            chunk = ""
        chunk += ch
    out.append(chunk)
    return "\r\n ".join(out)


def round_ics(rnd, role_title, candidate_name=None):
    """An "Add to calendar" file (.ics) for a scheduled round. Opening it adds the event to Outlook, Google
    or Apple Calendar. The UID stays the same for the round, so a newer file updates the event instead of
    adding a second one. Internal notes are never included."""
    tz = _tz()
    start = rnd.scheduled_at
    end = start + timedelta(minutes=rnd.duration_minutes or 45)
    if tz:   # store as UTC so every calendar shows it in its own local time
        fmt = lambda d: d.replace(tzinfo=tz).astimezone(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    else:    # unknown zone: "floating" time, shown as the same clock time everywhere
        fmt = lambda d: d.strftime("%Y%m%dT%H%M%S")
    details = [f"Round {rnd.number}: {rnd.kind_label} for the {role_title} role."]
    if candidate_name:
        details.append(f"Candidate: {candidate_name}")
    if rnd.interviewer:
        details.append(f"With: {rnd.interviewer}")
    if rnd.meeting_link:
        details.append(f"Join: {rnd.meeting_link}")
    seq = int(((rnd.updated_at or rnd.created_at or start) - (rnd.created_at or start)).total_seconds()) if rnd.created_at else 0
    lines = [
        "BEGIN:VCALENDAR", "VERSION:2.0", "PRODID:-//Staff Augmentation//Interview rounds//EN",
        "CALSCALE:GREGORIAN", "METHOD:PUBLISH", "BEGIN:VEVENT",
        f"UID:interview-round-{rnd.id}@staff-augmentation",
        "DTSTAMP:" + datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ"),
        f"SEQUENCE:{max(seq, 0)}",
        "DTSTART:" + fmt(start), "DTEND:" + fmt(end),
        "SUMMARY:" + _ics_text(f"{rnd.kind_label}: {role_title}"),
        "DESCRIPTION:" + _ics_text("\n".join(details)),
    ]
    if rnd.meeting_link:
        lines += ["LOCATION:" + _ics_text(rnd.meeting_link), "URL:" + rnd.meeting_link]
    lines += ["STATUS:" + ("CANCELLED" if rnd.status == "cancelled" else "CONFIRMED"),
              "BEGIN:VALARM", "ACTION:DISPLAY", "DESCRIPTION:Interview reminder", "TRIGGER:-PT15M", "END:VALARM",
              "END:VEVENT", "END:VCALENDAR"]
    return "\r\n".join(_ics_fold(l) for l in lines) + "\r\n"


def round_message(candidate_name, role_title, rnd, signer):
    """Invitation to a scheduled round (a live interview with a person)."""
    first = (candidate_name or "").strip().split()[0] if (candidate_name or "").strip() else "there"
    when = round_when(rnd)
    lines = [
        f"Hi {first},",
        "",
        f"Thank you for your time so far on the {role_title} role. We'd like to invite you to the next round: "
        f"a {rnd.kind_label.lower()}.",
        "",
        f"- When: {when}, about {rnd.duration_minutes or 45} minutes",
    ]
    if rnd.interviewer:
        lines.append(f"- With: {rnd.interviewer}")
    lines.append(f"- Where: {rnd.meeting_link}" if rnd.meeting_link else "- Where: we'll send the meeting link before the interview.")
    lines += [
        "",
        "The calendar file attached to this email adds the interview to your calendar.",
        "",
        "If this time doesn't work for you, or you need an accommodation, just reply to this message and we'll "
        "find another time.",
        "",
        "Best regards,",
        signer or "[Your name]",
    ]
    return f"Interview round {rnd.number}: {role_title}", "\n".join(lines)


def send(to, subject, body, reply_to=None, attachments=()):
    """Send one plain-text email with the INTERVIEW_MAIL_* settings. Raises on failure.
    attachments: (filename, text, maintype, subtype) tuples, e.g. a calendar file."""
    c = current_app.config
    msg = EmailMessage()
    msg["From"] = c["INTERVIEW_MAIL_FROM"]
    msg["To"] = to
    msg["Subject"] = subject
    if reply_to:
        msg["Reply-To"] = reply_to
    msg.set_content(body)
    for filename, data, maintype, subtype in attachments:
        msg.add_attachment(data.encode("utf-8"), maintype=maintype, subtype=subtype, filename=filename)
    port = int(c.get("INTERVIEW_MAIL_PORT") or 587)
    with smtplib.SMTP(c["INTERVIEW_MAIL_SERVER"], port, timeout=20) as s:
        # A missing or empty INTERVIEW_MAIL_TLS means "on": only an explicit 0/false turns it off.
        if str(c.get("INTERVIEW_MAIL_TLS") or "1").strip().lower() not in ("0", "false", "no", "off"):
            s.starttls(context=ssl.create_default_context())
        if c.get("INTERVIEW_MAIL_USERNAME"):
            s.login(c["INTERVIEW_MAIL_USERNAME"], c.get("INTERVIEW_MAIL_PASSWORD") or "")
        s.send_message(msg)
