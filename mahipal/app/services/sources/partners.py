"""Portals and providers that hold candidate data but need a contract, ATS partnership, or have no public API.

They are listed so the admin sees the full landscape and can track access. Until an official API is
obtained, the supported route is: recruiters export profiles/resumes from the portal under their licence
and use Candidates > Bulk Import (each import is tagged with the portal as source).
"""
from .base import SourceConnector


def _partner(key, name, website, description, access_note, category="partner"):
    cls = type(f"{key.title()}Partner", (SourceConnector,), {
        "key": key, "name": name, "category": category, "implemented": False,
        "website": website, "description": description, "access_note": access_note,
    })
    return cls()


PARTNER_SOURCES = [
    _partner("naukri", "Naukri Resdex", "https://recruit.naukri.com/",
             "India's largest resume database (Resdex).",
             "No public API. Enterprise clients can request API/RMS integration through their Naukri account "
             "manager. Meanwhile export resumes from Resdex and bulk-import them."),
    _partner("linkedin", "LinkedIn Recruiter", "https://learn.microsoft.com/en-us/linkedin/talent/",
             "Largest professional network.",
             "Candidate search API is only via LinkedIn Talent Solutions partner programs (Recruiter System "
             "Connect) for approved ATS vendors. Scraping LinkedIn violates its terms. Use Recruiter exports or "
             "the X-Ray connector for public profile links."),
    _partner("indeed", "Indeed Resume", "https://docs.indeed.com/",
             "Large global job board with resume search.",
             "Public resume-search API was discontinued; Indeed APIs now focus on job posting / ATS sync for "
             "partners. Use Indeed Smart Sourcing exports."),
    _partner("dice", "Dice", "https://www.dice.com/hiring",
             "US tech talent marketplace.",
             "No public candidate API; integration through Dice enterprise/ATS partnership. Export profiles "
             "from Dice Talent Search."),
    _partner("foundit", "foundit (Monster India)", "https://recruiter.foundit.in/",
             "Major Indian/APAC job portal.",
             "Resume database access via recruiter subscription; API on enterprise request."),
    _partner("monster", "Monster / CareerBuilder", "https://hiring.monster.com/",
             "US resume databases.",
             "Resume search APIs available to paying enterprise customers/ATS partners."),
    _partner("shine", "Shine.com", "https://recruiter.shine.com/", "Indian job portal (HT Media).",
             "Recruiter database subscription; API on request."),
    _partner("instahyre", "Instahyre", "https://www.instahyre.com/employer/", "Indian tech hiring platform.",
             "Platform access by subscription; ask about ATS integration."),
    _partner("hirist", "Hirist / IIMJobs (Info Edge)", "https://www.hirist.tech/", "Indian tech & management roles.",
             "Recruiter subscription; no public API."),
    _partner("wellfound", "Wellfound (AngelList Talent)", "https://wellfound.com/recruit", "Startup talent.",
             "No public candidate API; use platform search and exports."),
    # Commercial sourcing/data providers with APIs (paid) - good candidates for the next connectors.
    _partner("coresignal", "Coresignal", "https://coresignal.com/", "Employee & job data API (multi-source).",
             "Paid API with self-serve trial. Can be integrated like People Data Labs.", category="provider"),
    _partner("hireez", "hireEZ", "https://hireez.com/", "AI sourcing across 45+ platforms.",
             "Paid platform; open API/ATS integrations on enterprise plans.", category="provider"),
    _partner("seekout", "SeekOut", "https://www.seekout.com/", "AI talent search (tech, diversity, cleared).",
             "Paid platform; API/ATS integrations on enterprise plans.", category="provider"),
    _partner("contactout", "ContactOut", "https://contactout.com/api", "Email/phone enrichment for profiles.",
             "Paid API; use to enrich candidates found via X-Ray/GitHub.", category="provider"),
    _partner("lusha", "Lusha", "https://www.lusha.com/", "Contact enrichment API.",
             "Paid API; enrichment rather than search.", category="provider"),
]
