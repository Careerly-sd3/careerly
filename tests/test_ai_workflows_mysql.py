"""CAR-141 routes, services and persistence with isolated MySQL and synthetic AI."""
from datetime import datetime
from html import escape, unescape
from io import BytesIO
import json
import re
import socket
from unittest.mock import Mock

import pytest
from sqlalchemy import event, select
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from ai_test_support import ai_executor, ai_provider_blocked, fake_interactions
from models import AIAnalysis, Company, JobApplication, User, UserSkill
from services import (ai_analysis_service, ai_features, ai_jobs, ai_service, application_service,
                      interview_service, profile_service)
from services.ai_prompts import InterviewPrep, JobFields, SkillComparison
from test_tracker_mysql import FORM, login, rows


pytestmark = pytest.mark.mysql
NOW = datetime(2026, 7, 10, 10)
URL = "https://example.invalid/job"
PDF = b"%PDF-1.4 synthetic document"
POSTED_AD = "Synthetic advert submitted as pasted text"
TITLE = "Synthetic platform engineer"


@pytest.fixture
def workflow(flask_app, client, two_users, monkeypatch, ai_executor, ai_provider_blocked, mysql_server):
    options, _ = mysql_server
    endpoint = (options["host"], options["port"])
    connect, connect_ex, resolve = socket.socket.connect, socket.socket.connect_ex, socket.getaddrinfo

    def checked_connect(sock, address):
        assert address == endpoint, "Workflow attempted an unexpected socket connection"
        return connect(sock, address)

    def checked_connect_ex(sock, address):
        assert address == endpoint, "Workflow attempted an unexpected socket connection"
        return connect_ex(sock, address)

    def blocked_datagram(*args, **kwargs):
        pytest.fail("Workflow attempted an unexpected datagram")

    def checked_resolve(host, port, *args, **kwargs):
        assert (host, port) == endpoint, "Workflow attempted unexpected name resolution"
        return resolve(host, port, *args, **kwargs)

    monkeypatch.setattr(socket.socket, "connect", checked_connect)
    monkeypatch.setattr(socket.socket, "connect_ex", checked_connect_ex)
    monkeypatch.setattr(socket.socket, "sendto", blocked_datagram)
    monkeypatch.setattr(socket, "getaddrinfo", checked_resolve)
    monkeypatch.setattr(ai_features, "_now_utc", lambda: NOW)
    monkeypatch.setattr(ai_service, "is_configured", lambda: True)
    owner, _ = two_users
    login(client, owner)
    return owner


def assert_message(response, message):
    assert message in unescape(response.get_data(as_text=True))


def prefill(client, csrf_token, data):
    return client.post("/applications/prefill", data=data | {"csrf_token": csrf_token("/applications/new")})


@pytest.mark.parametrize("source", ["text", "url", "file"])
def test_prefill_source_precedence_and_no_writes(flask_app, client, csrf_token, workflow, monkeypatch, source):
    readers = {
        "url": Mock(return_value="Synthetic advert read from the link"),
        "file": Mock(return_value="Synthetic advert read from the file"),
    }
    monkeypatch.setattr(ai_service, "read_job_ad_url", readers["url"])
    monkeypatch.setattr(ai_service, "read_job_ad_file", readers["file"])
    extract = Mock(return_value=JobFields(job_title=TITLE, opportunity_type="internship",
                                          work_type="hybrid", closing_date="2026-07-21"))
    monkeypatch.setattr(ai_service, "extract_job_fields", extract)
    posted = {"prefill_url": URL}
    if source in ("text", "file"):
        posted["prefill_text"] = POSTED_AD
    if source == "file":
        posted["prefill_file"] = (BytesIO(PDF), "synthetic.pdf")
    expected_ad = POSTED_AD if source == "text" else readers[source].return_value

    response = prefill(client, csrf_token, posted)
    assert response.status_code == 200
    extract.assert_called_once_with(expected_ad, NOW.date())
    if source == "url":
        readers["url"].assert_called_once_with(URL)
    else:
        readers["url"].assert_not_called()
    if source == "file":
        readers["file"].assert_called_once_with(PDF, "application/pdf")
    else:
        readers["file"].assert_not_called()
    assert f'value="{TITLE}"'.encode() in response.data
    assert b'value="internship" selected' in response.data
    assert b'value="hybrid" selected' in response.data
    assert b'value="2026-07-21"' in response.data
    assert expected_ad.encode() in response.data
    assert (f'name="job_url" type="url" value="{URL}"'.encode() in response.data) == (source != "file")
    assert rows(flask_app, JobApplication) == rows(flask_app, Company) == {}


@pytest.mark.parametrize(("case", "message"), [
    ("missing", "Add a link, paste the job description, or upload the job page."),
    ("invalid-url", "Use a full web address starting with http:// or https://."),
    ("invalid-file", "Upload the job page as a PDF"),
    ("unreadable-file", ai_service.FILE_NOT_JOB_AD),
    ("unreadable-url", ai_service.LINK_UNREADABLE),
    ("malformed-extraction", ai_service.BAD_RESPONSE),
    ("timeout", ai_service.UNAVAILABLE),
])
def test_prefill_errors_are_visible_without_writes(flask_app, client, csrf_token, workflow, monkeypatch, case, message):
    posted = {}
    if case == "invalid-url":
        posted["prefill_url"] = "ftp://example.invalid/job"
    elif case == "unreadable-url":
        posted["prefill_url"] = URL
    elif case in ("invalid-file", "unreadable-file"):
        posted["prefill_file"] = (BytesIO(PDF if case == "unreadable-file" else b"random text"), "synthetic.pdf")
    elif case in ("malformed-extraction", "timeout"):
        posted["prefill_text"] = POSTED_AD
    if case == "unreadable-file":
        fake = fake_interactions(monkeypatch, output='{"is_job_ad":false,"text":""}')
    elif case == "unreadable-url":
        fake = fake_interactions(monkeypatch, output="UNREADABLE")
    elif case == "malformed-extraction":
        fake = fake_interactions(monkeypatch, output='{"job_title":[]}')
    elif case == "timeout":
        fake = fake_interactions(monkeypatch, error=TimeoutError("Synthetic SDK timeout"))

    response = prefill(client, csrf_token, posted)
    assert response.status_code == 400
    assert_message(response, message)
    assert rows(flask_app, JobApplication) == rows(flask_app, Company) == {}
    if case in ("unreadable-file", "unreadable-url", "malformed-extraction", "timeout"):
        fake.assert_called_once()


def create_application(app, owner, advert=POSTED_AD, title=TITLE):
    with app.app_context():
        return application_service.create_application(
            owner.user_id, company="Synthetic company", job_title=title,
            opportunity_type="internship", job_ad_text=advert,
        )["application_id"]


def insights(client, identity):
    response = client.get(f"/applications/{identity}/analysis")
    assert response.status_code == 200
    return response


def latest(app, owner, identity):
    with app.app_context():
        return ai_analysis_service.latest_analyses(owner.user_id, identity)


def question_set(text):
    return InterviewPrep(questions=[
        dict(category="role", question=text, why_asked="Synthetic reason", answer_tip="Synthetic tip"),
        dict(category="behavioural", question="Describe a disagreement.", why_asked="Teamwork", answer_tip="Give an example."),
    ], questions_to_ask=["What would success look like?"])


def test_interview_questions_select_inputs_and_refresh(flask_app, client, csrf_token, workflow, ai_executor, monkeypatch):
    identity = create_application(flask_app, workflow)
    with flask_app.app_context():
        interview_service.create_interview(workflow.user_id, identity, scheduled_at=NOW, interview_type="technical",
                                           notes="Bring synthetic design notes.")
    generate = Mock(side_effect=[question_set("Explain the design."), question_set("Explain the updated design.")])
    monkeypatch.setattr(ai_service, "interview_prep", generate)
    assert b"Updating" in insights(client, identity).data
    ai_executor.run_next()
    generate.assert_called_once_with(
        job_title=TITLE, company="Synthetic company", job_ad_text=POSTED_AD, interview_type="technical",
        interview_notes="Bring synthetic design notes.", cv_text=None, skills=[], missing_skills=[],
    )
    assert b"Explain the design." in insights(client, identity).data
    assert b"Describe a disagreement." in insights(client, identity).data
    original = rows(flask_app, AIAnalysis)

    edit = f"/applications/{identity}/edit"
    changed = FORM | {"job_title": "Synthetic systems engineer", "job_ad_text": "Synthetic revised advert",
                      "csrf_token": csrf_token(edit)}
    assert client.post(edit, data=changed).status_code == 302
    assert b"Updating" in insights(client, identity).data
    ai_executor.run_next()
    assert generate.call_args.kwargs["job_title"] == "Synthetic systems engineer"
    assert generate.call_args.kwargs["job_ad_text"] == "Synthetic revised advert"
    result = latest(flask_app, workflow, identity)["interview_prep"]["result"]
    assert result["questions"][0]["question"] == "Explain the updated design."
    page = insights(client, identity)
    assert b"Explain the updated design." in page.data and b"Explain the design." not in page.data
    persisted = rows(flask_app, AIAnalysis)
    assert len(persisted) == 2 and all(persisted[key] == row for key, row in original.items())
    assert not ai_executor.tasks


@pytest.mark.parametrize(("field", "changed_value"), [
    ("job_title", "Synthetic cloud engineer"),
    ("company", "Revised synthetic company"),
    ("job_ad_text", "Revised synthetic advert"),
    ("interview_type", "phone"),
    ("interview_notes", "Bring a revised synthetic example."),
    ("cv_text", "Synthetic CV"),
    ("skills", ["Python"]),
    ("missing_skills", ["Rust", "SQL"]),
])
def test_tracker_regenerates_only_when_a_prep_input_changes(
    flask_app, client, csrf_token, workflow, ai_executor, monkeypatch, field, changed_value,
):
    monkeypatch.setattr("tracker_data._now_utc", lambda: NOW)
    identity = create_application(flask_app, workflow)
    with flask_app.app_context():
        interview = interview_service.create_interview(
            workflow.user_id, identity, scheduled_at=NOW, interview_type="technical",
            notes="Bring a synthetic example.",
        )
    generate = Mock(side_effect=[question_set("Original question?"), question_set("Refreshed question?")])
    monkeypatch.setattr(ai_service, "interview_prep", generate)

    assert client.get("/tracker").status_code == 200
    ai_executor.run_next()
    original_inputs = generate.call_args.kwargs
    original_rows = rows(flask_app, AIAnalysis)
    page = client.get("/tracker")
    assert page.status_code == 200 and b"Original question?" in page.data
    assert not ai_executor.tasks

    def save_missing_skills(names):
        with flask_app.app_context():
            ai_analysis_service.save_analyses(workflow.user_id, identity, [
                dict(analysis_type="missing_skills", result={"missing": [{"skill": name} for name in names]}),
            ], now=NOW)

    if field in ("job_title", "company", "job_ad_text"):
        path = f"/applications/{identity}/edit"
        form = FORM | {"job_title": TITLE, "company": "Synthetic company", "job_ad_text": POSTED_AD,
                       field: changed_value, "csrf_token": csrf_token(path)}
        assert client.post(path, data=form).status_code == 302
    elif field in ("interview_type", "interview_notes"):
        path = f"/interviews/{interview['interview_id']}/edit"
        form = {"date": "2026-07-10", "time": "11:00", "interview_type": "technical",
                "notes": "Bring a synthetic example.", "csrf_token": csrf_token(path)}
        form["notes" if field == "interview_notes" else field] = changed_value
        assert client.post(path, data=form).status_code == 302
    elif field == "cv_text":
        with flask_app.app_context():
            profile_service.replace_cv(workflow.user_id, changed_value, [])
    elif field == "skills":
        add_skill(client, csrf_token, changed_value[0])
    else:
        save_missing_skills(changed_value[::-1])

    for _ in range(2):
        page = client.get("/tracker")
        assert page.status_code == 200 and b"Original question?" in page.data
    assert len(ai_executor.tasks) == 1
    ai_executor.run_next()
    assert generate.call_count == 2
    assert generate.call_args.kwargs == original_inputs | {field: changed_value}

    if field == "missing_skills":
        save_missing_skills(changed_value)  # The same gaps in a different order.
    page = client.get("/tracker")
    assert page.status_code == 200 and b"Refreshed question?" in page.data
    assert b"Original question?" not in page.data
    assert not ai_executor.tasks
    saved = rows(flask_app, AIAnalysis)
    assert {key: saved[key] for key in original_rows} == original_rows
    assert len([row for row in saved.values() if row["analysis_type"] == "interview_prep"]) == 2


def test_legacy_prep_fingerprint_refreshes_once_and_stores_only_a_digest(
    flask_app, client, workflow, ai_executor, monkeypatch,
):
    monkeypatch.setattr("tracker_data._now_utc", lambda: NOW)
    identity = create_application(flask_app, workflow)
    cv_text = "Synthetic private CV for fingerprint review"
    with flask_app.app_context():
        interview_service.create_interview(workflow.user_id, identity, scheduled_at=NOW, interview_type="technical")
        profile_service.replace_cv(workflow.user_id, cv_text, [])
        old_hash = ai_analysis_service.input_fingerprint(POSTED_AD, cv_text, [], "technical")
        saved = question_set("Previously cached question?").model_dump() | {"fingerprint": old_hash}
        ai_analysis_service.save_analyses(workflow.user_id, identity, [
            dict(analysis_type="interview_prep", result=saved),
        ], now=NOW)

    new_question = "<img src=x onerror=window.prepInjected=1> Refreshed question?"
    generate = Mock(return_value=question_set(new_question))
    monkeypatch.setattr(ai_service, "interview_prep", generate)
    for _ in range(2):
        response = client.get("/tracker")
        assert response.status_code == 200 and b"Previously cached question?" in response.data
    assert len(ai_executor.tasks) == 1
    ai_executor.run_next()

    result = latest(flask_app, workflow, identity)["interview_prep"]["result"]
    assert re.fullmatch(r"[0-9a-f]{16}", result["fingerprint"])
    assert result["fingerprint"] != old_hash
    assert cv_text not in json.dumps(result) and POSTED_AD not in json.dumps(result)
    for _ in range(2):
        response = client.get("/tracker")
        assert response.status_code == 200
        assert escape(new_question).encode() in response.data
        assert new_question.encode() not in response.data
        assert b"Previously cached question?" not in response.data
    generate.assert_called_once()
    assert not ai_executor.tasks


def test_failed_prep_refresh_keeps_previous_questions_and_displays_the_error(
    flask_app, client, csrf_token, workflow, ai_executor, monkeypatch,
):
    monkeypatch.setattr("tracker_data._now_utc", lambda: NOW)
    identity = create_application(flask_app, workflow)
    with flask_app.app_context():
        interview = interview_service.create_interview(
            workflow.user_id, identity, scheduled_at=NOW, interview_type="technical",
        )
    error = "<img src=x onerror=window.prepInjected=1> Synthetic provider unavailable"
    generate = Mock(side_effect=[question_set("Previously saved question?"), ai_service.AIServiceError(error)])
    monkeypatch.setattr(ai_service, "interview_prep", generate)
    insights(client, identity)
    ai_executor.run_next()
    original = rows(flask_app, AIAnalysis)

    path = f"/interviews/{interview['interview_id']}/notes"
    response = client.post(path, data={"notes": "Synthetic new notes", "csrf_token": csrf_token("/tracker")})
    assert response.status_code == 200
    assert b"Previously saved question?" in client.get("/tracker").data
    assert b"Previously saved question?" in insights(client, identity).data
    assert len(ai_executor.tasks) == 1
    ai_executor.run_next()

    tracker = client.get("/tracker")
    assert tracker.status_code == 200
    assert_message(tracker, f"Couldn't prepare practice questions: {error}")
    page = insights(client, identity)
    assert_message(page, f"Couldn't update the questions: {error}")
    for response in (tracker, page):
        assert escape(error).encode() in response.data
        assert error.encode() not in response.data
    assert b"Previously saved question?" in tracker.data and b"Previously saved question?" in page.data
    assert rows(flask_app, AIAnalysis) == original
    assert generate.call_count == 2 and not ai_executor.tasks


def test_interview_prep_currently_allows_general_questions_without_an_ad_or_profile(
    flask_app, client, workflow, ai_executor, monkeypatch,
):
    identity = create_application(flask_app, workflow, advert=None)
    generate = Mock(return_value=question_set("A general question?"))
    monkeypatch.setattr(ai_service, "interview_prep", generate)
    response = insights(client, identity)
    for text in (b"No job advert text yet", b"No CV yet", b"prep questions will be general"):
        assert text in response.data
    ai_executor.run_next()
    assert generate.call_args.kwargs["job_ad_text"] == ""
    assert generate.call_args.kwargs["skills"] == []
    assert generate.call_args.kwargs["interview_type"] is None
    assert b"A general question?" in insights(client, identity).data


@pytest.mark.parametrize(("output", "error", "message"), [
    ('{"questions":[{"category":"technical"}]}', None, ai_service.BAD_RESPONSE),
    (None, TimeoutError("Synthetic timeout"), ai_service.UNAVAILABLE),
    (None, RuntimeError("Synthetic outage"), ai_service.UNAVAILABLE),
], ids=["malformed", "timeout", "provider-failure"])
def test_interview_generation_failures_render_and_make_no_writes(
    flask_app, client, workflow, ai_executor, monkeypatch, output, error, message,
):
    identity = create_application(flask_app, workflow)
    fake = fake_interactions(monkeypatch, output=output, error=error)
    insights(client, identity)
    ai_executor.run_next()
    fake.assert_called_once()
    assert_message(insights(client, identity), f"Couldn't update the questions: {message}")
    assert rows(flask_app, AIAnalysis) == {}
    assert not ai_executor.tasks


def comparison(has_sql=False):
    return SkillComparison(requirements=[
        dict(skill="Python", importance="required", has_skill=True, evidence="Manual skill"),
        dict(skill="SQL", importance="required", has_skill=has_sql, evidence="Synthetic comparison"),
        dict(skill="Git", importance="nice_to_have", has_skill=True, evidence="Synthetic comparison"),
    ], advice=["Practise query planning."])


def add_skill(client, csrf_token, name):
    response = client.post("/profile/skills", data={"skill_name": name, "csrf_token": csrf_token("/profile")})
    assert (response.status_code, response.location) == (302, "/profile")


def test_comparison_saves_gaps_and_score_and_refreshes_changed_skills(
    flask_app, client, csrf_token, workflow, ai_executor, monkeypatch,
):
    identity = create_application(flask_app, workflow)
    add_skill(client, csrf_token, "Python")
    actual_compare = ai_service.compare_skills
    compare = Mock(side_effect=[comparison(), comparison(has_sql=True)])
    monkeypatch.setattr(ai_service, "compare_skills", compare)
    monkeypatch.setattr(ai_service, "interview_prep", Mock(return_value=question_set("Synthetic question?")))
    insights(client, identity)
    ai_executor.run_next()
    compare.assert_called_once_with(POSTED_AD, "", ["Python"])
    saved = latest(flask_app, workflow, identity)
    assert saved["cv_match"]["match_score"] == 60  # (2 + 1) / (2 + 2 + 1).
    assert [row["skill"] for row in saved["missing_skills"]["result"]["missing"]] == ["SQL"]
    assert saved["missing_skills"]["result"]["advice"] == ["Practise query planning."]
    assert saved["cv_match"]["result"]["fingerprint"] == saved["missing_skills"]["result"]["fingerprint"]
    page = insights(client, identity)
    assert b"Match score 60 percent" in page.data and b"Practise query planning." in page.data

    add_skill(client, csrf_token, "SQL")
    assert b"Updating" in insights(client, identity).data
    ai_executor.run_next()
    compare.assert_called_with(POSTED_AD, "", ["Python", "SQL"])
    refreshed = latest(flask_app, workflow, identity)
    assert refreshed["cv_match"]["match_score"] == 100
    assert refreshed["missing_skills"]["result"]["missing"] == []
    assert refreshed["cv_match"]["result"]["fingerprint"] != saved["cv_match"]["result"]["fingerprint"]
    assert b"Nothing missing." in insights(client, identity).data
    original = rows(flask_app, AIAnalysis)

    add_skill(client, csrf_token, "Linux")
    monkeypatch.setattr(ai_service, "compare_skills", actual_compare)
    fake = fake_interactions(monkeypatch, output='{"requirements":[{"importance":"invalid"}],"advice":[]}')
    insights(client, identity)
    ai_executor.run_next()
    fake.assert_called_once()
    page = insights(client, identity)
    assert_message(page, ai_service.BAD_RESPONSE)
    assert b"Match score 100 percent" in page.data
    assert rows(flask_app, AIAnalysis) == original


def test_no_requirements_is_persisted_without_a_score_or_retries(
    flask_app, client, csrf_token, workflow, ai_executor, monkeypatch,
):
    identity = create_application(flask_app, workflow)
    add_skill(client, csrf_token, "Python")
    compare = Mock(return_value=SkillComparison(requirements=[], advice=[]))
    monkeypatch.setattr(ai_service, "compare_skills", compare)
    monkeypatch.setattr(ai_service, "interview_prep", Mock(return_value=question_set("Synthetic prep?")))
    insights(client, identity)
    ai_executor.run_next()
    saved = latest(flask_app, workflow, identity)
    assert set(saved) == {"missing_skills", "interview_prep"}
    assert saved["missing_skills"]["match_score"] is None
    result = saved["missing_skills"]["result"]
    assert result["no_requirements"] is True and result["missing"] == result["advice"] == []
    page = insights(client, identity)
    assert_message(page, "The job advert doesn't list clear requirements to score against.")
    assert b"Match score 0 percent" not in page.data
    ai_executor.now += ai_jobs.FAILURE_PAUSE_SECONDS
    insights(client, identity)
    assert not ai_executor.tasks
    compare.assert_called_once()


def test_invalid_match_scores_are_rejected_before_persistence(flask_app, workflow):
    identity = create_application(flask_app, workflow)
    for score in (-1, 101):
        with flask_app.app_context(), pytest.raises(ai_analysis_service.AnalysisValidationError, match="0 to 100"):
            ai_analysis_service.save_analyses(workflow.user_id, identity, [
                dict(analysis_type="missing_skills", result={"missing": []}),
                dict(analysis_type="cv_match", result={}, match_score=score),
            ])
        assert rows(flask_app, AIAnalysis) == {}


@pytest.mark.parametrize("score", [-1, 101])
def test_out_of_range_provider_score_is_refused_without_analysis_writes(
    flask_app, client, csrf_token, workflow, ai_executor, monkeypatch, score,
):
    identity = create_application(flask_app, workflow)
    add_skill(client, csrf_token, "Python")
    initial = fake_interactions(monkeypatch, output=comparison().model_dump_json())
    monkeypatch.setattr(ai_service, "interview_prep", Mock(return_value=question_set("Synthetic prep?")))
    insights(client, identity)
    ai_executor.run_next()
    initial.assert_called_once()
    assert b"Match score 60 percent" in insights(client, identity).data
    original = rows(flask_app, AIAnalysis)
    assert {row["analysis_type"] for row in original.values()} == {"cv_match", "missing_skills", "interview_prep"}

    add_skill(client, csrf_token, "SQL")
    payload = comparison(has_sql=True).model_dump() | {"match_score": score}
    fake = fake_interactions(monkeypatch, output=json.dumps(payload))
    insights(client, identity)
    ai_executor.run_next()
    fake.assert_called_once()
    page = insights(client, identity)
    assert_message(page, f"Couldn't update the match score: {ai_service.BAD_RESPONSE}")
    assert b"Match score 60 percent" in page.data
    assert rows(flask_app, AIAnalysis) == original
    assert not ai_executor.tasks


@pytest.mark.parametrize("score", [0, 100])
def test_provider_score_boundaries_are_accepted_and_match_score_is_calculated_locally(
    flask_app, client, csrf_token, workflow, ai_executor, monkeypatch, score,
):
    identity = create_application(flask_app, workflow)
    add_skill(client, csrf_token, "Python")
    payload = comparison().model_dump() | {"match_score": score}
    fake = fake_interactions(monkeypatch, output=json.dumps(payload))
    monkeypatch.setattr(ai_service, "interview_prep", Mock(return_value=question_set("Synthetic prep?")))
    insights(client, identity)
    ai_executor.run_next()
    fake.assert_called_once()
    assert "match_score" not in fake.call_args.kwargs["response_format"]["schema"]["properties"]
    saved = latest(flask_app, workflow, identity)
    assert saved["cv_match"]["match_score"] == 60
    assert saved["missing_skills"]["match_score"] is None
    assert "match_score" not in saved["cv_match"]["result"]
    assert b"Match score 60 percent" in insights(client, identity).data
    assert not ai_executor.tasks


def test_comparison_rolls_back_both_flushed_rows_when_the_write_fails(
    flask_app, client, csrf_token, workflow, ai_executor, monkeypatch,
):
    identity = create_application(flask_app, workflow)
    add_skill(client, csrf_token, "Python")
    monkeypatch.setattr(ai_service, "compare_skills", Mock(return_value=comparison()))
    flushed = []

    def fail_after_flush(session, context):
        kinds = set(session.execute(select(AIAnalysis.analysis_type)).scalars())
        if kinds == {"missing_skills", "cv_match"}:
            flushed.extend(kinds)
            raise SQLAlchemyError("Synthetic failure after inserting the pair")

    insights(client, identity)
    event.listen(Session, "after_flush", fail_after_flush)
    try:
        ai_executor.run_next()
    finally:
        event.remove(Session, "after_flush", fail_after_flush)
    assert set(flushed) == {"missing_skills", "cv_match"}
    assert_message(insights(client, identity), "Could not save the AI result. Please try again.")
    assert rows(flask_app, AIAnalysis) == {}


def upload_cv(client, csrf_token, document):
    form = {"csrf_token": csrf_token("/profile")}
    if document is not None:
        form["cv"] = (BytesIO(document), "synthetic.pdf")
    response = client.post("/profile/cv", data=form)
    assert (response.status_code, response.location) == (302, "/profile")


def profile_snapshot(app):
    return rows(app, User), rows(app, UserSkill)


def test_cv_worker_refreshes_extracted_skills_and_preserves_normalised_manual_skills(
    flask_app, client, csrf_token, workflow, ai_executor, monkeypatch,
):
    add_skill(client, csrf_token, "  Caf\u00e9   Data  ")
    fake = fake_interactions(monkeypatch, output=json.dumps({
        "is_cv": True, "cv_text": "Synthetic original CV",
        "skills": ["CAFE DATA", "  Python  ", "python", "Old skill"],
    }))
    upload_cv(client, csrf_token, PDF)
    assert b"Reading your CV" in client.get("/profile").data
    ai_executor.run_next()
    fake.assert_called_once()
    profile = client.get("/profile")
    assert b"Synthetic original CV" in profile.data and b"CV saved. 2 skills found." in profile.data
    original_skills = rows(flask_app, UserSkill)
    assert {(row["skill_name"], row["source"]) for row in original_skills.values()} == {
        ("Caf\u00e9 Data", "manual"), ("Python", "ai_extracted"), ("Old skill", "ai_extracted"),
    }

    python_id, = [key for key, row in original_skills.items() if row["skill_name"] == "Python"]
    add_skill(client, csrf_token, "pYtHoN")
    promoted = rows(flask_app, UserSkill)
    assert promoted == original_skills | {python_id: original_skills[python_id] | {"source": "manual"}}

    add_skill(client, csrf_token, "  Data   Review  ")
    before_refresh = rows(flask_app, UserSkill)
    manual_rows = {key: row for key, row in before_refresh.items() if row["source"] == "manual"}
    assert {row["skill_name"] for row in manual_rows.values()} == {"Caf\u00e9 Data", "Python", "Data Review"}
    replacement = b"%PDF-1.4 synthetic replacement document"
    extracted_skills = ["cafe data", "PYTHON", "data review", "  New   Skill ", "new skill"]

    for document in (replacement, replacement):
        fake = fake_interactions(monkeypatch, output=json.dumps({
            "is_cv": True, "cv_text": "Synthetic replacement CV", "skills": extracted_skills,
        }))
        upload_cv(client, csrf_token, document)
        ai_executor.run_next()
        fake.assert_called_once()
        profile = client.get("/profile")
        assert b"Synthetic replacement CV" in profile.data and b"Synthetic original CV" not in profile.data
        assert b"CV saved. 1 skills found." in profile.data
        refreshed = rows(flask_app, UserSkill)
        assert {key: row for key, row in refreshed.items() if row["source"] == "manual"} == manual_rows
        extracted, = [row for row in refreshed.values() if row["source"] == "ai_extracted"]
        assert extracted["skill_name"] == "New Skill"
        assert rows(flask_app, User)[workflow.user_id]["cv_text"] == "Synthetic replacement CV"


def test_cv_errors_render_without_changing_existing_profile(
    flask_app, client, csrf_token, workflow, ai_executor, monkeypatch,
):
    with flask_app.app_context():
        profile_service.replace_cv(workflow.user_id, "Existing synthetic CV", ["Existing skill"])
    original = profile_snapshot(flask_app)

    for document, message in ((None, "Choose a file to upload."), (b"", "That file is empty."),
                              (b"not a pdf", "Upload your CV as a PDF file.")):
        upload_cv(client, csrf_token, document)
        assert_message(client.get("/profile"), message)
        assert profile_snapshot(flask_app) == original
        assert not ai_executor.tasks

    for output, error, message in (
        ('{"is_cv":false,"cv_text":"","skills":[]}', None, ai_service.FILE_NOT_CV),
        ('{"is_cv":true,"cv_text":[],"skills":[]}', None, ai_service.BAD_RESPONSE),
        (None, TimeoutError("Synthetic CV timeout"), ai_service.UNAVAILABLE),
        (None, RuntimeError("Synthetic CV failure"), ai_service.UNAVAILABLE),
    ):
        fake = fake_interactions(monkeypatch, output=output, error=error)
        upload_cv(client, csrf_token, PDF)
        ai_executor.run_next()
        fake.assert_called_once()
        assert_message(client.get("/profile"), f"Couldn't read your CV: {message}")
        assert profile_snapshot(flask_app) == original
        assert not ai_executor.tasks
