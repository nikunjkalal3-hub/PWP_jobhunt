from __future__ import annotations

from jobhunt.fetch import Job
from jobhunt.matching import score_job, match_jobs


PROFILE = {
    "years_experience": 0,
    "seniority": "new-grad",
    "core_skills": [
        "Java", "Spring Boot", "Hibernate", "Spring Data JPA", "REST APIs",
        "PostgreSQL", "SQL", "Spring Security", "JWT", "Maven", "Git",
        "JUnit", "Python",
    ],
    "target_titles": ["Java Backend Developer", "Junior Java Developer",
                      "Backend Engineer", "Software Engineer"],
    "notable_projects": [
        "Built HireFlow, a Java Spring Boot backend with REST APIs, JWT and PostgreSQL."
    ],
    "education": "BCA Computer Applications",
}


def make_job(title, description, location="Pune, India"):
    return Job(
        job_id="test:1", ats="test", company="Example", title=title,
        location=location, url="https://example.com/job", description=description,
    )


def test_strong_java_spring_fresher_role_scores_high_and_explains_match():
    job = make_job(
        "Junior Java Backend Developer",
        "Build Spring Boot REST APIs and backend services. Work with Hibernate, "
        "Spring Data JPA, PostgreSQL, SQL, JWT, Spring Security, Maven and JUnit. "
        "Fresh graduates are welcome; 0 years experience.",
    )
    result = score_job(job, PROFILE)
    assert result["total"] >= 80
    assert "Java" in result["matched_skills"]
    assert result["backend_responsibilities"] >= 12
    assert result["hard_disqualifier"] is False
    assert job.match_score == result["total"]


def test_generic_software_title_can_match_from_job_description():
    job = make_job(
        "Associate Software Engineer",
        "Develop Java and Spring Boot applications, REST APIs and backend services "
        "using PostgreSQL. Graduate candidates may apply.",
    )
    assert score_job(job, PROFILE)["total"] >= 65


def test_mandatory_three_year_role_is_hard_disqualified_for_fresher():
    job = make_job(
        "Java Backend Developer",
        "Required: minimum 3 years of professional experience building Java services "
        "with Spring Boot and PostgreSQL.",
    )
    result = score_job(job, PROFILE)
    assert result["hard_disqualifier"] is True
    assert result["total"] <= 49
    assert result["warnings"]


def test_non_mandatory_two_year_preference_is_hard_rejected_for_zero_year_profile():
    job = make_job(
        "Java Developer",
        "Experience: 2 years preferred. Java, Spring Boot, REST APIs and SQL.",
    )
    result = score_job(job, PROFILE)
    assert result["hard_disqualifier"] is True
    assert any("zero-experience fresher filter" in flag for flag in result["warnings"])


def test_senior_role_is_hard_disqualified():
    job = make_job(
        "Senior Java Developer",
        "Lead Spring Boot services and mentor engineers. Java, SQL and REST APIs.",
    )
    assert score_job(job, PROFILE)["hard_disqualifier"] is True


def test_location_is_visible_and_unknown_location_warns():
    job = make_job("Java Developer", "Java Spring Boot REST APIs", "Location not specified")
    result = score_job(job, PROFILE)
    assert result["location"] < 10
    assert any("Location" in flag for flag in result["warnings"])


def test_match_jobs_sorts_best_first():
    strong = make_job("Java Backend Developer",
                      "Java Spring Boot REST APIs, Hibernate, SQL and PostgreSQL.")
    weak = make_job("Software Engineer", "Maintain legacy PHP and WordPress sites.")
    ranked = match_jobs([weak, strong], PROFILE)
    assert ranked[0] is strong
    assert ranked[0].match_score >= ranked[1].match_score



def test_zero_to_one_year_range_is_rejected_for_zero_experience_candidate():
    job = make_job(
        "Java Developer",
        "Freshers may apply, but the listing states 0-1 years of experience.",
    )
    result = score_job(job, PROFILE)
    assert result["hard_disqualifier"] is True
    assert result["total"] <= 49


def test_unspecified_experience_remains_reviewable_but_flagged():
    job = make_job(
        "Java Backend Developer",
        "Build Java Spring Boot REST APIs and work with PostgreSQL.",
    )
    result = score_job(job, PROFILE)
    assert result["hard_disqualifier"] is False
    assert any("Experience eligibility is unknown" in flag for flag in result["warnings"])



def test_education_does_not_change_job_match_score():
    job = make_job(
        "Java Backend Developer",
        "Build Java Spring Boot REST APIs and backend services with PostgreSQL.",
    )
    without_education = dict(PROFILE)
    without_education.pop("education", None)
    with_unrelated_degree = dict(PROFILE, education="Bachelor of Arts in History")

    score_without = score_job(job, without_education)["total"]
    score_with = score_job(job, with_unrelated_degree)["total"]

    assert score_with == score_without


def test_project_evidence_still_contributes_to_job_match_score():
    job = make_job(
        "Java Backend Developer",
        "Build Java Spring Boot REST APIs and backend services with PostgreSQL.",
    )
    without_projects = dict(PROFILE, notable_projects=[])
    with_projects = dict(PROFILE)

    score_without = score_job(job, without_projects)["total"]
    score_with = score_job(job, with_projects)["total"]

    assert score_with > score_without


def test_unknown_experience_is_review_only_and_cannot_score_as_strong_match():
    job = make_job(
        "Associate SDE",
        "Build Java services and REST APIs using Spring Boot and PostgreSQL.",
    )
    result = score_job(job, PROFILE)
    assert result["experience_status"] == "unknown"
    assert result["eligibility_status"] == "needs_review"
    assert result["fresher_suitability"] == 8.0
    assert result["total"] <= 69.0


def test_explicit_fresher_role_can_reach_strong_match_score():
    job = make_job(
        "Associate Java Developer",
        "Freshers welcome. 0 years of professional experience. "
        "Build Java Spring Boot REST APIs and backend services with PostgreSQL.",
    )
    result = score_job(job, PROFILE)
    assert result["experience_status"] == "verified_fresher"
    assert result["eligibility_status"] == "eligible"
    assert result["total"] > 69.0


def test_explicit_degree_restriction_is_manual_review_not_fit_penalty():
    base = make_job(
        "Java Backend Developer",
        "Freshers welcome. 0 years experience. Build Java Spring Boot REST APIs.",
    )
    restricted = make_job(
        "Java Backend Developer",
        "Freshers welcome. 0 years experience. Build Java Spring Boot REST APIs. "
        "B.Tech in Computer Science only.",
    )
    base_result = score_job(base, PROFILE)
    restricted_result = score_job(restricted, PROFILE)
    assert restricted_result["degree_restriction_review"] is True
    assert restricted_result["eligibility_status"] == "needs_review"
    assert restricted_result["total"] == base_result["total"]
