# CAR-77 local demonstration in VS Code

The user reports that the lecturer replaced the public-hosting requirement
with a repeatable demonstration from VS Code. This guide covers the revised
local scope. Public hosting was outside this verification.

## Set up the workspace

Open the repository folder in VS Code and open a **PowerShell** terminal at its
root. Use Python **3.13** as recorded in [.python-version](../.python-version).
Validation used Python 3.13.7. Create the virtual environment once and select
its interpreter in VS Code. Use the interpreter directly so activation and
its PowerShell execution policy are optional.

```powershell
py -3.13 -m venv .venv
.\.venv\Scripts\python.exe -m pip install -r requirements.txt
if (-not (Test-Path -LiteralPath .env)) { Copy-Item .env.example .env }
```

If the Windows Python launcher is unavailable, confirm
`python --version` reports 3.13 and
use `python -m venv .venv`. Keep `.env`, the CA file, and passwords private.
Existing process environment variables take precedence over `.env`.

| Variable | Local demo setting |
| --- | --- |
| `SECRET_KEY` | Non-empty, privately generated random signing secret. Keep it stable between demo runs. |
| `MYSQL_HOST`, `MYSQL_PORT` | Intended MySQL server and actual port. For an isolated demo, use the local loopback endpoint. The host must match a name or IP in the server certificate. |
| `MYSQL_DATABASE`, `MYSQL_USER`, `MYSQL_PASSWORD` | Demo schema and dedicated account with schema-scoped SELECT, INSERT, UPDATE and DELETE. Use the account's private password. |
| `MYSQL_SSL_CA` | Absolute path to the PEM CA that signed the selected server's certificate. Forward slashes work on Windows. The driver verifies the certificate chain and server identity and requires TLS. |
| `SECURE_COOKIES` | `0` for the HTTP loopback demo. |
| `GEMINI_API_KEY`, `GEMINI_MODEL` | Leave both empty or unset for the isolated demo. A configured API key enables calls to Google's Gemini API when eligible AI flows run. |

Flask listens locally but connects to the configured MySQL server. Pointing it
at a shared host would make login, Tracker and other requests use that host.
There is no automatic switch to a local database. Configure local MySQL and
leave Gemini unset to avoid external database and AI calls. The browser
still loads Bootstrap and icons from a CDN, so an offline browser may lose
some styling and controls. Fake-provider AI coverage is available through
the automated tests below.

## Prepare the isolated database

Use an isolated MySQL 8.4 instance on loopback with TLS enabled. Configure the
server certificate with a SAN for the actual host, such as IP `127.0.0.1` or
DNS `localhost`, and use its signing CA PEM in `MYSQL_SSL_CA`. Keep the
server's data directory between demos if you want to reuse records.

For a fresh, empty local instance only, verify the host and port in Workbench,
create the `careerly` schema with `utf8mb4` and `utf8mb4_0900_ai_ci`, then
apply [001](../database/migrations/001_initial_schema.sql) followed by
[002](../database/migrations/002_application_follow_up_date.sql) once. Migration
001 contains `USE careerly`, so check that the connection is local before
executing it. Use a schema-management account for setup and a separate
TLS-required app account for the demo. For an existing local schema, inspect
it first and use the read-only checks in the [MySQL guide](database/mysql-setup.md).
The app does not run schema migrations at startup.

After confirming the terminal resolves to that local server:

```powershell
.\.venv\Scripts\python.exe -m flask --app app:app db-check
```

This checks the selected schema and negotiated TLS cipher. Use
`.\.venv\Scripts\python.exe db_check.py` for read-only schema metadata,
including the six tables and the nullable `JobApplication.follow_up_date`
column added by migration 002.

## Start, demonstrate, and restart

Run this exact command in the VS Code terminal:

```powershell
.\.venv\Scripts\python.exe -m flask --app app:app --no-debug run --host 127.0.0.1 --port 5000
```

Open <http://127.0.0.1:5000>. Press **Ctrl+C** in that terminal to stop
Flask and rerun the same command to restart. Keep the same MySQL instance,
schema and data directory running for a restart-persistence check.

Register `careerly-demo@example.invalid` with a locally generated password
using **Register**, then sign in and create the following fictional records
in Tracker. Use dates relative to the demo day in Europe/Dublin.

| Application | Suggested details |
| --- | --- |
| Demo Cedar Labs — Developer Intern | Saved, starred, deadline tomorrow. |
| Demo Lark Studio — Junior Developer | Applied today, with a synthetic note. |
| Demo Slate Works — Data Analyst Intern | Interview status with an online interview two days out. |

Add Python and SQL as manual skills in Profile. Show the styled welcome page,
sign in, demonstrate Tracker status/company filters and the deadline badge,
and verify the Dashboard counts and upcoming interview. Stop and restart
Flask, then sign in again and check that the same rows and counts survive.
Create the accounts and data only in the isolated local schema. If a previous
demo already populated that schema, sign in and reuse the records.

## Troubleshooting

| Symptom | Check |
| --- | --- |
| Missing Flask or another import | Run the dependency installation with the same `.venv` interpreter used to start the app. |
| `SECRET_KEY must be configured` | Supply a private non-empty key in the root `.env` or process environment. Check for an empty overriding variable or dotenv being disabled. |
| Port 5000 already in use | Stop the existing demo server or choose an unused port and open the matching loopback URL. |
| Database unavailable or login shows a service error | Verify the configured host, port, user, password, schema and grants. Run `db-check` against the confirmed local endpoint. The welcome page can load before a database connection is needed. |
| TLS verification error | Check the CA file path and PEM contents, verify the selected host matches the server certificate, and confirm the server has TLS enabled. |
| Login redirects back unexpectedly | For HTTP loopback, use `SECURE_COOKIES=0`, a stable signing key, and the same host in the browser throughout. |
| Tracker fails while connectivity passes | Verify the six-table schema and migration 002 metadata. Inspect before considering any migration on the local instance. |

## Automated checks

Run the existing [README automated test commands](../README.md#automated-tests)
from the repo root after installing `requirements-dev.txt`. Offline pytest
blocks network calls. Disposable MySQL pytest and the legacy runner start their
own loopback servers using `mysqld` and OpenSSL. The MySQL AI workflow tests
use fake providers. These tests are separate from the settings in your demo
`.env`.
