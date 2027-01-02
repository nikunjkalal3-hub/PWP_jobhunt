import json
from jobhunt.enrichment import enrich_job_descriptions, extract_job_description
from jobhunt.fetch import Job

def test_jsonld_jobposting_description():
    desc = "Java Spring Boot backend services and REST APIs. " * 10
    page = '<script type="application/ld+json">{"@type":"JobPosting","description":' + json.dumps(desc) + '}</script>'
    assert extract_job_description(page, 200).startswith("Java Spring Boot")

def test_meta_description_fallback():
    desc = "Backend developer role requiring Java and Spring Boot. " * 8
    assert len(extract_job_description('<meta name="description" content="' + desc + '">', 200)) > 200
    assert extract_job_description('<meta name="description" content="short">', 200) == ""

def test_enrichment_replaces_snippet_and_clears_snippet_only_review(monkeypatch):
    job = Job("adzuna:1","adzuna","Example India","Java Developer","Ahmedabad","https://jobs.example/1","tiny snippet",
              review_flags=["Aggregator snippet only; verify full employer posting and requirements"])
    desc = "Develop Java Spring Boot services and REST APIs. " * 12
    page = '<script type="application/ld+json">{"@type":"JobPosting","description":' + json.dumps(desc) + '}</script>'
    class Response:
        status_code=200
        headers={"Content-Type":"text/html"}
        encoding="utf-8"
        def iter_content(self, chunk_size): yield page.encode()
        def close(self): pass
    class Session:
        def get(self,*a,**k): return Response()
    monkeypatch.setattr("jobhunt.enrichment._public_https",lambda u: True)
    enrich_job_descriptions([job],{"include_titles":[r"java"],"locations":["ahmedabad"]},
                            {"enabled":True,"max_jobs":1,"min_description_chars":200},Session())
    assert job.description_enriched and "Spring Boot" in job.description
    assert job.description_source_url == job.url and not job.review_flags

def test_private_and_plain_http_urls_are_rejected():
    from jobhunt.enrichment import _public_https
    assert not _public_https("http://example.com/job")
    assert not _public_https("https://127.0.0.1/admin")
    assert not _public_https("https://user:pass@example.com/job")

def test_only_aggregator_sources_are_considered(monkeypatch):
    a=Job("adzuna:1","adzuna","Acme","Java Developer","Pune","https://jobs.example/1","short")
    b=Job("lever:1","lever","Acme","Java Developer","Pune","https://jobs.example/2","short")
    calls=[]
    class Response:
        status_code = 404
        headers = {"Content-Type": "text/html"}
        encoding = "utf-8"
        def iter_content(self, chunk_size): return iter(())
        def close(self): pass
    class Session:
        def get(self,url,**kwargs):
            calls.append(url)
            return Response()
    monkeypatch.setattr("jobhunt.enrichment._public_https",lambda u: True)
    enrich_job_descriptions([a,b],{"include_titles":[r"java"],"locations":["pune"]},
                            {"enabled":True,"max_jobs":2},Session())
    assert calls == [a.url]
