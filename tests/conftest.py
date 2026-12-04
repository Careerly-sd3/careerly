"""Pytest selection and reusable real-MySQL Flask fixtures."""
from datetime import datetime
from pathlib import Path
import re
from uuid import uuid4

import pytest

from offline_tests import safe_test_environment


def pytest_addoption(parser):
    group = parser.getgroup("disposable MySQL")
    group.addoption("--mysql", action="store_true", help="run only real MySQL tests")
    group.addoption("--mysqld", help="path to the local MySQL server executable")
    group.addoption("--openssl", help="path to the local OpenSSL executable")


def pytest_configure(config):
    mysql = config.getoption("--mysql")
    if mysql:
        for option in ("--mysqld", "--openssl"):
            value = config.getoption(option)
            if not value or not Path(value).is_file():
                raise pytest.UsageError(f"--mysql requires {option} pointing to an existing executable")
    environment = safe_test_environment(offline=not mysql)
    environment.__enter__()
    config.add_cleanup(lambda: environment.__exit__(None, None, None))


def pytest_collection_modifyitems(config, items):
    mysql = config.getoption("--mysql")
    selected = [item for item in items if bool(item.get_closest_marker("mysql")) == mysql]
    deselected = [item for item in items if bool(item.get_closest_marker("mysql")) != mysql]
    config.hook.pytest_deselected(items=deselected)
    items[:] = selected


@pytest.fixture(scope="session")
def mysql_server(pytestconfig):
    from disposable_mysql import disposable_server

    mysqld = Path(pytestconfig.getoption("--mysqld")).resolve()
    openssl = Path(pytestconfig.getoption("--openssl")).resolve()
    with disposable_server(mysqld, openssl) as server:
        yield server


@pytest.fixture
def flask_app(mysql_server, monkeypatch):
    from disposable_mysql import ROOT, initial_table_definitions, verified_admin

    options, identity = mysql_server
    suffix = uuid4().hex
    schema = f"careerlytest{suffix}"
    username = f"test_{suffix[:24]}"
    password = uuid4().hex
    schema_created = user_created = False
    app = None
    try:
        with verified_admin(options, identity) as admin, admin.cursor() as cursor:
            cursor.execute(f"CREATE DATABASE `{schema}` CHARACTER SET utf8mb4 COLLATE utf8mb4_0900_ai_ci")
            schema_created = True
            cursor.execute(f"USE `{schema}`")
            cursor.execute("SELECT DATABASE()")
            if cursor.fetchone() != (schema,):
                raise RuntimeError("Temporary MySQL schema mismatch")
            for definition in initial_table_definitions():
                cursor.execute(definition)
            migration = ROOT / "database/migrations/002_application_follow_up_date.sql"
            cursor.execute(migration.read_text(encoding="utf-8"))
            cursor.execute(f"CREATE USER '{username}'@'localhost' IDENTIFIED BY %s REQUIRE SSL", (password,))
            user_created = True
            cursor.execute(f"GRANT SELECT, INSERT, UPDATE, DELETE ON `{schema}`.* TO '{username}'@'localhost'")

        environment = {
            "MYSQL_HOST": options["host"],
            "MYSQL_PORT": str(options["port"]),
            "MYSQL_DATABASE": schema,
            "MYSQL_USER": username,
            "MYSQL_PASSWORD": password,
            "MYSQL_SSL_CA": options["ssl_ca"],
        }
        for name, value in environment.items():
            monkeypatch.setenv(name, value)
        from app import app

        # The global Flask app uses this configuration only for the current test.
        monkeypatch.setitem(app.config, "TESTING", True)
        yield app
    finally:
        # A checked-in ORM connection still belongs to this test's schema.
        if app is not None:
            engine = app.extensions.pop("careerly_orm_engine", None)
            if engine is not None:
                engine.dispose()
        if schema_created:
            with verified_admin(options, identity) as admin, admin.cursor() as cursor:
                try:
                    cursor.execute(f"DROP DATABASE `{schema}`")
                finally:
                    if user_created:
                        cursor.execute(f"DROP USER '{username}'@'localhost'")


@pytest.fixture
def client(flask_app):
    return flask_app.test_client()


@pytest.fixture
def csrf_token(client):
    def read(path):
        response = client.get(path)
        assert response.status_code == 200
        token = re.search(rb'name="csrf_token" value="([^"]+)"', response.data)
        assert token is not None, f"No CSRF token rendered by {path}"
        return token[1].decode("ascii")

    return read


@pytest.fixture
def two_users(flask_app):
    from auth_fixtures import SYNTHETIC_PASSWORD
    from services.auth_service import create_user

    with flask_app.app_context():
        return tuple(create_user(dict(name=f"Synthetic {label}", email=f"{label}@example.invalid",
                                      password=SYNTHETIC_PASSWORD))
                     for label in ("owner", "other"))


@pytest.fixture
def applications(flask_app, two_users):
    from services.application_service import create_application

    with flask_app.app_context():
        return tuple(create_application(user.user_id, company="Synthetic company",
                                        job_title=f"Synthetic role {user.user_id}",
                                        opportunity_type="internship")
                     for user in two_users)


@pytest.fixture
def interviews(flask_app, two_users, applications):
    from services.interview_service import create_interview

    with flask_app.app_context():
        return tuple(create_interview(user.user_id, application["application_id"],
                                      scheduled_at=datetime(2026, 11, 29, 12), interview_type="online")
                     for user, application in zip(two_users, applications, strict=True))
