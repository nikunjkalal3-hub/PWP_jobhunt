# jobhunt

A personal job-search agent. It reads public ATS APIs every morning, throws away
the ~99% that don't fit you, scores what's left against your resume, drafts an
application kit for the best few, and emails you a digest.

**Applications use local, human-supervised assistance.** The pipeline finds, filters, ranks and drafts. An optional local Playwright helper opens a tracked job, prefills explicitly known contact fields and uploads your resume. It never clicks Submit or answers legal/eligibility declarations.

```
2000 postings  →  40 candidates  →  5 in your inbox
   fetch          regex/location      LLM screen
                  /freshness gate     + draft
                  (free, no LLM)
```

> **New to Python?** Read **[SETUP.md](SETUP.md)** instead — it's a 13-step guide
> that assumes you have nothing installed. This README assumes you're comfortable
> with a terminal.

---

## Run it in 30 seconds, no API key

```bash
git clone <your-repo> && cd jobhunt
python -m venv .venv && .venv/Scripts/activate      # Windows
# python -m venv .venv && source .venv/bin/activate # macOS/Linux
pip install -r requirements.txt

python -m jobhunt run --mock --scorer keyword
```

`--mock` runs bundled fixtures through the **real parsers** — no network.
`--scorer keyword` swaps LLM screening for the deterministic Java/backend
matcher, so the whole pipeline runs with no secrets configured.

Listings that do not state an experience level are never recommended or dropped:
they appear under **Needs your manual review** in `out/digest.html`.

Scheduled runs email the digest. Push and manual dry runs do not, and they do not
mark jobs as seen. To check every company board and the unverified candidates in
`companies.yaml`, run `python -m jobhunt verify-sources`. Use
`python -m jobhunt verify-sources --candidates-only` to inspect only unverified
boards before adding them to the active search.

Open `out/digest.html` in a browser. That's the email you'd have received.

> The offline matcher uses explicit skill, backend, experience and location
> signals, but it does not replace semantic review of a real job description.
> Use the LLM screen for the daily digest.

---

## Set it up for real

### 1. Configure job-platform discovery

Edit `companies.yaml`. The slug is the last path segment of a company's public
careers board:

| Board URL | `ats` | `slug` |
|---|---|---|
| `boards.greenhouse.io/stripe` | `greenhouse` | `stripe` |
| `jobs.lever.co/netlify` | `lever` | `netlify` |
| `jobs.ashbyhq.com/ramp` | `ashby` | `ramp` |

The shipped list is a curated starting set; inspect the per-board counts and remove dead or consistently irrelevant boards.
Companies migrate between ATS vendors and slugs go dead. A dead slug prints an
HTTP status and returns nothing; it never kills the run. Watch the per-board
counts on stdout: a board reporting 0 every day is a slug that needs fixing.

Platform integrations are the main discovery path. Add employer boards only\nwhen there is a specific reason; do not grow a long hand-maintained company list.

**Platform-first discovery:** the pipeline now searches India-wide
Adzuna and Jooble job aggregators in addition to a small set of verified Indian
employer ATS boards. Each result retains the source platform, actual employer,
original listing URL, location, posting date and salary where supplied. Listings
from different platforms are deduplicated by canonical application URL.

Adzuna requires `ADZUNA_APP_ID` and `ADZUNA_APP_KEY`. Jooble requires an
India-specific `JOOBLE_IN_API_KEY` issued for its API. Both are optional
GitHub Actions secrets; missing credentials are reported as `disabled` in
`source_contributions.csv`, not as a successful empty search. Search volume is
bounded by configured request budgets. The daily report measures fetched,
filter-passing, new, manual-review and eligible listings per platform.

Naukri, Foundit, Instahyre, Hirist, Cutshort, Internshala and Freshersworld
remain official manual-search links until an authorised public API or provider
integration is available. The project does not scrape private endpoints or
bypass portal controls.

### 2. Tune the filters

`config.yaml` holds the deterministic gate that runs **before** any LLM call.
This is the whole cost story — get it right and you spend cents a day.

```yaml
filters:
  include_titles: ['\bsde\b', 'software development engineer', ...]
  exclude_titles: ['\b(staff|principal)\b', '\b(manager)\b', ...]
  locations: [bangalore, bengaluru, india]
  allow_remote: true
  require_java_backend_relevance: true
  primary_age_days: 1
  max_age_days: 7
score_threshold: 7.0
max_per_digest: 8
```

**Zero-experience gate:** listings that state any positive experience range
(including 0–1 years) or require prior professional experience are rejected,
even when the years are described as preferred. A missing experience statement
remains eligible for review rather than being assumed to mean "fresher".

**Java/backend relevance gate:** Java/Spring-specific titles can pass directly.
Generic Software Engineer, SDE, cloud and full-stack titles must show Java or
Spring plus concrete backend evidence such as REST APIs, server-side services,
Spring Boot, JPA/Hibernate or microservices. This preserves broad title
coverage without treating unrelated software jobs as matches.

> **`sde` does not match "Software Development Engineer".** They share no
> substring. Use `\bsde\b` for the acronym *and* list the spelled-out variants
> separately, or you'll silently miss half of Amazon-style postings. There's a
> test pinning this.

**Freshness tiers:** postings from the last 24 hours are the primary section. Relevant postings from days 2–7 appear in a separately labelled fallback section; older and undated postings are excluded. India-wide location labels are accepted, while generic global remote roles are not.\n\n### 3. Build your profile

```bash
cp .env.example .env      # add ANTHROPIC_API_KEY
python -m jobhunt profile --resume resume.pdf
```

PDFs go over as a base64 document block (Anthropic and Gemini both read them
natively — no OCR, no text extraction library). `.txt` and `.md` also work and
are the fallback for providers that can't take documents.

This writes `profile.json`. It's gitignored — read it, fix anything the model
got wrong, and keep it out of version control.

### 4. Run it

```bash
python -m jobhunt run                    # build the digest
python -m jobhunt run --send             # ...and email it
python -m jobhunt run --limit 10         # cost guard while tuning
python -m jobhunt run --no-draft         # screen only, skip the expensive pass
```

---

## India-only discovery sources

The active automated employer boards are restricted to India-headquartered
companies. Mixed-employer portal results from Youth4Work and JobsForce India
must also match the explicit `filters.india_employers` allowlist; foreign,
unknown and confidential-client employers are rejected rather than silently
entering the digest.

`companies.yaml` also keeps a directory of Indian hiring platforms and
official Indian-company career pages for direct checks. Naukri, Foundit,
Instahyre, Hirist, Cutshort, Internshala and Freshersworld do not provide a
documented public job-search API for this project to call. The project does
not scrape private endpoints or bypass their controls. These portals are
therefore direct manual discovery links, not falsely represented as automated
feeds. Only add automated ingestion when an official API or an explicitly
authorised provider is available.

Foreign-headquartered employer boards (including Postman, BrowserStack,
Druva, Freshworks, Hasura, Nexla and others) are not active sources. India
location alone does not make a foreign employer an India-based company.

## Picking providers

Screening reads hundreds of jobs and wants the cheapest decent model. Drafting
runs ~5 times and wants the best one. So they're configured separately:

```bash
LLM_PROVIDER=anthropic          # sets both stages
SCREEN_PROVIDER=groq            # ...override per stage
DRAFT_PROVIDER=anthropic
SCREEN_MODEL=claude-haiku-4-5-20251001
DRAFT_MODEL=claude-sonnet-5
```

| Provider | Value | Key | PDF resumes | Notes |
|---|---|---|---|---|
| Anthropic | `anthropic` | `ANTHROPIC_API_KEY` | yes | default; uses the official SDK |
| Google Gemini | `gemini` | `GEMINI_API_KEY` | yes | generous free tier |
| Groq | `groq` | `GROQ_API_KEY` | no | very fast, free tier |
| OpenAI-compatible | `openai-compatible` | `GROQ_API_KEY` + `LLM_BASE_URL` | no | Together, OpenRouter, vLLM |
| Ollama | `ollama` | none | no | fully local, `OLLAMA_HOST` |

Everything except Anthropic goes over plain `requests`, so you can delete the
`anthropic` line from `requirements.txt` and still run the whole thing.

Adding a provider is one class in [`jobhunt/providers.py`](jobhunt/providers.py)
with a `complete()` method, plus an entry in the `PROVIDERS` dict.

---

## Assisted applications (local computer only)

The daily GitHub Actions runner only discovers and prepares jobs. Browser automation runs on your own computer so it can use your local resume and your logged-in browser session. Install the optional browser dependency:

```bash
pip install -r requirements-apply.txt
python -m playwright install chromium
```

First download and extract the latest **daily job digest** artifact from GitHub Actions; it contains `out/tracker.csv`. Keep that file at `out/tracker.csv` in your local clone. Create your local `profile.json` from your resume, then run:

```bash
python -m jobhunt apply "greenhouse:company:job-id" --resume "C:/path/to/resume.pdf"
```

The helper opens the official application page, fills only contact fields explicitly present in your private `profile.json`, and attaches the resume when the page exposes a file input. Review all fields, answer every eligibility/work-authorisation/declaration question yourself, and press Submit manually. It does not bypass login, CAPTCHA, or site protections. Unsupported ATS forms may require manual completion.

The profile extractor does not collect email/phone/LinkedIn by default; add accurate values to your local `profile.json` if you want those fields prefilled. Never add passwords, government IDs, or sensitive declarations to the profile.

---

## Tracking

`seen.json` is both the dedupe index and the application tracker — a job you've
already been shown is never shown again. It's gitignored: it's yours, and
shipping one would break the first run for anyone who cloned the repo.

```bash
python -m jobhunt applied "greenhouse:stripe:5501001"   # id is in the digest
python -m jobhunt stats                                 # + CSV export
```

`out/tracker.csv` opens in any spreadsheet.

---

## Scheduling

[`.github/workflows/daily.yml`](.github/workflows/daily.yml) runs it at 06:00 IST
on weekdays. `seen.json` is carried between runs with `actions/cache`, not
committed — it's personal, and a `seen.json` in the repo would mark every job as
already-seen for anyone who cloned it. Nothing personal ever enters git.

Repository **secrets** to set (Settings → Secrets and variables → Actions):

| Secret | What |
|---|---|
| `PROFILE_JSON` | the entire contents of your local `profile.json` |
| `ANTHROPIC_API_KEY` | (or `GEMINI_API_KEY` / `GROQ_API_KEY`) |
| `SMTP_USER` / `SMTP_PASS` | Gmail address + **App Password**, not your login |
| `MAIL_TO` | where the digest goes |
| `ADZUNA_APP_ID` / `ADZUNA_APP_KEY` | Adzuna India API credentials |
| `JOOBLE_IN_API_KEY` | Jooble India API key (optional) |

Optional repository **variables**: `LLM_PROVIDER`, `SCREEN_PROVIDER`,
`DRAFT_PROVIDER`, `SCREEN_MODEL`, `DRAFT_MODEL`.

Trigger it by hand first — Actions → *daily job digest* → *Run workflow*, with
`dry_run` ticked to build the digest artifact without emailing.

To verify Gmail delivery independently of job matches, run the workflow manually
with **`smtp_test` checked**. This sends one standalone test email using
`SMTP_USER`, `SMTP_PASS` and `MAIL_TO`, and skips profile loading and job
search. Leave `smtp_test` unchecked for normal digest runs. The CLI equivalent
is `python -m jobhunt email-test`.

Gmail needs an [App Password](https://myaccount.google.com/apppasswords); your
normal password stops working once 2FA is on.

To verify SMTP **without running the job search**, open Actions → **SMTP email test**
→ **Run workflow**. This separate manual workflow sends exactly one test message
to `MAIL_TO` (or `SMTP_USER` when `MAIL_TO` is blank). It needs only `SMTP_USER`
and `SMTP_PASS`; it does not need `PROFILE_JSON`, an LLM key, or any matching jobs,
and it does not modify the job deduplication store. A successful run means the SMTP
server accepted the message; check your inbox and Spam folder for final delivery.

---

## Layout

```
jobhunt/
  fetch.py       Job dataclass, strip_html, 3 pure parsers, fetch_all
  prefilter.py   title/location/freshness gate — no LLM, no cost
  providers.py   the swappable provider interface + 5 backends
  llm.py         screen() / draft() / build_profile() / keyword stub
  digest.py      HTML email (inline CSS only — Gmail strips <style>)
  mailer.py      SMTP
  store.py       seen.json dedupe + tracker + CSV export
  mock.py        fixtures in each ATS's native JSON shape
  cli.py         argparse: profile / run / applied / stats
config.yaml      filters, thresholds, paths
companies.yaml   boards to poll
tests/           offline regression suite, no network, no key
```

HTTP is kept out of the parsers on purpose. Each `parse_*(slug, company, body)`
takes already-decoded JSON and returns `list[Job]`, which is what makes `--mock`
exercise the real code path instead of a parallel implementation.

Every job gets `job_id = "{ats}:{slug}:{id}"` — globally unique, so the same
role posted on two boards is still two rows, and a re-run never duplicates.

### ATS quirks the parsers handle

- **Greenhouse** — `content` is HTML-entity-escaped HTML. Unescape *before*
  stripping tags and again after, or you ship `&amp;` into the prompt.
- **Lever** — `createdAt` is epoch **milliseconds**. The full JD is split across
  `descriptionPlain` **+** `lists[].text` **+** `lists[].content` **+**
  `additionalPlain`; concatenate all four or you lose the requirements section
  and every job looks unqualified.
- **Ashby** — skip `isListed: false`; those are unpublished drafts.

---

## Tests

```bash
python -m pytest tests -q
```

No network, no API key, no cost. The suite covers:

- each parser against fixtures in its **native** ATS shape
- the two bugs that cost me an evening each: Lever's epoch-ms timestamps
  (fixture dates are generated relative to *now*, never hardcoded, so they
  can't silently age past the freshness gate) and the `\bsde\b` regex
- prefilter rejects the planted junk: positive experience requirements,
  weak Java/backend relevance, wrong seniority/city/function, stale postings
  and unlisted Ashby drafts
- the LLM layer with the provider stubbed: batching splits at the configured
  size, JD truncation is applied before send, fenced/preamble/object-or-array
  JSON all parse, scores land on the right job when returned out of order, a
  failed batch warns and the run continues, and the draft kit always has every
  key the digest renders

---

## Cost

With ~15 boards, a tight `config.yaml`, Haiku screening and Sonnet drafting,
this lands in the low single-digit rupees per day. The prefilter is what makes
that true: nothing reaches a model until it has already passed title, location
and freshness. Set `SCREEN_PROVIDER=groq` or `gemini` and it's free.

Use `--limit` while tuning filters so a bad regex can't run up a bill.
