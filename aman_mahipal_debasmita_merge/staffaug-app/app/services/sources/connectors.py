"""Live connectors. Each returns normalised candidate dicts; scoring happens centrally."""
import re

import requests

from ..skills import extract_skills, normalize_list
from .base import SearchQuery, SourceConnector

TIMEOUT = 20
UA = "AI-Staff-Augmentation/1.0"

GITHUB_LANGS = {
    "python": "Python", "java": "Java", "javascript": "JavaScript", "typescript": "TypeScript",
    "golang": "Go", "c++": "C++", "c#": "C#", "ruby": "Ruby", "php": "PHP", "kotlin": "Kotlin",
    "swift": "Swift", "rust": "Rust", "scala": "Scala", "dart": "Dart", "r programming": "R",
}


def _remote(loc):
    return not loc or any(w in loc.lower() for w in ("remote", "anywhere"))


class GitHubSource(SourceConnector):
    key = "github"
    name = "GitHub"
    category = "api"
    requires_api_key = False
    default_enabled = True
    website = "https://docs.github.com/en/rest/search/search#search-users"
    description = "Public developer profiles searched by language and location. Free; works without a key."
    access_note = ("Optional personal access token (no scopes needed) raises the rate limit from 10 to 30 "
                   "searches/min. Only public profile data is used.")

    def search(self, q: SearchQuery, cfg, limit):
        headers = {"Accept": "application/vnd.github+json", "User-Agent": UA}
        if cfg.api_key:
            headers["Authorization"] = f"Bearer {cfg.api_key}"
        lang = next((GITHUB_LANGS[s.lower()] for s in q.skills if s.lower() in GITHUB_LANGS), None)
        terms = ["type:user", "repos:>3"]
        if lang:
            terms.append(f'language:"{lang}"')
        else:
            kw = q.skills[0] if q.skills else q.title.split()[0]
            terms.append(f'"{kw}" in:bio')
        if not _remote(q.location):
            terms.append(f'location:"{q.location.split(",")[0].strip()}"')
        r = requests.get("https://api.github.com/search/users", headers=headers, timeout=TIMEOUT,
                         params={"q": " ".join(terms), "per_page": limit, "sort": "followers"})
        r.raise_for_status()
        out = []
        for item in r.json().get("items", [])[:limit]:
            d = requests.get(item["url"], headers=headers, timeout=TIMEOUT)
            if d.status_code != 200:
                continue
            u = d.json()
            bio = u.get("bio") or ""
            skills = normalize_list(([lang] if lang else []) + extract_skills(bio))
            out.append({
                "external_id": str(u["id"]),
                "full_name": u.get("name") or u["login"],
                "email": u.get("email"),
                "location": u.get("location"),
                "current_company": (u.get("company") or "").lstrip("@") or None,
                "current_title": bio[:150] or None,
                "summary": f"{bio}\nPublic repos: {u.get('public_repos')}, followers: {u.get('followers')}".strip(),
                "profile_url": u.get("html_url"),
                "skills": ", ".join(skills) if skills else lang,
            })
        return out


class PeopleDataLabsSource(SourceConnector):
    key = "pdl"
    name = "People Data Labs"
    category = "api"
    website = "https://www.peopledatalabs.com/"
    description = "Large B2B person dataset with titles, skills, experience, location and LinkedIn URLs."
    access_note = "Self-serve API key (free tier ~100 records/month; paid for more). Contact data on paid plans."

    def search(self, q: SearchQuery, cfg, limit):
        must = []
        if q.skills:
            must.append({"terms": {"skills": [s.lower() for s in q.skills[:6]]}})
        if q.title:
            must.append({"match": {"job_title": q.title}})
        if not _remote(q.location):
            must.append({"match": {"location_name": q.location}})
        if q.min_exp is not None:
            must.append({"range": {"inferred_years_experience": {"gte": q.min_exp}}})
        r = requests.post("https://api.peopledatalabs.com/v5/person/search", timeout=TIMEOUT,
                          headers={"X-Api-Key": cfg.api_key, "Content-Type": "application/json"},
                          json={"query": {"bool": {"must": must}}, "size": limit})
        if r.status_code == 404:  # PDL returns 404 for "no records found"
            return []
        r.raise_for_status()
        out = []
        for p in r.json().get("data", []):
            # On free plans PDL returns true/false instead of the actual emails/phones, so accept lists only.
            personal = p.get("personal_emails") if isinstance(p.get("personal_emails"), list) else []
            phones = p.get("phone_numbers") if isinstance(p.get("phone_numbers"), list) else []
            email = next((e for e in [p.get("work_email"), *personal] if isinstance(e, str)), None)
            phone = next((x for x in phones if isinstance(x, str)), None)
            li = p.get("linkedin_url")
            out.append({
                "external_id": str(p.get("id")),
                "full_name": (p.get("full_name") or "Unknown").title(),
                "email": email, "phone": phone,
                "location": p.get("location_name"),
                "current_title": (p.get("job_title") or "").title() or None,
                "current_company": (p.get("job_company_name") or "").title() or None,
                "total_experience": p.get("inferred_years_experience"),
                "skills": ", ".join(normalize_list(p.get("skills") or [])[:30]),
                "linkedin_url": ("https://" + li) if li and not li.startswith("http") else li,
                "summary": p.get("summary"),
            })
        return out


class ApolloSource(SourceConnector):
    key = "apollo"
    name = "Apollo.io"
    category = "api"
    website = "https://docs.apollo.io/"
    description = "People search by title, location and keywords; strong for IT/sales profiles."
    access_note = ("Requires an Apollo plan with API access (master API key). Search returns profiles; "
                   "emails/phones need separate enrichment credits.")
    settings_hint = '{"endpoint": "https://api.apollo.io/api/v1/mixed_people/search"} if Apollo changes the URL'

    def search(self, q: SearchQuery, cfg, limit):
        url = cfg.settings_dict.get("endpoint", "https://api.apollo.io/api/v1/mixed_people/search")
        body = {"page": 1, "per_page": limit, "person_titles": [q.title]}
        if q.skills:
            body["q_keywords"] = " ".join(q.skills[:3])
        if not _remote(q.location):
            body["person_locations"] = [q.location]
        r = requests.post(url, json=body, timeout=TIMEOUT,
                          headers={"X-Api-Key": cfg.api_key, "Content-Type": "application/json",
                                   "Cache-Control": "no-cache"})
        r.raise_for_status()
        data = r.json()
        out = []
        for p in (data.get("people") or []) + (data.get("contacts") or []):
            org = p.get("organization") or {}
            loc = ", ".join(x for x in [p.get("city"), p.get("state"), p.get("country")] if x)
            text = " ".join(filter(None, [p.get("title"), p.get("headline")]))
            out.append({
                "external_id": str(p.get("id")),
                "full_name": p.get("name") or f"{p.get('first_name', '')} {p.get('last_name', '')}".strip(),
                "email": p.get("email") if p.get("email") and "not_unlocked" not in p.get("email") else None,
                "location": loc or None,
                "current_title": p.get("title"),
                "current_company": org.get("name"),
                "linkedin_url": p.get("linkedin_url"),
                "summary": p.get("headline"),
                "skills": ", ".join(extract_skills(text + " " + " ".join(q.skills))),
            })
        return out


class SerpApiXraySource(SourceConnector):
    key = "xray"
    name = "Google X-Ray (via SerpApi)"
    category = "search"
    website = "https://serpapi.com/"
    description = ("Boolean search of public LinkedIn/Naukri-style profile pages indexed by Google "
                   "(site:linkedin.com/in). Returns name, headline and profile link only.")
    access_note = ("SerpApi key (free tier available). Uses search-engine results, not the portal itself; "
                   "recruiters open the profile link to review. Check your legal team's view on use.")
    settings_hint = '{"site": "linkedin.com/in", "gl": "in"}'

    def search(self, q: SearchQuery, cfg, limit):
        s = cfg.settings_dict
        site = s.get("site", "linkedin.com/in")
        parts = [f"site:{site}", f'"{q.title}"'] + [f'"{k}"' for k in q.skills[:3]]
        if not _remote(q.location):
            parts.append(f'"{q.location.split(",")[0].strip()}"')
        params = {"engine": "google", "q": " ".join(parts), "num": limit, "api_key": cfg.api_key}
        if s.get("gl"):
            params["gl"] = s["gl"]
        r = requests.get("https://serpapi.com/search.json", params=params, timeout=TIMEOUT)
        r.raise_for_status()
        out = []
        for res in r.json().get("organic_results", [])[:limit]:
            link = res.get("link", "")
            if site.split("/")[0] not in link:
                continue
            title = re.sub(r"\s*[|\-–]\s*LinkedIn.*$", "", res.get("title", ""))
            bits = [b.strip() for b in re.split(r"\s[-–|]\s", title) if b.strip()]
            snippet = res.get("snippet", "")
            out.append({
                "external_id": link.split("?")[0].rstrip("/").lower(),
                "full_name": bits[0] if bits else "Unknown",
                "current_title": bits[1] if len(bits) > 1 else None,
                "current_company": bits[2] if len(bits) > 2 else None,
                "location": q.location if not _remote(q.location) and q.location.lower() in snippet.lower() else None,
                "linkedin_url": link if "linkedin.com" in link else None,
                "profile_url": link,
                "summary": snippet,
                "skills": ", ".join(extract_skills(f"{title} {snippet}")),
            })
        return out
