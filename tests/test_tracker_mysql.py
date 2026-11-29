"""Tracker and Dashboard routes backed by disposable MySQL."""
from datetime import date, datetime, timedelta
import json
import re
from unittest.mock import patch

from flask import template_rendered
import pytest
from sqlalchemy import select

from auth_fixtures import SYNTHETIC_PASSWORD
from models import AIAnalysis, Company, Interview, JobApplication
from orm_db import operation_session
from services import application_service, dashboard_service, interview_service


pytestmark = pytest.mark.mysql
NOW = datetime(2026, 7, 9, 23)  # Midnight in Dublin.
FORM = dict(company="Synthetic Labs", job_title="Junior Developer", opportunity_type="internship",
            status="Saved", work_type="hybrid", location="Dublin", job_url="https://example.invalid/role",
            salary_text="Synthetic salary", job_ad_text="Synthetic advert", closing_date="2026-07-13",
            applied_at="")


def login(client, user):
    response = client.post("/login", data=dict(email=user.email, password=SYNTHETIC_PASSWORD))
    assert (response.status_code, response.location) == (302, "/tracker")


@pytest.fixture
def owner_client(client, two_users, monkeypatch):
    monkeypatch.setattr("tracker_data._now_utc", lambda: NOW)
    login(client, two_users[0])
    return client


def rows(app, model):
    table = model.__table__
    primary_key, = table.primary_key.columns
    with app.app_context(), operation_session(read_only=True) as session:
        return {row[primary_key.key]: dict(row)
                for row in session.execute(select(table).order_by(primary_key)).mappings()}


def test_add_view_and_edit_persist_application(owner_client, csrf_token, flask_app, two_users):
    path = "/applications/new"
    response = owner_client.post(path, data=FORM | {"csrf_token": csrf_token(path)})
    assert (response.status_code, response.location) == (302, "/tracker")
    (identity, created), = rows(flask_app, JobApplication).items()
    assert created["user_id"] == two_users[0].user_id
    expected = {key: value for key, value in FORM.items() if key != "company"}
    expected.update(applied_at=None, closing_date=date(2026, 7, 13))
    assert {key: created[key] for key in expected} == expected
    assert rows(flask_app, Company)[created["company_id"]]["name"] == "Synthetic Labs"

    tracker = owner_client.get("/tracker")
    assert tracker.status_code == 200
    assert b"Junior Developer" in tracker.data
    details = tracker.data.split(f'id="details-{identity}"'.encode(), 1)[1].split(b"</tr>", 1)[0]
    assert b"<dd>Dublin</dd>" in details
    assert b'href="https://example.invalid/role"' in details

    path = f"/applications/{identity}/edit"
    edited = FORM | {"job_title": "Platform Developer", "location": "Galway", "status": "Applied",
                     "applied_at": "2026-07-10", "job_ad_text": "Revised synthetic advert"}
    response = owner_client.post(path, data=edited | {"csrf_token": csrf_token(path)})
    assert (response.status_code, response.location) == (302, "/tracker")
    saved = rows(flask_app, JobApplication)[identity]
    assert saved == created | {
        "job_title": "Platform Developer", "location": "Galway", "status": "Applied",
        "applied_at": date(2026, 7, 10), "job_ad_text": "Revised synthetic advert",
        "updated_at": saved["updated_at"],
    }
    reopened = owner_client.get(path)
    assert reopened.status_code == 200
    assert b'value="Platform Developer"' in reopened.data
    assert b'name="applied_at" type="date" value="2026-07-10"' in reopened.data


def test_required_fields_retain_input_and_do_not_write(owner_client, csrf_token, flask_app, applications):
    original_apps = rows(flask_app, JobApplication)
    original_companies = rows(flask_app, Company)
    identity = applications[0]["application_id"]
    for path, changes, errors in (
        ("/applications/new", {"company": ""}, {"company": b"Enter the company name."}),
        (f"/applications/{identity}/edit", {"job_title": "", "opportunity_type": ""},
         {"job_title": b"Enter the job title.", "opportunity_type": b"Choose"}),
    ):
        response = owner_client.post(path, data=FORM | changes | {
            "location": "Retained synthetic location", "csrf_token": csrf_token(path),
        })
        assert response.status_code == 400
        for field, message in errors.items():
            assert f'id="application-{field}-error" class="auth-error">'.encode() + message in response.data
        assert b'value="Retained synthetic location"' in response.data
        assert b"Synthetic advert" in response.data
        assert rows(flask_app, JobApplication) == original_apps
        assert rows(flask_app, Company) == original_companies


def test_interview_edit_and_delete_preserve_sibling(owner_client, csrf_token, flask_app, applications):
    parent = applications[0]["application_id"]
    path = f"/applications/{parent}/interviews/new"
    form = {"date": "2026-07-10", "time": "14:00", "interview_type": "phone"}
    for notes in ("First synthetic interview", "Second synthetic interview"):
        response = owner_client.post(path, data=form | {"notes": notes, "csrf_token": csrf_token(path)})
        assert (response.status_code, response.location) == (302, "/interviews")

    original = rows(flask_app, Interview)
    (first_id, first), (sibling_id, sibling) = original.items()
    assert first["application_id"] == sibling["application_id"] == parent
    assert first["notes"] == "First synthetic interview"
    assert sibling["notes"] == "Second synthetic interview"
    assert first["scheduled_at"] == sibling["scheduled_at"] == datetime(2026, 7, 10, 13)
    assert first["interview_type"] == sibling["interview_type"] == "phone"

    path = f"/interviews/{first_id}/edit"
    response = owner_client.post(path, data=form | {
        "time": "15:30", "interview_type": "technical", "outcome": "Passed",
        "notes": "Edited synthetic interview", "csrf_token": csrf_token(path),
    })
    assert (response.status_code, response.location) == (302, "/interviews")
    assert rows(flask_app, Interview) == original | {first_id: first | {
        "scheduled_at": datetime(2026, 7, 10, 14, 30), "interview_type": "technical",
        "outcome": "Passed", "notes": "Edited synthetic interview",
    }}

    path = f"/interviews/{first_id}/delete"
    response = owner_client.post(path, data={"csrf_token": csrf_token(path)})
    assert (response.status_code, response.location) == (302, "/interviews")
    assert rows(flask_app, Interview) == {sibling_id: sibling}


@pytest.fixture
def related_records(flask_app, two_users):
    """Seed valid persisted children for two applications without a provider."""
    with flask_app.app_context():
        applications = [
            application_service.create_application(
                user.user_id, company=company, job_title="Synthetic role", opportunity_type="internship",
            )
            for user, company in zip(two_users, ("Target company", "Surviving company"), strict=True)
        ]
    with flask_app.app_context(), operation_session() as session:
        for application, count in zip(applications, (2, 1), strict=True):
            identity = application["application_id"]
            for offset in range(count):
                session.add(Interview(
                    application_id=identity, scheduled_at=NOW + timedelta(days=offset),
                    interview_type="phone", notes=f"Synthetic interview {offset}", outcome="Pending",
                ))
            for kind, payload, score in (
                ("interview_prep", {
                    "questions": [{"category": "role", "question": "Synthetic question?",
                                   "why_asked": "Assess experience.", "answer_tip": "Give an example."}],
                    "questions_to_ask": ["How is success measured?"],
                    "interview_type": "phone", "fingerprint": "synthetic-fixture",
                }, None),
                ("cv_match", {
                    "requirements": [{"skill": "Python", "importance": "required",
                                      "has_skill": True, "evidence": "Synthetic project"}],
                    "advice": ["Describe the project."], "fingerprint": "synthetic-fixture",
                }, 100),
            ):
                session.add(AIAnalysis(application_id=identity, analysis_type=kind,
                                       result_text=json.dumps(payload), match_score=score, created_at=NOW))

    return [application["application_id"] for application in applications]


def test_application_delete_cascades_children_and_keeps_unrelated_rows(
    owner_client, csrf_token, flask_app, related_records,
):
    target, survivor = related_records
    original_apps = rows(flask_app, JobApplication)
    original_companies = rows(flask_app, Company)
    original_interviews = rows(flask_app, Interview)
    original_analyses = rows(flask_app, AIAnalysis)
    assert [row["application_id"] for row in original_interviews.values()] == [target, target, survivor]
    assert [row["application_id"] for row in original_analyses.values()] == [target, target, survivor, survivor]

    path = f"/applications/{target}/delete"
    response = owner_client.post(path, data={"csrf_token": csrf_token(path)})
    assert (response.status_code, response.location) == (302, "/tracker")
    assert rows(flask_app, JobApplication) == {survivor: original_apps[survivor]}
    assert rows(flask_app, Company) == original_companies
    for model, original in ((Interview, original_interviews), (AIAnalysis, original_analyses)):
        assert rows(flask_app, model) == {
            identity: row for identity, row in original.items() if row["application_id"] == survivor
        }
    tracker = owner_client.get("/tracker")
    assert tracker.status_code == 200
    assert b"Application deleted, along with 2 interviews." in tracker.data
    assert f'id="details-{target}"'.encode() not in tracker.data


def test_tracker_filters_persisted_records_and_retains_selection(owner_client, flask_app, two_users):
    owner, other = two_users
    with flask_app.app_context():
        first, saved, analyst, works, unstarred, _ = [
            application_service.create_application(
                user.user_id, company=company, job_title=role, status=status, opportunity_type="internship",
            )["application_id"]
            for user, company, role, status in (
                (owner, "Synthetic Labs", "Developer", "Applied"),
                (owner, "Synthetic Labs", "Developer", "Saved"),
                (owner, "Synthetic Labs", "Analyst", "Applied"),
                (owner, "Synthetic Works", "Developer", "Applied"),
                (owner, "Synthetic Labs", "Developer", "Applied"),
                (other, "Synthetic Labs", "Developer", "Applied"),
            )
        ]
        application_service.set_starred(owner.user_id, first, True, now=NOW)

    def lookup(expected, **query):
        response = owner_client.get("/tracker", query_string=query)
        assert response.status_code == 200
        assert [int(value) for value in re.findall(rb'id="details-(\d+)"', response.data)] == expected
        return response.data

    lookup([first, saved, analyst, works, unstarred])
    lookup([first, analyst, works, unstarred], status="Applied")
    lookup([first, unstarred], company="Synthetic Labs", role="Developer", status="Applied")
    html = lookup([first], company="Synthetic Labs", role="Developer", status="Applied", starred="1")
    for value in ("Synthetic Labs", "Developer", "Applied"):
        assert f'value="{value}" selected'.encode() in html
    assert re.search(rb'name="starred"[^>]+\bchecked\b', html)
    assert b"No applications match these filters." in lookup([], company="Synthetic Works", status="Saved")


def dashboard_context(app, client):
    rendered = []

    def capture(sender, template, context, **kwargs):
        rendered.append((template.name, context))

    with template_rendered.connected_to(capture, app):
        response = client.get("/dashboard")
    assert response.status_code == 200
    (name, context), = rendered
    assert name == "dashboard.html"
    return context


def test_dashboard_computes_owner_statistics_and_zero_case(owner_client, flask_app, two_users, monkeypatch):
    monkeypatch.setattr(dashboard_service, "_now_utc", lambda: NOW)
    owner, other = two_users
    with flask_app.app_context():
        ids = [
            application_service.create_application(
                owner.user_id, company=company, job_title=f"Synthetic {status} role",
                status=status, work_type=work_type, applied_at=applied_at, opportunity_type="internship",
            )["application_id"]
            for status, company, work_type, applied_at in (
                ("Saved", "Synthetic Labs", None, None),
                ("Applied", "Synthetic Labs", "remote", "2026-07-06"),
                ("Interview", "Synthetic Labs", "remote", "2026-07-08"),
                ("Offer", "Synthetic Works", "hybrid", "2026-04-01"),
                ("Rejected", "Synthetic Works", "hybrid", "2026-07-09"),
                ("Withdrawn", "Synthetic Labs", None, None),
            )
        ]
        upcoming = interview_service.create_interview(
            owner.user_id, ids[2], scheduled_at=NOW, interview_type="online",
        )["interview_id"]
        interview_service.create_interview(
            owner.user_id, ids[2], scheduled_at=NOW - timedelta(days=1), interview_type="phone", outcome="Passed",
        )

    empty_client = flask_app.test_client()
    login(empty_client, other)
    with patch.object(dashboard_service, "datetime", wraps=datetime) as calendar_clock:
        calendar_clock.now.return_value = NOW
        empty = dashboard_context(flask_app, empty_client)
        with flask_app.app_context():
            foreign = application_service.create_application(
                other.user_id, company="Foreign company", job_title="Foreign role",
                opportunity_type="internship", status="Offer", work_type="onsite", applied_at="2026-07-08",
            )
            interview_service.create_interview(
                other.user_id, foreign["application_id"], scheduled_at=NOW, interview_type="technical",
            )
        data = dashboard_context(flask_app, owner_client)

    assert [empty[key] for key in ("total_applications", "total_interviews", "offers", "offer_rate")] == [0, 0, 0, 0]
    assert empty["response_rate"] == {"responded": 0, "total": 0, "rate": 0}
    assert all(row["count"] == 0 for row in empty["status_data"] + empty["interview_outcomes"])
    assert all(empty[key] == [] for key in (
        "upcoming", "awaiting_results", "recent_applications", "apps_per_week",
        "top_companies", "work_type_breakdown", "interview_types",
    ))
    assert [data[key] for key in ("total_applications", "total_interviews", "offers", "offer_rate")] == [6, 2, 1, 17]
    assert data["response_rate"] == {"responded": 3, "total": 5, "rate": 60}
    assert {row["status"]: row["count"] for row in data["status_data"]} == {
        "Saved": 1, "Applied": 1, "Interview": 1, "Offer": 1, "Rejected": 1, "Withdrawn": 1,
    }
    assert {row["outcome"]: row["count"] for row in data["interview_outcomes"]} == {
        "Passed": 1, "Failed": 0, "Pending": 1,
    }
    assert {row["interview_type"]: row["cnt"] for row in data["interview_types"]} == {"online": 1, "phone": 1}
    assert data["top_companies"] == [{"company": "Synthetic Labs", "cnt": 4}, {"company": "Synthetic Works", "cnt": 2}]
    assert {row["work_type"]: row["cnt"] for row in data["work_type_breakdown"]} == {
        "Unspecified": 2, "remote": 2, "hybrid": 2,
    }
    assert data["apps_per_week"] == [{"yw": 202628, "week_start": date(2026, 7, 6), "cnt": 3}]
    assert [row["application_id"] for row in data["recent_applications"]] == ids[::-1]
    assert [row["interview_id"] for row in data["upcoming"]] == [upcoming]
    assert data["upcoming"][0]["scheduled_at"].date() == date(2026, 7, 10)
