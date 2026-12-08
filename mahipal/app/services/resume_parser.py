"""Resume reading: text extraction for many file types + rule-based parsing into our candidate fields.

Works without any AI. When AI resume reading is switched on (Admin > AI Matching), resume_intake.py adds an
AI pass on top of this for better titles, companies, summaries and scanned resumes.
"""
import base64
import io
import re
import zipfile
from datetime import date

from .skills import extract_skills, normalize_list

TEXT_EXT = {"pdf", "docx", "doc", "odt", "rtf", "txt", "html", "htm"}
IMAGE_EXT = {"png", "jpg", "jpeg", "webp"}
SUPPORTED_EXT = TEXT_EXT | IMAGE_EXT

EMAIL_RE = re.compile(r"[\w.+-]+@[\w-]+\.[\w.-]+")
PHONE_RE = re.compile(r"(\+?\d[\d\s\-().]{8,}\d)")
LINKEDIN_RE = re.compile(r"(https?://)?([a-z]{2,3}\.)?linkedin\.com/in/[\w\-%]+/?", re.IGNORECASE)
GITHUB_RE = re.compile(r"(https?://)?(www\.)?github\.com/[\w\-]+/?", re.IGNORECASE)
URL_RE = re.compile(r"https?://[^\s,;|)>\]]+", re.IGNORECASE)
EXP_RE = re.compile(
    r"(\d{1,2}(?:\.\d{1,2})?)\s*\+?\s*(?:years|yrs|year|yr)(?:\s*(?:and|&)?\s*\d{1,2}\s*(?:months|mos))?"
    r"(?:\s+(?:of\s+)?(?:total\s+)?(?:[\w-]+\s+){0,3}experience)?",
    re.IGNORECASE,
)

# ------------------------------------------------------------------ text extraction
def _pdf_text(path):
    text = ""
    try:
        from pypdf import PdfReader
        text = "\n".join((p.extract_text() or "") for p in PdfReader(path).pages)
    except Exception:
        text = ""
    if len(text.strip()) < 200:  # some PDFs extract better with PDFium
        try:
            import pypdfium2 as pdfium
            pdf = pdfium.PdfDocument(path)
            alt = "\n".join(pdf[i].get_textpage().get_text_range() for i in range(len(pdf)))
            if len(alt.strip()) > len(text.strip()):
                text = alt
        except Exception:
            pass
    return text


_W_P = re.compile(r"<w:p[ >].*?</w:p>", re.S)
_W_T = re.compile(r"<w:t(?: [^>]*)?>([^<]*)</w:t>")
_W_TAB = re.compile(r"<w:tab/>|<w:br/>")


def _docx_text(path):
    """Reads body, tables, text boxes, headers and footers (python-docx skips the last three)."""
    import html
    out = []
    with zipfile.ZipFile(path) as z:
        names = [n for n in z.namelist() if re.match(r"word/(header\d*|document|footer\d*)\.xml$", n)]
        names.sort(key=lambda n: (0 if "header" in n else 1 if "document" in n else 2, n))
        for name in names:
            xml = z.read(name).decode("utf-8", errors="ignore")
            for para in _W_P.findall(xml):
                para = _W_TAB.sub("<w:t> </w:t>", para)
                line = "".join(_W_T.findall(para))
                if line.strip():
                    out.append(html.unescape(line))
    # Text boxes repeat in fallback blocks; drop consecutive duplicates.
    dedup = [l for i, l in enumerate(out) if i == 0 or l != out[i - 1]]
    return "\n".join(dedup)


def _odt_text(path):
    import html
    with zipfile.ZipFile(path) as z:
        xml = z.read("content.xml").decode("utf-8", errors="ignore")
    xml = re.sub(r"<text:(tab|line-break)/>", " ", xml)
    xml = re.sub(r"</text:(p|h)>", "\n", xml)
    return html.unescape(re.sub(r"<[^>]+>", "", xml))


def _read(path, binary=False):
    if binary:
        with open(path, "rb") as f:
            return f.read()
    with open(path, encoding="utf-8", errors="ignore") as f:
        return f.read()


def _doc_text(path):
    """Old binary .doc: best-effort recovery of readable text runs (no external tools needed)."""
    data = _read(path, binary=True)
    runs = re.findall(rb"(?:[\x20-\x7e\r\n\t]\x00){4,}", data)  # UTF-16LE text
    text = "\n".join(r.decode("utf-16le", errors="ignore") for r in runs)
    if len(text) < 200:
        text = "\n".join(r.decode("latin-1") for r in re.findall(rb"[\x20-\x7e\r\n\t]{6,}", data))
    lines = [l.strip() for l in re.split(r"[\r\n]+", text)]
    return "\n".join(l for l in lines if len(l) > 1 and sum(c.isalpha() for c in l) >= len(l) * 0.5)


def extract_text(path: str) -> str:
    ext = path.rsplit(".", 1)[-1].lower()
    try:
        if ext == "pdf":
            text = _pdf_text(path)
        elif ext == "docx":
            text = _docx_text(path)
        elif ext == "odt":
            text = _odt_text(path)
        elif ext == "doc":
            text = _doc_text(path)
        elif ext == "rtf":
            from striprtf.striprtf import rtf_to_text
            text = rtf_to_text(_read(path))
        elif ext in ("html", "htm"):
            import html
            raw = _read(path)
            raw = re.sub(r"(?is)<(script|style).*?</\1>", " ", raw)
            raw = re.sub(r"(?i)<br\s*/?>|</(p|div|li|h\d|tr)>", "\n", raw)
            text = html.unescape(re.sub(r"<[^>]+>", " ", raw))
        elif ext in IMAGE_EXT:
            text = ""  # images need AI (vision) to read
        else:
            text = _read(path)
    except Exception:  # corrupt files: keep the file, skip parsing
        text = ""
    text = text.replace("\x00", "").replace("​", "")
    text = re.sub(r"[ \t\xa0]+", " ", text)
    text = re.sub(r"\n\s*\n+", "\n", text)
    return text.strip()


def looks_scanned(text: str) -> bool:
    return len((text or "").strip()) < 150


def page_images(path: str, max_pages=3, max_side=1600):
    """Base64 PNG/JPEG images of a scanned PDF's first pages, or of an image resume (for AI vision)."""
    from PIL import Image
    ext = path.rsplit(".", 1)[-1].lower()
    images = []
    if ext == "pdf":
        import pypdfium2 as pdfium
        pdf = pdfium.PdfDocument(path)
        for i in range(min(max_pages, len(pdf))):
            images.append(pdf[i].render(scale=2).to_pil())
    elif ext in IMAGE_EXT:
        images.append(Image.open(path))
    out = []
    for img in images:
        img = img.convert("RGB")
        img.thumbnail((max_side, max_side))
        buf = io.BytesIO()
        img.save(buf, format="JPEG", quality=85)
        out.append(("image/jpeg", base64.b64encode(buf.getvalue()).decode()))
    return out


# ------------------------------------------------------------------ sections
SECTIONS = {
    "summary": ["summary", "professional summary", "profile", "profile summary", "career summary", "objective",
                "career objective", "about me", "about", "professional profile", "executive summary", "overview"],
    "experience": ["experience", "work experience", "professional experience", "employment history",
                   "work history", "career history", "employment", "professional background", "relevant experience",
                   "experience summary", "organizational experience", "internships", "internship"],
    "education": ["education", "educational qualification", "educational qualifications", "academic qualification",
                  "academic qualifications", "qualifications", "academics", "academic background",
                  "education and training", "educational background"],
    "skills": ["skills", "technical skills", "key skills", "core skills", "core competencies", "skill set", "skillset",
               "technologies", "technical expertise", "it skills", "areas of expertise", "tools", "tech stack",
               "competencies", "expertise"],
    "projects": ["projects", "key projects", "academic projects", "project details", "personal projects"],
    "certifications": ["certifications", "certificates", "certification", "licenses", "courses", "trainings", "training"],
    "personal": ["personal details", "personal information", "personal profile", "personal data"],
    "other": ["achievements", "awards", "languages", "hobbies", "interests", "declaration", "references",
              "extra curricular activities", "activities", "publications", "strengths"],
}
_HEADING = {alias: sec for sec, aliases in SECTIONS.items() for alias in aliases}


def _heading_of(line):
    clean = re.sub(r"[^a-z& ]", "", line.lower()).replace("&", "and").strip()
    if not clean or len(line) > 45:
        return None
    return _HEADING.get(clean) or _HEADING.get(re.sub(r"\s+", " ", clean))


def split_sections(text):
    sections, current = {"top": []}, "top"
    for line in text.splitlines():
        line = line.strip()
        if not line:
            continue
        sec = _heading_of(line.rstrip(":"))
        if sec:
            current = sec
            sections.setdefault(current, [])
            continue
        sections.setdefault(current, []).append(line)
    return {k: v for k, v in sections.items() if v}


# ------------------------------------------------------------------ field helpers
TITLE_WORDS = ("developer", "engineer", "manager", "analyst", "consultant", "designer", "lead", "architect",
               "specialist", "executive", "intern", "trainee", "administrator", "admin", "recruiter", "tester",
               "scientist", "officer", "associate", "director", "head", "accountant", "programmer", "coordinator",
               "representative", "advisor", "supervisor", "technician", "strategist", "writer", "marketer",
               "partner", "president", "founder", "owner", "assistant", "fresher", "graduate", "teacher", "nurse",
               "sre", "devops", "qa", "hr", "talent acquisition", "business development", "sales")
COMPANY_HINTS = ("pvt", "private limited", "ltd", "limited", "inc", "llc", "llp", "corp", "corporation",
                 "technologies", "technology", "solutions", "systems", "services", "consulting", "consultancy",
                 "infotech", "software", "labs", "bank", "group", "industries", "enterprises", "global",
                 "international", "tech", "digital", "networks", "analytics", "university", "hospital")
CITIES = ["Bengaluru", "Bangalore", "Hyderabad", "Chennai", "Mumbai", "Navi Mumbai", "Pune", "Delhi", "New Delhi",
          "Gurugram", "Gurgaon", "Noida", "Greater Noida", "Kolkata", "Ahmedabad", "Kochi", "Cochin",
          "Thiruvananthapuram", "Trivandrum", "Coimbatore", "Jaipur", "Indore", "Chandigarh", "Mohali", "Lucknow",
          "Nagpur", "Bhubaneswar", "Visakhapatnam", "Vizag", "Mysuru", "Mysore", "Mangaluru", "Mangalore", "Vadodara",
          "Surat", "Bhopal", "Patna", "Ranchi", "Guwahati", "Dehradun", "Nashik", "Madurai", "Vijayawada",
          "Thane", "Faridabad", "Ghaziabad", "Hubli", "Belgaum", "Goa",
          "Remote", "London", "New York", "San Francisco", "Seattle", "Austin", "Boston", "Chicago", "Toronto",
          "Dubai", "Abu Dhabi", "Singapore", "Sydney", "Melbourne", "Berlin", "Amsterdam", "Dublin", "Riyadh",
          "Doha", "Kuala Lumpur", "Tokyo", "Paris"]
_CITY_RE = re.compile(r"\b(" + "|".join(re.escape(c) for c in sorted(CITIES, key=len, reverse=True)) + r")\b", re.I)
DEGREES = [
    (5, r"\b(ph\.?\s?d|doctorate)\b"),
    (4, r"\b(m\.?\s?tech|m\.?\s?e\b|mba|pgdm|mca|m\.?\s?sc|m\.?\s?com|m\.?\s?a\b|ms\b|master'?s?|post\s?graduat\w*|pg diploma|llm)\b"),
    (3, r"\b(b\.?\s?tech|b\.?\s?e\b|bca|b\.?\s?sc|b\.?\s?com|bba|b\.?\s?a\b|bachelor'?s?|graduat\w*|llb|mbbs|b\.?\s?pharm|ca\b|cs\b)\b"),
    (2, r"\b(diploma|polytechnic|iti)\b"),
    (1, r"\b(12th|hsc|intermediate|higher secondary|10th|ssc|matriculation)\b"),
]
MONTHS = {m: i + 1 for i, m in enumerate(["jan", "feb", "mar", "apr", "may", "jun", "jul", "aug", "sep", "oct", "nov", "dec"])}
_DATE = r"(?:(?:jan|feb|mar|apr|may|jun|jul|aug|sep|sept|oct|nov|dec)[a-z]*\.?[\s,'’-]*\d{2,4}|\d{1,2}[/.-]\d{2,4}|\d{4})"
_RANGE_RE = re.compile(rf"({_DATE})\s*(?:-|–|—|to|till|until)\s*(present|current|till date|to date|now|date|ongoing|{_DATE})",
                       re.IGNORECASE)


def _label(text, *labels, max_len=60):
    pat = r"(?:^|\n|\|)\s*(?:" + "|".join(labels) + r")\s*[:\-–]\s*([^\n|]{1," + str(max_len) + r"})"
    m = re.search(pat, text, re.IGNORECASE)
    return m.group(1).strip(" .,;") if m else None


def _parse_date(s, end=False):
    s = s.lower().strip()
    if s in ("present", "current", "till date", "to date", "now", "date", "ongoing"):
        t = date.today()
        return t.year * 12 + t.month
    m = re.match(r"([a-z]+)\.?[\s,'’-]*(\d{2,4})", s)
    if m and m.group(1)[:3] in MONTHS:
        y = int(m.group(2))
        y = y + 2000 if y < 100 and y < 50 else y + 1900 if y < 100 else y
        return y * 12 + MONTHS[m.group(1)[:3]]
    m = re.match(r"(\d{1,2})[/.-](\d{2,4})", s)
    if m:
        y = int(m.group(2))
        y = y + 2000 if y < 100 else y
        return y * 12 + max(1, min(12, int(m.group(1))))
    m = re.match(r"(\d{4})", s)
    if m:
        return int(m.group(1)) * 12 + (12 if end else 1)
    return None


def experience_from_dates(lines):
    """Total years from date ranges in the work-experience section (overlaps counted once)."""
    spans = []
    for line in lines:
        for a, b in _RANGE_RE.findall(line):
            start, stop = _parse_date(a), _parse_date(b, end=True)
            if start and stop and 1970 * 12 < start <= stop and stop - start < 50 * 12:
                spans.append((start, stop + 1))  # end month counts: Jan-Dec is 12 months
    if not spans:
        return None
    spans.sort()
    total, (cs, ce) = 0, spans[0]
    for s, e in spans[1:]:
        if s <= ce:
            ce = max(ce, e)
        else:
            total += ce - cs
            cs, ce = s, e
    total += ce - cs
    return round(total / 12, 1) if total > 0 else None


def _is_title(line):
    low = line.lower()
    return (len(line) <= 70 and any(re.search(rf"\b{re.escape(w)}\b", low) for w in TITLE_WORDS)
            and not EMAIL_RE.search(line) and sum(c.isdigit() for c in line) < 4)


def _is_company(line):
    low = line.lower()
    return len(line) <= 80 and any(re.search(rf"\b{re.escape(w)}\b", low) for w in COMPANY_HINTS)


def _strip_dates(line):
    return re.sub(r"\s{2,}", " ", _RANGE_RE.sub("", line)).strip(" |,-–—()")


def _title_company(sections):
    """Most recent role: from the first entry in the experience section, else the line under the name."""
    exp = sections.get("experience", [])
    for i, raw in enumerate(exp[:12]):
        line = _strip_dates(raw)
        m = re.match(r"(.{3,70}?)\s+(?:at|@)\s+(.{2,80})$", line, re.I)
        if m and _is_title(m.group(1)):
            return m.group(1).strip(), m.group(2).strip()
        parts = [p.strip() for p in re.split(r"\s[|•·,–—-]\s|\s{2,}", line) if p.strip()]
        if len(parts) >= 2:
            t = next((p for p in parts if _is_title(p)), None)
            c = next((p for p in parts if p != t and (_is_company(p) or not _is_title(p))), None)
            if t and c:
                return t, c
        if _is_title(line):
            nearby = [_strip_dates(x) for x in exp[max(0, i - 1):i + 3] if x != raw]
            company = next((n for n in nearby if n and _is_company(n)), None) or \
                next((n for n in nearby if n and not _is_title(n) and len(n) < 60 and not _RANGE_RE.search(n)), None)
            return line, company
        if _is_company(line):
            nearby = [_strip_dates(x) for x in exp[i + 1:i + 3]]
            title = next((n for n in nearby if _is_title(n)), None)
            if title:
                return title, line
    for line in sections.get("top", [])[1:8]:
        if _is_title(line) and not _CITY_RE.fullmatch(line):
            line = re.split(r"\s[|•·]\s", line)[0]
            m = re.match(r"(.{3,70}?)\s+(?:at|@)\s+(.{2,80})$", line, re.I)
            return (m.group(1), m.group(2)) if m else (line, None)
    return None, None


def _guess_name(text, sections):
    if v := _label(text, "name", "full name", "candidate name", max_len=50):
        return v.title() if v.isupper() else v
    lines = sections.get("top", []) or text.splitlines()
    for line in lines[:10]:
        line = line.strip(" |•")
        if not line or EMAIL_RE.search(line) or URL_RE.search(line) or sum(c.isdigit() for c in line) > 0:
            continue
        line = re.split(r"\s[|•·]\s|,\s", line)[0].strip()
        words = line.replace(".", ". ").split()
        if 2 <= len(words) <= 4 and all(w[:1].isalpha() for w in words) and \
                all(w[:1].isupper() or len(w) <= 2 for w in words) and not _is_title(line) and \
                line.lower() not in ("curriculum vitae", "resume", "profile summary", "bio data", "biodata") and \
                not _heading_of(line):
            return line.title() if line.isupper() else line
    return None


def _education(sections, text):
    lines = sections.get("education") or text.splitlines()
    best = None
    for line in lines[:40]:
        for rank, pat in DEGREES:
            if re.search(pat, line, re.I):
                if not best or rank > best[0]:
                    best = (rank, line)
                break
    return best[1][:250].strip(" |•-") if best else None


def _location(text, sections):
    v = _label(text, "location", "current location", "address", "city", "based in", "residence", max_len=80)
    if v:
        m = _CITY_RE.search(v)
        return m.group(1).title() if m else v[:80]
    for line in sections.get("top", [])[:12] + sections.get("personal", [])[:10]:
        if EMAIL_RE.search(line) and not _CITY_RE.search(EMAIL_RE.sub("", line)):
            continue
        m = _CITY_RE.search(EMAIL_RE.sub("", URL_RE.sub("", line)))
        if m:
            city = m.group(1)
            return {"bangalore": "Bengaluru", "gurgaon": "Gurugram"}.get(city.lower(), city.title())
    return None


_NOT_SKILL_LINE = re.compile(
    r"\s*(notice|current ctc|expected ctc|ctc|e?ctc|salary|location|current location|address|phone|mobile|"
    r"email|e-mail|dob|date of birth|nationality|gender|marital|passport|languages known|availability|"
    r"total experience|experience)\b\s*[:\-–]", re.IGNORECASE)


def _skills(text, sections):
    found = extract_skills(text)
    extra = []
    for line in sections.get("skills", [])[:30]:
        if _NOT_SKILL_LINE.match(line):  # e.g. "Notice Period: 60 days" right after the skills list
            continue
        line = re.sub(r"^[^:]{1,30}:\s*", "", line)  # "Languages: Python, Java" -> "Python, Java"
        for tok in re.split(r"[,;|•·/]|\s-\s|\t", line):
            tok = tok.strip(" .-*•●▪◦•")
            if 2 <= len(tok) <= 30 and len(tok.split()) <= 4 and not re.search(r"[.!?]$|\d{4}", tok) \
                    and not re.search(r"\b\d+\s*(days?|months?|years?|yrs|lpa|lakhs?|k)\b", tok, re.I):
                extra.append(tok)
    return normalize_list(found + extra)[:40]


def _summary(sections):
    lines = sections.get("summary")
    if not lines:
        return None
    text = " ".join(l.strip("•-* ") for l in lines[:8])
    return text[:700].strip() or None


def parse_resume(text: str) -> dict:
    """Rule-based extraction into our candidate fields. Missing fields are simply left out."""
    text = text or ""
    sections = split_sections(text)
    data = {"skills": _skills(text, sections)}
    if m := EMAIL_RE.search(text):
        data["email"] = m.group(0).rstrip(".").lower()
    for m in PHONE_RE.finditer(text):
        digits = re.sub(r"\D", "", m.group(0))
        if 10 <= len(digits) <= 13 and not _RANGE_RE.search(m.group(0)):  # skip "2019 - 2023"-style dates
            data["phone"] = m.group(0).strip()
            break
    if m := LINKEDIN_RE.search(text):
        url = m.group(0)
        data["linkedin_url"] = url if url.startswith("http") else "https://" + url
    if m := GITHUB_RE.search(text):
        url = m.group(0)
        data["profile_url"] = url if url.startswith("http") else "https://" + url
    else:
        other = [u for u in URL_RE.findall(text) if "linkedin.com" not in u.lower()]
        if other:
            data["profile_url"] = other[0].rstrip(".")

    # Experience: explicit statement first, else computed from work-history dates.
    years = [float(m.group(1)) for m in EXP_RE.finditer(text) if "experience" in m.group(0).lower()]
    if not years:
        years = [float(m.group(1)) for m in EXP_RE.finditer(" ".join(sections.get("summary", [])) or text[:1500])]
    years = [y for y in years if 0 < y < 45]
    if years:
        data["total_experience"] = max(years)
    elif sections.get("experience"):
        if (calc := experience_from_dates(sections["experience"])) is not None:
            data["total_experience"] = calc

    if name := _guess_name(text, sections):
        data["full_name"] = name
    title, company = _title_company(sections)
    if company:  # "Infosys Limited, Pune" -> "Infosys Limited"
        company = re.sub(r",?\s*\(?\b(" + _CITY_RE.pattern[3:-3] + r")\b\)?\s*$", "", company, flags=re.I).strip(" ,")
    if title:
        data["current_title"] = title[:150]
    if company:
        data["current_company"] = company[:150]
    if loc := _location(text, sections):
        data["location"] = loc
    if edu := _education(sections, text):
        data["education"] = edu
    if summ := _summary(sections):
        data["summary"] = summ
    if notice := _label(text, "notice period", "notice", "availability", "available to join", max_len=30):
        data["notice_period"] = notice[:50]
    elif re.search(r"\bimmediate(ly)?\s+(joiner|available|joining)\b", text, re.I):
        data["notice_period"] = "Immediate"
    if ctc := _label(text, "current ctc", "present ctc", "ctc", "current salary", max_len=25):
        data["current_ctc"] = ctc[:50]
    if ectc := _label(text, "expected ctc", "expected salary", "ectc", max_len=25):
        data["expected_ctc"] = ectc[:50]
    return data
