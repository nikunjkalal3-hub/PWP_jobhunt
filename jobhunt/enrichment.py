"""Safe, bounded enrichment of short aggregator snippets from public employer pages."""
from __future__ import annotations
import ipaddress, json, re, socket
from datetime import datetime, timedelta, timezone
from html.parser import HTMLParser
from urllib.parse import urljoin, urlsplit
import requests
from .fetch import Job, strip_html

SOURCES = {"adzuna", "jooble", "youth4work"}
UA = {"User-Agent": "PWP-jobhunt/1.0 (personal job search)"}

class _Parser(HTMLParser):
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.meta, self.scripts = {}, []
        self.active, self.parts = False, []
    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == "meta":
            key = (a.get("name") or a.get("property") or "").lower()
            if key and a.get("content"): self.meta[key] = a["content"]
        elif tag == "script":
            self.active = "ld+json" in (a.get("type") or "").lower()
            self.parts = []
    def handle_data(self, data):
        if self.active: self.parts.append(data)
    def handle_endtag(self, tag):
        if tag == "script":
            if self.active: self.scripts.append("".join(self.parts))
            self.active, self.parts = False, []

def _descriptions(node):
    out = []
    if isinstance(node, list):
        for x in node: out.extend(_descriptions(x))
    elif isinstance(node, dict):
        kind = node.get("@type", [])
        kinds = [kind] if isinstance(kind, str) else kind if isinstance(kind, list) else []
        if any(str(x).lower() == "jobposting" for x in kinds) and isinstance(node.get("description"), str):
            out.append(node["description"])
        for k, v in node.items():
            if k != "description": out.extend(_descriptions(v))
    return out

def extract_job_description(document: str, minimum_chars: int = 250) -> str:
    parser = _Parser()
    try: parser.feed(document)
    except Exception: return ""
    candidates = []
    for raw in parser.scripts:
        try: candidates.extend(_descriptions(json.loads(raw)))
        except (TypeError, ValueError): pass
    candidates.extend([parser.meta.get("og:description", ""), parser.meta.get("description", "")])
    cleaned = [strip_html(x) for x in candidates if isinstance(x, str)]
    cleaned = list(dict.fromkeys(x for x in cleaned if len(x) >= minimum_chars))
    return max(cleaned, key=len, default="")

def _public_https(url: str) -> bool:
    try:
        p = urlsplit(url)
        if p.scheme.lower() != "https" or not p.hostname or p.username or p.password: return False
        try: ips = [ipaddress.ip_address(p.hostname)]
        except ValueError:
            ips = [ipaddress.ip_address(x[4][0]) for x in socket.getaddrinfo(p.hostname, p.port or 443, type=socket.SOCK_STREAM)]
        return bool(ips) and all(x.is_global for x in ips)
    except (OSError, ValueError): return False

def _get_page(url, session, timeout, redirects, byte_limit):
    current = url
    for hop in range(redirects + 1):
        if not _public_https(current): return "", ""
        response = None
        try:
            response = session.get(current, headers=UA, timeout=timeout, allow_redirects=False, stream=True)
            if response.status_code in (301,302,303,307,308):
                target = response.headers.get("Location")
                if not target or hop == redirects: return "", ""
                current = urljoin(current, target)
                continue
            if response.status_code != 200 or "text/html" not in response.headers.get("Content-Type","").lower():
                return "", ""
            chunks, size = [], 0
            for chunk in response.iter_content(16384):
                size += len(chunk)
                if size > byte_limit: return "", ""
                chunks.append(chunk)
            return b"".join(chunks).decode(response.encoding or "utf-8", errors="replace"), current
        except requests.RequestException: return "", ""
        finally:
            if response is not None: response.close()
    return "", ""

def _candidate(job, filters, max_age):
    if job.ats not in SOURCES or not job.url or not job.title or not job.url.lower().startswith("https://"): return False
    includes = filters.get("include_titles") or [r"developer|engineer|programmer"]
    excludes = filters.get("exclude_titles") or []
    if not any(re.search(x, job.title, re.I) for x in includes) or any(re.search(x, job.title, re.I) for x in excludes): return False
    loc = (job.location or "").lower()
    targets = [str(x).lower() for x in filters.get("locations", [])]
    if targets and not any(x in loc for x in targets) and "india" not in loc: return False
    if job.posted_at:
        try:
            date = datetime.fromisoformat(str(job.posted_at).replace("Z","+00:00"))
            if date.tzinfo is None: date = date.replace(tzinfo=timezone.utc)
            if date < datetime.now(timezone.utc)-timedelta(days=max_age): return False
        except ValueError: pass
    return True

def enrich_job_descriptions(jobs: list[Job], filters: dict, config: dict | None = None, session=None):
    """Enrich up to a configured number of recent aggregator results; failures preserve snippets."""
    cfg = config or {}
    if not cfg.get("enabled", False): return jobs
    limit = max(0, min(100, int(cfg.get("max_jobs",50))))
    timeout = max(2, min(20, float(cfg.get("timeout_seconds",8))))
    redirects = max(0, min(5, int(cfg.get("max_redirects",4))))
    byte_limit = max(10000, min(2000000, int(cfg.get("max_bytes",1000000))))
    minimum = max(100, min(2000, int(cfg.get("min_description_chars",250))))
    age = max(1, min(90, int(cfg.get("max_age_days",30))))
    candidates = [j for j in jobs if not j.description_enriched and _candidate(j, filters, age)]
    candidates.sort(key=lambda j: j.posted_at or "", reverse=True)
    sess = session or requests.Session()
    success = 0
    for job in candidates[:limit]:
        page, final_url = _get_page(job.url, sess, timeout, redirects, byte_limit)
        description = extract_job_description(page, minimum) if page else ""
        if len(description) > len(job.description or ""):
            job.description, job.description_enriched, job.description_source_url = description, True, final_url
            job.review_flags = [x for x in job.review_flags if "aggregator snippet only" not in x.lower()]
            success += 1
    print(f"  description enrichment: {success}/{min(len(candidates),limit)} public employer descriptions retrieved")
    return jobs
