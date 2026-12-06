# Careerly

Careerly is a small Flask web app for a career-focused landing page / dashboard.

## Features

- Simple Flask app structure
- Bootstrap-based UI

## Run locally

Follow the [CAR-77 VS Code demonstration guide](docs/local-demo.md) to set up
Python 3.13, dependencies, and a private MySQL configuration. From the repo root
in the VS Code PowerShell terminal, start Flask with:

```powershell
.\.venv\Scripts\python.exe -m flask --app app:app --no-debug run --host 127.0.0.1 --port 5000
```

Open <http://127.0.0.1:5000>. Press Ctrl+C in the terminal to stop Flask.
Local Flask uses the MySQL and optional Gemini settings you provide. For an
isolated demo, configure a local TLS MySQL instance and leave Gemini unset.

## Automated tests

From the repository root with the virtual environment activated:

```powershell
python -m pip install -r requirements-dev.txt
python -m pytest -q
python tests/offline_tests.py
```

GitHub Actions runs the same offline suite with coverage on every pull request
and push to `main` ([ci.yml](.github/workflows/ci.yml)). The run fails if any test
fails or total coverage drops below the floor in `.coveragerc`. Locally:

```powershell
python -m coverage run -m pytest -q
python -m coverage report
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
and a user with data access scoped to that schema. The harness disposes of the
test's ORM connection pool before dropping its schema, verifies the server
before schema changes, and shuts it down at the end.
The Flask client uses the application's normal CSRF validation. Authentication
[tests](tests/test_auth_mysql.py) cover registration, duplicate email,
password mismatch, a verifiable stored hash, valid and invalid login, logout,
CSRF rejection on logout, and protected page and action access. Login and
registration tests cover credentials and persistence because those routes
currently have no CSRF check.

The earlier standalone MySQL checks are available with the same tools:

```powershell
python tests/integration_mysql.py --run-disposable --mysqld "$mysqld" --openssl "$openssl"
```

### CAR-139 Tracker test coverage

CAR-139 asks for search, status filters, deadline categories and Dashboard
calculations. The Tracker controls merged in `6809a95` let users find
applications by company, role and status. The current UI exposes them as
column dropdowns and adds a starred-only toggle. CAR-139 does not explicitly
specify a separate free-text box.

| Requirement | Coverage on the current branch |
| --- | --- |
| Application CRUD and validation | [MySQL route tests](tests/test_tracker_mysql.py) verify add, view, edit and delete, a Saved opportunity with no applied date, and retained inputs and unchanged application and company rows after required-field errors. |
| Interview CRUD and sibling isolation | [MySQL route tests](tests/test_tracker_mysql.py) create two interviews on one application and compare the full sibling row after edit and delete. The [legacy runner](tests/integration_interviews.py) also checks interview CRUD. |
| Related-record deletion | [MySQL route test](tests/test_tracker_mysql.py) verifies the database cascades to interviews and synthetic AI analyses. The unrelated application and its children survive, along with both companies. |
| Tracker filters and search | [MySQL route test](tests/test_tracker_mysql.py) verifies exact results and retained selections for status and combined company, role and star filters. [Template tests](tests/test_tracker_filters.py) verify auto-submit markup, a submit button for browsers without JavaScript and the Clear filters link. |
| Deadline warnings | [CAR-68 tests](tests/test_deadline_warnings.py) exercise the real warning and Dublin date calculations for overdue, today, tomorrow, 2, 3, 7 and 8 days, and missing dates. The route tests use synthetic persistence to check rendering and Offer, Rejected and Withdrawn exclusions. The [legacy MySQL runner](tests/integration_mysql.py) checks persisted date validation and a rendered Dublin-local warning. |
| Deadline sorting | Removed in `e1f5927`. The current table uses application ID order. Deadline ties, missing dates last and retained filters during deadline sorting have no current behavior to verify. |
| Dashboard | [MySQL route test](tests/test_tracker_mysql.py) uses a fixed clock and verifies zero applications, owner-scoped totals and rates, the 12-week chart with zero-filled quiet weeks, and upcoming interviews through the rendered template context. |
| Follow-up scheduling | Removed in `e1f5927`. The Dublin today-to-day-seven window, status exclusions, ordering and application links have no current scheduling behavior to verify. |

CAR-68 added sorting in `4d69ed8` (merged in `e59a7fd`). CAR-69 added follow-up
scheduling and migration 002 in `97c103b` (merged in `65ccf8f`). Both features
were still present in `12f6df8`. The message and diff for `e1f5927`, merged
in `ee28d60`, explicitly remove both features and update their tests. The
repository establishes deliberate implementation changes. The CAR-139 deadline
coverage here concerns warning categories. Deadline sorting and follow-up
scheduling are historical features.

[Migration 002](database/migrations/002_application_follow_up_date.sql) and the
[ORM](models.py) still define `JobApplication.follow_up_date` as nullable
`DATE`. The [star service](services/application_service.py) now writes a date
for starred and NULL for unstarred. Tracker interprets any non-NULL value as
starred, including a legacy follow-up date if one is present. The versioned
schema and ORM also agree on the child cascades and company restriction in
[migration 001](database/migrations/001_initial_schema.sql).

### CAR-140 data isolation coverage

[Disposable MySQL isolation tests](tests/test_data_isolation_mysql.py) use two
signed-in users, distinctive synthetic private values, and valid CSRF tokens
for POST requests. Refused requests are checked against persisted snapshots
and the status, content type and body of responses for missing records.

| Area | Coverage on the current branch |
| --- | --- |
| Applications | Edit and delete pages, updates, deletion, notes, status, starring, and interview creation reject foreign application IDs. Tracker details are verified through the owner-scoped list. |
| Interviews | Edit and delete pages, updates, deletion, notes, and result submission reject foreign interview IDs. |
| Tracker, Interviews and Dashboard | Each user's rendered pages include their own records and exclude the other user's private values. [CAR-139](#car-139-tracker-test-coverage) also checks filter results and Dashboard aggregates. |
| Stored analysis | Owners can read stored results through the application-scoped analysis page. Foreign application IDs receive the missing-record response and leave the database unchanged. |
| Profile, CV and skills | Profile reads, manual skill adds, and CV replacement use the signed-in account even when a request supplies another user's ID. Deleting another user's skill returns 404. CV upload runs the real persistence path with a synthetic extraction result and an inline job. |
| Application prefill | A synthetic extraction result fills the form from the submitted advert despite a supplied foreign application ID. Persisted rows remain unchanged. |

A CV endpoint addressed by user ID, CV deletion, and direct analysis
read, write or delete by analysis-row ID are inapplicable to the current
route set. The isolation tests block real provider initialisation and
background scheduling, and the CV case runs its callback inline. The CAR-141
workflow tests below run queued CV extraction, interview generation and
comparison callbacks with synthetic providers. They cover first results,
refreshes after input changes, and failure handling. Live Gemini responses and
real worker-thread scheduling are outside those tests.

### CAR-141 AI workflow coverage

The [offline tests](tests/test_ai_offline.py) use a fake Interactions client and
a controlled executor. The [MySQL workflow tests](tests/test_ai_workflows_mysql.py)
exercise real routes, CSRF, validation and persistence. They block real AI client
initialisation, permit connections only to disposable MySQL, and run queued
callbacks explicitly. Teardown discards pending callbacks.

| Workflow | Tests and result |
| --- | --- |
| Prefill | `test_prefill_source_precedence_and_no_writes` covers pasted text, URL and PDF preview. `test_prefill_errors_are_visible_without_writes` covers missing or invalid input, unreadable input, malformed output and timeouts. |
| Interview questions | `test_interview_questions_select_inputs_and_refresh` covers generation and advert-driven refresh in AI Insights. `test_tracker_regenerates_only_when_a_prep_input_changes` changes each prompt input independently and checks cache reuse and job deduplication. `test_legacy_prep_fingerprint_refreshes_once_and_stores_only_a_digest` checks legacy cache upgrade and escaped question text. `test_failed_prep_refresh_keeps_previous_questions_and_displays_the_error` checks escaped errors on both pages and unchanged persisted results. `test_interview_generation_failures_render_and_make_no_writes` covers initial failures. `test_interview_prep_currently_allows_general_questions_without_an_ad_or_profile` documents the current fallback. |
| Missing skills and CV match | `test_comparison_saves_gaps_and_score_and_refreshes_changed_skills` verifies manual inputs, gaps, advice and preservation after failed refresh. `test_no_requirements_is_persisted_without_a_score_or_retries` covers an empty comparison. `test_match_score_weights_required_skills_twice` covers weighted scores including 0 and 100. `test_invalid_match_scores_are_rejected_before_persistence` and `test_comparison_rolls_back_both_flushed_rows_when_the_write_fails` verify storage validation and atomicity. |
| Provider score validation | `test_out_of_range_provider_score_is_refused_without_analysis_writes` verifies rejection of -1 and 101 before any analysis writes and preservation of earlier results. `test_provider_score_boundaries_are_accepted_and_match_score_is_calculated_locally` verifies that an unsolicited 0 or 100 is accepted and the stored score still comes from the weighted calculation. The provider response schema does not request a score. |
| CV and skill refresh | `test_cv_worker_refreshes_extracted_skills_and_preserves_normalised_manual_skills` verifies replacement and re-extraction of the same document after a manual addition. Manual rows survive and duplicate extracted skills are suppressed. The current app has no separate skills-only refresh endpoint. `test_cv_errors_render_without_changing_existing_profile` covers visible failures and unchanged persisted data. |
| Worker and adapter | `test_worker_context_and_duplicate_suppression_are_scoped_by_key`, `test_worker_failure_cooldown_and_forced_retry` and `test_worker_submission_failure_does_not_leave_job_running` cover worker lifecycle. `test_adapter_parses_structured_fields_and_requests_a_timeout`, `test_adapter_refuses_empty_malformed_or_wrong_shape_comparison` and `test_adapter_translates_sdk_errors_without_exposing_request_details` cover parsing and safe error handling. |

**CAR-82 contract questions.** The current flow generates general questions
when the advert is missing. It uses behavioural, role and company categories
and requests technical questions for technical interviews. The story needs
clarification on whether a missing advert should block generation and whether
every result must contain both technical and behavioural questions.

Interview-prep freshness now follows the full prompt, including job title,
company, advert, interview type and notes, CV, skills and missing-skill gaps.
Tracker and AI Insights keep showing saved questions while a refresh is
pending and on failure. Older results can refresh once under the new fingerprint.

**CAR-75 verification.** The offline and disposable MySQL suites passed on the
integrated testing branch. Verification on main remains pending until the
branch merges.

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
