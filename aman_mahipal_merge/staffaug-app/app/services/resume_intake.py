"""One place that turns an uploaded resume file into our candidate fields.

    text, fields, notes = read_resume(path)

1. Extract text (PDF, DOCX, DOC, ODT, RTF, TXT, HTML; images have no text layer).
2. Rule-based parsing (always, free, offline).
3. If AI resume reading is on (Admin > AI Matching): an AI pass on the text for better titles, companies,
   experience and summaries; or, for scanned PDFs and photos, on the page images (separate setting).
Contact details (email, phone, links) always come from the local parser, except for scanned resumes, where
only the AI can read them.
"""
from . import ai
from .resume_parser import IMAGE_EXT, extract_text, looks_scanned, page_images, parse_resume
from .skills import normalize_list

# Fields where the AI's reading is preferred over the rules, when the AI found something.
AI_PREFERRED = ("current_title", "current_company", "location", "education", "summary",
                "notice_period", "current_ctc", "expected_ctc")
# total_experience: the rules' figure (stated, or computed from dates against today's date) wins when present.
CONTACT = ("email", "phone", "linkedin_url")


def read_resume(path, settings=None, use_ai=True):
    """Returns (text, fields, notes). `notes` are short messages to show the recruiter."""
    notes = []
    ext = path.rsplit(".", 1)[-1].lower()
    text = extract_text(path)
    fields = parse_resume(text) if text else {}
    scanned = ext in IMAGE_EXT or looks_scanned(text)

    s = settings or (ai.get_settings() if use_ai else None)
    ai_on = bool(use_ai and s and s.ready and s.parse_resumes)
    if scanned:
        if ai_on and s.parse_scanned:
            try:
                images = page_images(path)
                if images:
                    got, _ = ai.parse_resume_ai(s, images=images)
                    fields = _merge(fields, got, take_contacts=True)
                    notes.append(f"Scanned resume read with AI ({s.provider_name}). Please check the details.")
            except ai.AIError as e:
                notes.append(f"Couldn't read the scanned resume with AI: {e}")
            except Exception:
                notes.append("Couldn't open the scanned resume's pages.")
        elif ext in IMAGE_EXT:
            notes.append("This is an image, so there's no text to read. Fill in the details, or turn on "
                         "'Read scanned resumes with AI' in Admin > AI Matching.")
        else:
            notes.append("This resume looks scanned (no text layer), so few details could be read. Fill in the "
                         "rest, or turn on 'Read scanned resumes with AI' in Admin > AI Matching.")
    elif ai_on:
        try:
            got, _ = ai.parse_resume_ai(s, text=text, known_name=fields.get("full_name"))
            fields = _merge(fields, got)
            notes.append(f"Read with AI ({s.provider_name}) and the built-in parser.")
        except ai.AIError as e:
            notes.append(f"AI resume reading failed, used the built-in parser instead: {e}")
    if ext == "doc" and text:
        notes.append("Old .doc format: text was recovered on a best-effort basis; please check the details.")
    return text, fields, notes


def _merge(rules, got, take_contacts=False):
    out = dict(rules)
    for key, val in got.items():
        if val in (None, "", []):
            continue
        if key == "skills":
            out["skills"] = normalize_list(list(val) + list(rules.get("skills", [])))[:40]
        elif key in CONTACT:
            if take_contacts or not out.get(key):
                out[key] = val
        elif key == "full_name":
            if not out.get(key):
                out[key] = val.title() if val.isupper() else val
        elif key in AI_PREFERRED or not out.get(key):
            out[key] = val
    return out
