"""Job portals a JD can be posted to, and helpers to prepare the post.

Automatic posting through an API is only offered by the big portals (Naukri, LinkedIn, Indeed) to paying
enterprise clients or certified ATS partners. So the app does the practical version: it prepares the job
text, opens each portal's employer page in one click, and tracks where the job is live. The public careers
page (/careers) is free, and Google for Jobs reads it through schema.org JobPosting data.
"""
from datetime import timedelta
from urllib.parse import quote

# key, name, employer URL, region, cost, note
PORTALS = [
    {"key": "naukri", "name": "Naukri.com", "url": "https://recruit.naukri.com/", "region": "India",
     "cost": "Paid (job posting credits)", "note": "Largest Indian portal. API posting only for enterprise clients."},
    {"key": "linkedin", "name": "LinkedIn Jobs", "url": "https://www.linkedin.com/talent/post-a-job",
     "region": "Global", "cost": "Free basic post, paid promotion",
     "note": "Job posting API only for approved ATS partners. Also share the careers link on your company page."},
    {"key": "indeed", "name": "Indeed", "url": "https://employers.indeed.com/", "region": "Global",
     "cost": "Free basic post, paid sponsorship", "note": "API posting only through Indeed ATS partners."},
    {"key": "foundit", "name": "foundit (Monster)", "url": "https://recruiter.foundit.in/", "region": "India / APAC",
     "cost": "Paid", "note": ""},
    {"key": "shine", "name": "Shine.com", "url": "https://recruiter.shine.com/", "region": "India",
     "cost": "Free trial, paid plans", "note": ""},
    {"key": "apna", "name": "apna", "url": "https://employer.apna.co/", "region": "India",
     "cost": "Free basic post", "note": "Good for entry-level, sales, support and blue/grey-collar roles."},
    {"key": "instahyre", "name": "Instahyre", "url": "https://www.instahyre.com/employer/", "region": "India",
     "cost": "Paid", "note": "Tech roles."},
    {"key": "cutshort", "name": "Cutshort", "url": "https://cutshort.io/", "region": "India",
     "cost": "Free basic post", "note": "Tech and startup roles."},
    {"key": "hirist", "name": "Hirist / IIMJobs", "url": "https://www.hirist.tech/", "region": "India",
     "cost": "Paid", "note": "Tech (Hirist) and management (IIMJobs) roles."},
    {"key": "wellfound", "name": "Wellfound", "url": "https://wellfound.com/recruit", "region": "Global",
     "cost": "Free basic post", "note": "Startup roles."},
    {"key": "dice", "name": "Dice", "url": "https://www.dice.com/hiring", "region": "USA", "cost": "Paid",
     "note": "US tech roles."},
    {"key": "glassdoor", "name": "Glassdoor", "url": "https://www.glassdoor.com/employers/", "region": "Global",
     "cost": "Via Indeed", "note": "Jobs posted on Indeed can also appear on Glassdoor."},
]
PORTAL_MAP = {p["key"]: p for p in PORTALS}

# Free channels that list your jobs automatically once they know your careers page / feed (set up once).
AUTO_CHANNELS = [
    {"name": "Google for Jobs", "url": "https://search.google.com/search-console",
     "how": "Add your site in Google Search Console and submit the sitemap link below. Job pages already carry "
            "Google's JobPosting data, so new jobs appear in Google job search automatically."},
    {"name": "Jooble", "url": "https://jooble.org/", "how": "Job aggregator that accepts XML job feeds. Send them your feed link."},
    {"name": "Careerjet", "url": "https://www.careerjet.co.in/", "how": "Job search engine that accepts XML job feeds. Send them your feed link."},
    {"name": "Talent.com", "url": "https://www.talent.com/", "how": "Job search engine that accepts XML job feeds. Send them your feed link."},
    {"name": "Adzuna", "url": "https://www.adzuna.in/", "how": "Job search engine that accepts XML job feeds. Send them your feed link."},
]

EMPLOYMENT_TYPES = {"Full-time": "FULL_TIME", "Part-time": "PART_TIME", "Contract": "CONTRACTOR",
                    "Contract-to-hire": "CONTRACTOR", "Internship": "INTERN"}


def experience_text(job):
    lo, hi = job.min_experience, job.max_experience
    if lo is None and hi is None:
        return None
    if hi is None:
        return f"{lo:g}+ years"
    return f"{(lo or 0):g}-{hi:g} years"


def job_post_text(job, apply_url=None):
    """Plain-text job ad, ready to paste into any portal."""
    lines = [job.title + (f" | {job.company_name}" if job.company_name else ""), ""]
    facts = [("Company", job.company_name), ("Location", job.location), ("Experience", experience_text(job)),
             ("Employment type", job.employment_type), ("Department", job.department)]
    lines += [f"{k}: {v}" for k, v in facts if v]
    if job.required_skills:
        lines.append(f"Key skills: {job.required_skills}")
    if job.preferred_skills:
        lines.append(f"Good to have: {job.preferred_skills}")
    lines += ["", "Job description:", job.description.strip()]
    if apply_url:
        lines += ["", f"Apply here: {apply_url}"]
    return "\n".join(lines)


def share_links(job, url):
    text = f"We're hiring: {job.title}" + (f" at {job.company_name}" if job.company_name else "") + \
           (f" ({job.location})" if job.location else "")
    u, t = quote(url, safe=""), quote(text, safe="")
    return [
        {"name": "LinkedIn post", "icon": "linkedin", "url": f"https://www.linkedin.com/sharing/share-offsite/?url={u}"},
        {"name": "WhatsApp", "icon": "whatsapp", "url": f"https://wa.me/?text={t}%20{u}"},
        {"name": "X (Twitter)", "icon": "twitter-x", "url": f"https://twitter.com/intent/tweet?text={t}&url={u}"},
        {"name": "Facebook", "icon": "facebook", "url": f"https://www.facebook.com/sharer/sharer.php?u={u}"},
        {"name": "Email", "icon": "envelope", "url": f"mailto:?subject={t}&body={t}%0A%0A{u}"},
    ]


def job_posting_jsonld(job, url):
    """schema.org JobPosting data so Google for Jobs can list the careers page."""
    posted = job.published_at or job.created_at
    data = {
        "@context": "https://schema.org/",
        "@type": "JobPosting",
        "title": job.title,
        "description": job.description.replace("\n", "<br>"),
        "datePosted": posted.date().isoformat(),
        "validThrough": (posted + timedelta(days=60)).isoformat(),
        "hiringOrganization": {"@type": "Organization", "name": job.company_name or "Confidential"},
        "directApply": True,
        "url": url,
        "identifier": {"@type": "PropertyValue", "name": job.company_name or "Careers", "value": str(job.id)},
    }
    if job.employment_type in EMPLOYMENT_TYPES:
        data["employmentType"] = EMPLOYMENT_TYPES[job.employment_type]
    loc = (job.location or "").strip()
    if loc and "remote" in loc.lower():
        data["jobLocationType"] = "TELECOMMUTE"
    elif loc:
        data["jobLocation"] = {"@type": "Place", "address": {"@type": "PostalAddress", "addressLocality": loc}}
    if job.min_experience:
        data["experienceRequirements"] = {"@type": "OccupationalExperienceRequirements",
                                          "monthsOfExperience": int(job.min_experience * 12)}
    if job.required_skills:
        data["skills"] = job.required_skills
    return data
