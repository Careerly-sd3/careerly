"""Cross-owner route checks against disposable MySQL."""
from collections import defaultdict, deque
from datetime import datetime, timedelta
from io import BytesIO
import json

import pytest
from sqlalchemy import select

from models import AIAnalysis, Company, Interview, JobApplication, User, UserSkill
from orm_db import operation_session
from services import ai_features, ai_jobs, ai_service, application_service, profile_service
from services.ai_prompts import CvExtraction, JobFields
from test_tracker_mysql import FORM, login, rows


pytestmark = pytest.mark.mysql
NOW = datetime(2026, 7, 9, 23)
MISSING_ID = 2147483647
JSON = {"Accept": "application/json"}


def private(label, field):
    return f"Private {label} {field}"


@pytest.fixture
def accounts(flask_app, two_users, monkeypatch):
    monkeypatch.setattr("tracker_data._now_utc", lambda: NOW)
    monkeypatch.setattr("services.dashboard_service._now_utc", lambda: NOW)
    monkeypatch.setattr(ai_features, "_now_utc", lambda: NOW)
    monkeypatch.setattr(ai_features, "_calls", defaultdict(deque))

    def block_provider():
        pytest.fail("An isolation test attempted to initialise the external AI client")

    def block_background_job(*args, **kwargs):
        pytest.fail("An isolation test attempted to start an uncontrolled AI worker")

    monkeypatch.setattr(ai_service, "_client", block_provider)
    monkeypatch.setattr(ai_jobs, "start", block_background_job)
    records = []
    for label, user in zip(("Alpha", "Bravo"), two_users, strict=True):
        with flask_app.app_context():
            application = application_service.create_application(
                user.user_id, company=private(label, "company"), job_title=private(label, "role"),
                opportunity_type="internship", job_ad_text=private(label, "advert"),
            )
            app_id = application["application_id"]
            application_service.update_notes(user.user_id, app_id, private(label, "application notes"))
            profile_service.replace_cv(user.user_id, private(label, "CV"), [private(label, "extracted skill")])
            profile_service.add_manual_skill(user.user_id, private(label, "manual skill"))
            with operation_session() as session:
                interview = Interview(application_id=app_id, scheduled_at=NOW + timedelta(hours=1),
                                      interview_type="phone", notes=private(label, "interview notes"),
                                      outcome="Pending")
                session.add_all([
                    interview,
                    AIAnalysis(application_id=app_id, analysis_type="interview_prep", created_at=NOW,
                               result_text=json.dumps({
                                   "questions": [{"category": "role", "question": private(label, "question"),
                                                  "why_asked": "Synthetic reason", "answer_tip": "Synthetic tip"}],
                                   "questions_to_ask": [],
                               })),
                ])
                session.flush()
                interview_id = interview.interview_id
        skills = rows(flask_app, UserSkill)
        skill_id, = [identity for identity, row in skills.items()
                     if row["user_id"] == user.user_id and row["source"] == "manual"]
        client = flask_app.test_client()
        login(client, user)
        page = client.get("/applications/new")
        assert page.status_code == 200
        with client.session_transaction() as session:
            token = session["_csrf_token"]
        records.append(dict(client=client, token=token, user=user.user_id, application=app_id,
                            interview=interview_id, skill=skill_id))
    return records


def snapshot(app):
    result = {}
    with app.app_context(), operation_session(read_only=True) as session:
        for model in (User, UserSkill, Company, JobApplication, Interview, AIAnalysis):
            table = model.__table__
            key, = table.primary_key.columns
            result[model] = {row[key.key]: dict(row)
                             for row in session.execute(select(table).order_by(key)).mappings()}
    return result


def bravo_snapshot(app, bravo):
    data = snapshot(app)
    owner = bravo["user"]
    application = bravo["application"]
    company = data[JobApplication][application]["company_id"]
    return {
        User: data[User][owner],
        UserSkill: [row for row in data[UserSkill].values() if row["user_id"] == owner],
        Company: data[Company][company],
        JobApplication: [row for row in data[JobApplication].values() if row["user_id"] == owner],
        Interview: [row for row in data[Interview].values() if row["application_id"] == application],
        AIAnalysis: [row for row in data[AIAnalysis].values() if row["application_id"] == application],
    }


def assert_private(response):
    assert b"Private Bravo" not in response.data


def request(actor, method, path, form):
    if method == "POST":
        return actor["client"].post(path, data=form | {"csrf_token": actor["token"]}, headers=JSON)
    return actor["client"].get(path)


def check_resource_routes(app, accounts, resource, operations):
    alpha, bravo = accounts
    baseline = snapshot(app)
    for method, path, form, owner_status in operations:
        foreign = request(alpha, method, path.format(bravo[resource]), form)
        assert snapshot(app) == baseline, (method, path)
        missing = request(alpha, method, path.format(MISSING_ID), form)
        assert foreign.status_code == missing.status_code == 404, (method, path)
        assert (foreign.content_type, foreign.data) == (missing.content_type, missing.data), (method, path)
        assert_private(foreign)

    # Run the same valid requests as a resource owner, after checking all refusals.
    protected = bravo_snapshot(app, bravo)
    for method, path, form, owner_status in operations:
        response = request(alpha, method, path.format(alpha[resource]), form)
        assert response.status_code == owner_status, (method, path)
        assert_private(response)
    assert bravo_snapshot(app, bravo) == protected


def test_application_routes_refuse_foreign_records(flask_app, accounts):
    prefix = "/applications/{}"
    interview_form = dict(date="2026-07-10", time="14:00", interview_type="phone")
    check_resource_routes(flask_app, accounts, "application", [
        ("GET", prefix + "/edit", {}, 200),
        ("GET", prefix + "/delete", {}, 200),
        ("GET", prefix + "/interviews/new", {}, 200),
        ("POST", prefix + "/edit", FORM, 302),
        ("POST", prefix + "/notes", {"notes": "Permitted owner note"}, 200),
        ("POST", prefix + "/status", {"status": "Applied"}, 200),
        ("POST", prefix + "/star", {"starred": "1"}, 200),
        ("POST", prefix + "/interviews/new", interview_form, 302),
        ("POST", prefix + "/delete", {}, 302),
    ])
    assert accounts[0]["application"] not in rows(flask_app, JobApplication)


def test_interview_routes_refuse_foreign_records(flask_app, accounts):
    prefix = "/interviews/{}"
    check_resource_routes(flask_app, accounts, "interview", [
        ("GET", prefix + "/edit", {}, 200),
        ("GET", prefix + "/delete", {}, 200),
        ("POST", prefix + "/edit", dict(date="2026-07-10", time="14:30", interview_type="technical"), 302),
        ("POST", prefix + "/notes", {"notes": "Permitted owner interview note"}, 200),
        ("POST", prefix + "/result", {"status": "Rejected"}, 302),
        ("POST", prefix + "/delete", {}, 302),
    ])
    alpha = accounts[0]
    assert alpha["interview"] not in rows(flask_app, Interview)
    assert rows(flask_app, JobApplication)[alpha["application"]]["status"] == "Rejected"


def test_stored_analysis_and_lists_only_render_owned_data(flask_app, accounts):
    alpha, bravo = accounts
    baseline = snapshot(flask_app)
    for actor, label, other in ((alpha, "Alpha", "Bravo"), (bravo, "Bravo", "Alpha")):
        for path, fields in (
            ("/tracker", ("role", "company", "application notes", "interview notes", "question")),
            ("/interviews", ("role", "company", "interview notes")),
            ("/dashboard", ("role", "company")),
            (f"/applications/{actor['application']}/analysis", ("role", "question")),
        ):
            response = actor["client"].get(path)
            assert response.status_code == 200, path
            for field in fields:
                assert private(label, field).encode() in response.data, (path, field)
            assert f"Private {other}".encode() not in response.data, path

    foreign = alpha["client"].get(f"/applications/{bravo['application']}/analysis")
    missing = alpha["client"].get(f"/applications/{MISSING_ID}/analysis")
    assert foreign.status_code == missing.status_code == 404
    assert (foreign.content_type, foreign.data) == (missing.content_type, missing.data)
    assert_private(foreign)
    assert snapshot(flask_app) == baseline


def test_profile_and_manual_skills_are_scoped_to_the_session(flask_app, accounts):
    alpha, bravo = accounts
    original = snapshot(flask_app)
    for actor, label, other in ((alpha, "Alpha", "Bravo"), (bravo, "Bravo", "Alpha")):
        page = actor["client"].get("/profile", query_string={"user_id": bravo["user"]})
        assert page.status_code == 200
        for field in ("CV", "manual skill", "extracted skill"):
            assert private(label, field).encode() in page.data
        assert f"Private {other}".encode() not in page.data

    route = "/profile/skills/{}/delete"
    foreign = request(alpha, "POST", route.format(bravo["skill"]), {})
    missing = request(alpha, "POST", route.format(MISSING_ID), {})
    assert foreign.status_code == missing.status_code == 404
    assert (foreign.content_type, foreign.data) == (missing.content_type, missing.data)
    assert_private(foreign)
    assert snapshot(flask_app) == original

    protected = bravo_snapshot(flask_app, bravo)
    response = request(alpha, "POST", "/profile/skills", {
        "user_id": bravo["user"], "skill_id": bravo["skill"], "skill_name": "Alpha added skill",
    })
    assert (response.status_code, response.location) == (302, "/profile")
    assert_private(response)
    assert bravo_snapshot(flask_app, bravo) == protected
    response = request(alpha, "POST", route.format(alpha["skill"]), {"user_id": bravo["user"]})
    assert (response.status_code, response.location) == (302, "/profile")
    assert_private(response)
    skills = rows(flask_app, UserSkill)
    assert alpha["skill"] not in skills
    assert {row["skill_name"] for row in skills.values() if row["user_id"] == alpha["user"]} == {
        private("Alpha", "extracted skill"), "Alpha added skill",
    }
    page = alpha["client"].get("/profile")
    assert page.status_code == 200
    assert b"Alpha added skill" in page.data
    assert_private(page)
    assert bravo_snapshot(flask_app, bravo) == protected


def test_cv_upload_uses_session_owner_and_prefill_does_not_write(flask_app, accounts, monkeypatch):
    alpha, bravo = accounts
    protected = bravo_snapshot(flask_app, bravo)
    pdf = b"%PDF-1.4 synthetic upload fixture"

    def extract(data, mime_type):
        assert (data, mime_type) == (pdf, "application/pdf")
        return CvExtraction(is_cv=True, cv_text="Alpha replacement CV", skills=["Alpha replacement skill"])

    def run_cv_job(key, work, **kwargs):
        assert key == ("cv", alpha["user"])
        assert work() == "CV saved. 1 skills found."

    monkeypatch.setattr(ai_service, "extract_cv", extract)
    monkeypatch.setattr(ai_jobs, "start", run_cv_job)
    response = request(alpha, "POST", "/profile/cv", {
        "cv": (BytesIO(pdf), "synthetic.pdf"), "user_id": bravo["user"],
    })
    assert (response.status_code, response.location) == (302, "/profile")
    assert_private(response)
    assert rows(flask_app, User)[alpha["user"]]["cv_text"] == "Alpha replacement CV"
    skills = rows(flask_app, UserSkill)
    assert {row["skill_name"] for row in skills.values() if row["user_id"] == alpha["user"]} == {
        private("Alpha", "manual skill"), "Alpha replacement skill",
    }
    assert bravo_snapshot(flask_app, bravo) == protected
    profile = alpha["client"].get("/profile")
    assert profile.status_code == 200
    assert b"Alpha replacement CV" in profile.data
    assert_private(profile)

    def extract_fields(text, today):
        assert text == "Synthetic request advert"
        return JobFields(job_title="Alpha suggested role")

    monkeypatch.setattr(ai_service, "extract_job_fields", extract_fields)
    original = snapshot(flask_app)
    response = request(alpha, "POST", "/applications/prefill", {
        "prefill_text": "Synthetic request advert", "application_id": bravo["application"], "user_id": bravo["user"],
    })
    assert response.status_code == 200
    assert b'Alpha suggested role' in response.data
    assert_private(response)
    assert snapshot(flask_app) == original
