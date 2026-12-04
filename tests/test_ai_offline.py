"""Offline CAR-141 adapter, scoring and worker contracts."""
from datetime import date
import json

from flask import Flask, current_app, has_app_context
import pytest

from ai_test_support import ai_executor, fake_interactions
from services import ai_analysis_service, ai_features, ai_jobs, ai_service


def test_adapter_parses_structured_fields_and_requests_a_timeout(monkeypatch):
    create = fake_interactions(monkeypatch, output=json.dumps({"job_title": "  Synthetic role  "}))
    result = ai_service.extract_job_fields("Synthetic advert", date(2026, 7, 10))
    assert result.job_title == "Synthetic role"
    create.assert_called_once()
    kwargs = create.call_args.kwargs
    assert "Synthetic advert" in kwargs["input"]
    assert kwargs["response_format"]["schema"]["properties"]["job_title"]
    assert kwargs["timeout"] == ai_service.REQUEST_TIMEOUT_SECONDS
    assert kwargs["generation_config"] == {"temperature": 0, "seed": 42}


@pytest.mark.parametrize("reply", ["", "not JSON", '{"requirements":[{"skill":7}],"advice":[]}'])
def test_adapter_refuses_empty_malformed_or_wrong_shape_comparison(monkeypatch, reply):
    fake_interactions(monkeypatch, output=reply)
    with pytest.raises(ai_service.AIServiceError, match="answer we couldn't use"):
        ai_service.compare_skills("Synthetic advert", "Synthetic CV", ["Python"])


@pytest.mark.parametrize(("status", "message"), [
    (None, ai_service.UNAVAILABLE), (401, ai_service.KEY_REJECTED),
    (403, ai_service.KEY_REJECTED), (429, ai_service.BUSY), (400, ai_service.BAD_REQUEST),
    (503, ai_service.UNAVAILABLE),
])
def test_adapter_translates_sdk_errors_without_exposing_request_details(monkeypatch, caplog, status, message):
    error = TimeoutError("Synthetic private SDK details") if status is None else RuntimeError("Synthetic private SDK details")
    error.status_code = status
    fake_interactions(monkeypatch, error=error)
    with pytest.raises(ai_service.AIServiceError) as failure:
        ai_service.extract_cv(b"%PDF-synthetic", "application/pdf")
    assert str(failure.value) == message
    assert "Synthetic private SDK details" not in caplog.text


@pytest.mark.parametrize(("met", "expected"), [
    ((True, False, False), 40), ((False, False, True), 20),
    ((True, False, True), 60), ((False, False, False), 0), ((True, True, True), 100),
])
def test_match_score_weights_required_skills_twice(met, expected):
    requirements = [dict(importance=importance, has_skill=found)
                    for importance, found in zip(("required", "required", "nice_to_have"), met, strict=True)]
    assert ai_analysis_service.compute_match_score(requirements) == expected


def test_no_requirements_have_no_score():
    assert ai_analysis_service.compute_match_score([]) is None


def test_worker_context_and_duplicate_suppression_are_scoped_by_key(ai_executor):
    app = Flask(__name__)
    seen = []

    def work(owner):
        assert current_app._get_current_object() is app
        seen.append(owner)
        return f"Finished {owner}"

    first = ai_features.refresh_job_key(1, 7)
    other = ai_features.refresh_job_key(2, 7)
    assert first != other and ai_features.cv_job_key(1) != ai_features.cv_job_key(2)
    with app.app_context():
        assert ai_jobs.start(first, lambda: work(1))
        assert not ai_jobs.start(first, lambda: pytest.fail("Duplicate callback ran"), force=True)
        assert ai_jobs.start(other, lambda: work(2))
    assert not has_app_context()
    assert ai_jobs.status(first) == ai_jobs.status(other) == {"state": "running"}
    ai_executor.run_next()
    assert ai_jobs.status(first) == {"state": "done", "message": "Finished 1"}
    assert ai_jobs.status(first) is None
    assert ai_jobs.status(other) == {"state": "running"}
    ai_executor.run_next()
    assert ai_jobs.status(other) == {"state": "done", "message": "Finished 2"}
    assert seen == [1, 2] and not ai_executor.tasks


def test_worker_failure_cooldown_and_forced_retry(ai_executor):
    app = Flask(__name__)
    key = ai_features.cv_job_key(1)

    def fail():
        raise ai_service.AIServiceError(ai_service.BUSY)

    with app.app_context():
        assert ai_jobs.start(key, fail, expected_errors=(ai_service.AIServiceError,))
    ai_executor.run_next()
    assert ai_jobs.status(key) == {"state": "failed", "message": ai_service.BUSY}
    ai_executor.now += ai_jobs.FAILURE_PAUSE_SECONDS - 1
    with app.app_context():
        assert not ai_jobs.start(key, fail)
        assert ai_jobs.start(key, fail, expected_errors=(ai_service.AIServiceError,), force=True)
    ai_executor.run_next()
    ai_executor.now += ai_jobs.FAILURE_PAUSE_SECONDS
    assert ai_jobs.status(key) is None
    with app.app_context():
        assert ai_jobs.start(key, lambda: "Retried successfully")
    ai_executor.run_next()
    assert ai_jobs.status(key) == {"state": "done", "message": "Retried successfully"}


def test_interview_adapter_parses_questions_for_the_selected_job_and_format(monkeypatch):
    create = fake_interactions(monkeypatch, output=json.dumps({
        "questions": [
            {"category": "role", "question": "Explain a query plan.", "why_asked": "SQL", "answer_tip": "Use an example."},
            {"category": "behavioural", "question": "Describe a setback.", "why_asked": "Reflection", "answer_tip": "Be specific."},
        ], "questions_to_ask": ["What happens next?"],
    }))
    prep = ai_service.interview_prep(job_title="Synthetic developer", company="Synthetic company",
                                    job_ad_text="Synthetic database role", interview_type="technical",
                                    interview_notes=None, cv_text=None, skills=[], missing_skills=[])
    args = create.call_args.kwargs
    assert "Synthetic developer" in args["input"] and "Synthetic database role" in args["input"]
    assert "technical" in args["input"] and "technical" in args["system_instruction"]
    assert "generation_config" not in args
    assert [(q.category, q.question) for q in prep.questions] == [
        ("role", "Explain a query plan."), ("behavioural", "Describe a setback."),
    ]
    assert prep.questions_to_ask == ["What happens next?"]


def test_worker_submission_failure_does_not_leave_job_running(ai_executor, monkeypatch):
    app = Flask(__name__)
    key = ai_features.cv_job_key(1)

    def reject(*args):
        raise RuntimeError("Synthetic executor shutdown")

    monkeypatch.setattr(ai_executor, "submit", reject)
    with app.app_context():
        assert not ai_jobs.start(key, lambda: pytest.fail("Unscheduled worker ran"))
    assert not ai_jobs.is_running(key)
    assert ai_jobs.status(key) == {"state": "failed", "message": ai_jobs.UNEXPECTED_FAILURE}
