# Careerly

Careerly is a small Flask web app for a career-focused landing page / dashboard.

## Features

- Simple Flask app structure
- Bootstrap-based UI

## Run locally

1. Create and activate a virtual environment
   ```bash
   python -m venv .venv
   .venv/scripts/activate
   ```
2. Install dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Duplicate .env.example, rename to .env and fill all required fields.
   A private, non-empty `SECRET_KEY` is required for startup; no fallback is provided.
4. Start the app:
   ```bash
   flask run --debug
   ```
5. Open http://127.0.0.1:5000

## Automated tests

From the repository root with the virtual environment activated:

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
python tests/offline_tests.py
```

Pytest collects the existing unittest suite by default and deselects the real
MySQL tests. The standalone unittest command applies the same offline safeguards.
Both use a synthetic Flask secret, disable dotenv loading and block Python
socket connections and DNS lookups.

### Disposable MySQL integration tests

Install MySQL Server 8.0 or 8.4 (with `mysqld`), and OpenSSL with support for
`req -addext`. The process needs permission to initialise a temporary data
directory and listen on a free IPv4 loopback port. With both executables on PATH:

```powershell
$mysqld = (Get-Command mysqld).Source
$openssl = (Get-Command openssl).Source
python -m pytest -q tests --mysql --mysqld "$mysqld" --openssl "$openssl"
```

For executables outside PATH, assign their absolute paths to the two variables.
For example, a default Git for Windows installation can supply OpenSSL with
`$openssl = "C:/Program Files/Git/usr/bin/openssl.exe"`.
The pytest command selects only MySQL tests and exits with an error if a prerequisite
is missing or the instance cannot start. It starts a fresh server with verified
TLS and a UUID read from its new data directory. Each test gets a fresh schema
and a user with data access scoped to that schema. The harness verifies the
server before creating or dropping a schema, then shuts it down at the end.
The Flask client uses the application's normal CSRF validation. Authentication
tests cover CSRF rejection on logout. Login and registration lack CSRF
protection on the pre-existing application baseline, so their tests cover
credentials and persistence only.

The earlier standalone MySQL checks are available with the same tools:

```powershell
python tests/integration_mysql.py --run-disposable --mysqld "$mysqld" --openssl "$openssl"
```

## Project structure

- `app.py` — Flask application
- `templates/` — HTML pages
- `static/` — CSS and frontend assets
- `services/` - persistent authentication and interview data access
- `certs/` — public CA certificate for database connection
- `db.py` - shared mysql-connector-python connection with verified TLS
- `db_check.py` - optional read-only connection/schema diagnostic using the same helper
- `.env.example` — template for required environment variables

## Database design

See the proposed [database design](docs/database/database-design.md) for CAR-2.

## AI features

CV upload and skills (Profile), filling the application form from a job ad, match score,
missing skills and interview prep (CAR-80 to CAR-85) use Google Gemini. Set `GEMINI_API_KEY`
in `.env` to enable them; without it the app runs and the AI buttons are disabled.
How it works, routes and how to test: [AI features](docs/ai/ai-features.md).

## Database connection and authentication

Use `SECRET_KEY` and the six `MYSQL_*` settings in `.env.example`; there is no
separate `DB_*` configuration. Authentication, application notes, interviews and
Tracker reads use operation-scoped SQLAlchemy. Tracker shares one read transaction
for its application and interview queries; the connector adapter remains for diagnostics. See the
[ORM migration rules](docs/database/sqlalchemy-migration.md) and
[MySQL setup](docs/database/mysql-setup.md).
Registration, login and Flask-Login user loading use the existing MySQL `User`
table through mapped SQLAlchemy queries and the existing plain User adapter.
Authentication has local mocked and disposable MySQL coverage. User-reported interview browser results
are linked below; comprehensive hosted authentication testing is not claimed.
Owned applications on Tracker open the reusable Add interview form; the listing
is on the authenticated Interviews page. Saves use the
owner-scoped service. Interview editing, outcomes and confirmed deletion use the
same ownership and CSRF protections. User-reported browser checks and remaining verification limits are recorded below. See
[interview flow and manual checks](docs/interviews/add-interview.md).
Do not rerun migration 001 or create tables on application startup.

## Protected page logic

Pages that show user data are @login_required
Public pages are >>> welcome, login & register (shown to visitors)
Cookie settings have been configured in `app.py`
