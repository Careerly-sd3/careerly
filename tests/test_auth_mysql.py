"""Authentication route contracts with committed rows in disposable MySQL."""
from urllib.parse import parse_qs, urlsplit

import pytest
from werkzeug.security import check_password_hash

from auth_fixtures import SYNTHETIC_PASSWORD
from db import get_db


pytestmark = pytest.mark.mysql
REGISTRATION = dict(name=" Synthetic Applicant ", email=" APPLICANT@EXAMPLE.INVALID ",
                    password=SYNTHETIC_PASSWORD, confirm_password=SYNTHETIC_PASSWORD)


def snapshot(app):
    with app.app_context(), get_db().cursor(dictionary=True, buffered=True) as cursor:
        rows = {}
        for table, key in (
            ("User", "user_id"), ("Company", "company_id"), ("JobApplication", "application_id"),
            ("Interview", "interview_id"), ("UserSkill", "user_skill_id"), ("AIAnalysis", "analysis_id"),
        ):
            cursor.execute(f"SELECT * FROM `{table}` ORDER BY `{key}`")
            rows[table] = cursor.fetchall()
        return rows


def assert_login_required(response, path):
    assert response.status_code == 302
    redirect = urlsplit(response.location)
    assert redirect.path == "/login"
    assert parse_qs(redirect.query)["next"] == [path]


def login(client, user, password=SYNTHETIC_PASSWORD):
    return client.post("/login", data={"email": user.email, "password": password})


def test_registration_persists_normalised_identity_and_password_hash(client, flask_app):
    response = client.post("/register", data=REGISTRATION)
    assert (response.status_code, response.location) == (302, "/login")
    user, = snapshot(flask_app)["User"]
    assert user["user_id"] > 0
    assert (user["name"], user["email"]) == ("Synthetic Applicant", "applicant@example.invalid")
    assert user["password_hash"] != REGISTRATION["password"]
    assert check_password_hash(user["password_hash"], REGISTRATION["password"])
    assert_login_required(client.get("/tracker"), "/tracker")


def test_duplicate_email_rejected_without_changing_existing_users(client, flask_app, two_users):
    original = snapshot(flask_app)
    response = client.post("/register", data=REGISTRATION | {"email": " OWNER@EXAMPLE.INVALID "})
    assert response.status_code == 400
    assert b"An account with this email already exists." in response.data
    assert snapshot(flask_app) == original


@pytest.mark.parametrize(("changes", "message"), [
    ({"confirm_password": "Different-synthetic-42!"}, b"Passwords do not match."),
    ({"email": "invalid-address"}, b"Please enter a valid email address."),
    ({"name": " "}, b"Enter your name."),
    ({"password": "short", "confirm_password": "short"}, b"Password must be at least 8 characters."),
], ids=["password-mismatch", "malformed-email", "blank-name", "short-password"])
def test_invalid_registration_preserves_database(client, flask_app, two_users, changes, message):
    original = snapshot(flask_app)
    response = client.post("/register", data=REGISTRATION | changes)
    assert response.status_code == 400
    assert message in response.data
    assert snapshot(flask_app) == original


def test_correct_password_grants_authenticated_access(client, two_users, applications):
    owner, _ = two_users
    response = login(client, owner)
    assert (response.status_code, response.location) == (302, "/tracker")
    with client.session_transaction() as session:
        assert session["_user_id"] == str(owner.user_id)
    assert client.get("/tracker").status_code == 200


def test_incorrect_password_leaves_client_anonymous_and_records_unchanged(client, flask_app, two_users):
    original = snapshot(flask_app)
    response = login(client, two_users[0], password="Incorrect-test-only-42!")
    assert response.status_code == 401
    assert b"Email or password is incorrect." in response.data
    assert_login_required(client.get("/tracker"), "/tracker")
    assert snapshot(flask_app) == original


def test_logout_revokes_access(client, flask_app, two_users, csrf_token):
    assert login(client, two_users[0]).status_code == 302
    token = csrf_token("/tracker")
    original = snapshot(flask_app)
    response = client.post("/logout", data={"csrf_token": token})
    assert (response.status_code, response.location) == (302, "/")
    with client.session_transaction() as session:
        assert "_user_id" not in session
        assert "_csrf_token" not in session
    assert_login_required(client.get("/tracker"), "/tracker")
    assert_login_required(client.post("/applications/new", data={"csrf_token": token}), "/applications/new")
    assert snapshot(flask_app) == original


@pytest.mark.parametrize("data", [{}, {"csrf_token": "invalid-test-token"}], ids=["missing", "invalid"])
def test_logout_csrf_rejection_preserves_session_and_records(client, flask_app, two_users, csrf_token, data):
    assert login(client, two_users[0]).status_code == 302
    token = csrf_token("/tracker")
    original = snapshot(flask_app)
    response = client.post("/logout", data=data)
    assert response.status_code == 400
    assert b"Missing or invalid CSRF token" in response.data
    with client.session_transaction() as session:
        assert session["_user_id"] == str(two_users[0].user_id)
        assert session["_csrf_token"] == token
    assert client.get("/tracker").status_code == 200
    assert snapshot(flask_app) == original


def test_anonymous_pages_and_actions_require_login(client, flask_app, applications, interviews):
    application = applications[0]["application_id"]
    interview = interviews[0]["interview_id"]
    # A matching session token isolates the authentication decision.
    with client.session_transaction() as session:
        session["_csrf_token"] = "anonymous-test-token"
    original = snapshot(flask_app)
    for path in ("/dashboard", "/tracker", "/interviews", f"/applications/{application}/edit",
                 f"/interviews/{interview}/edit", "/profile"):
        assert_login_required(client.get(path), path)

    for path, form in (
        ("/applications/new", dict(company="Synthetic new company", job_title="Synthetic new role",
                                  opportunity_type="internship", status="Saved")),
        (f"/applications/{application}/delete", {}),
        (f"/interviews/{interview}/notes", {"notes": "Anonymous change"}),
        (f"/interviews/{interview}/delete", {}),
    ):
        assert_login_required(client.post(path, data=form | {"csrf_token": "anonymous-test-token"}), path)
    assert snapshot(flask_app) == original
