# Careerly

Careerly is a job application tracker for students and graduates applying for internships
and graduate jobs. Users record the jobs they apply for and follow each one from saved to offer.
They plan their interviews and get AI help built on their own CV.

Careerly does not search for or list jobs. Users find jobs elsewhere and track them here.

## Features

**Tracker** (`/tracker`)
- Add, edit and delete applications: company, job title, opportunity type (internship or
  graduate job), work type, location, job link, salary, closing date, applied date and the job advert text.
- Statuses: Saved, Applied, Interview, Offer, Rejected, Withdrawn. Change a status from the
  table's dropdown without reloading; the counts above the table update.
- Star applications. Filter the table by company, role, status or starred.
- A Next Step column with closing-date warnings (red for 2 days or less, amber up to 7 days).
- Under each row: Details, Notes (edited in place), Interviews and a History timeline.
- The next two upcoming interviews, and an Interview practice card with AI questions for the soonest one.

**Interviews** (`/interviews`)
- Add, edit and delete interviews for an application: date and time (entered in Europe/Dublin,
  stored as UTC), type (online, phone, technical, onsite), venue or meeting link, notes and outcome.
- One list: upcoming interviews soonest first, then past ones newest first. Notes are edited inline.
- A "How did it go?" popup for past interviews with no result yet. The answer sets the application to Offer, Rejected or Withdrawn.

**Dashboard** (`/dashboard`)
- Totals, offer rate and response rate; status breakdown, interview outcomes and types,
  work types, top companies, applications per week (last 12 weeks), upcoming interviews and recent applications.

**AI features** (Google Gemini; see [AI features](docs/ai/ai-features.md))
- Profile: upload a CV (PDF) to save its text and skills; add or remove skills by hand.
- Fill from ad: fill the Add application form from a job ad link, pasted text, or the page saved as a PDF or screenshot.
- AI insights for each application: a match score, the skills you have and those you are missing,
  and interview prep questions with answer tips. Results update in the background when the CV,
  skills, advert or interview type change.

Without `GEMINI_API_KEY` the app still runs; the AI buttons are disabled and the pages say why.

## Tech stack

- Python 3.11+, Flask, Flask-Login, Jinja templates
- MySQL 8.4 (hosted on Aiven) through SQLAlchemy 2 and mysql-connector-python, with verified TLS
- Bootstrap 6 (alpha) and Bootstrap Icons from a CDN, plus our own CSS and a little plain JavaScript
- Google Gemini through the `google-genai` SDK

## Run locally

1. Create and activate a virtual environment:
   ```bash
   python -m venv .venv
   source .venv/bin/activate        # Windows: .venv\Scripts\activate
   ```
2. Install the dependencies:
   ```bash
   pip install -r requirements.txt
   ```
3. Copy `.env.example` to `.env` and fill it in. Startup needs a private, non-empty
   `SECRET_KEY` (there is no fallback) and the six `MYSQL_*` settings. `GEMINI_API_KEY` is optional.
4. Check the database connection (read-only):
   ```bash
   flask --app app db-check
   ```
5. Start the app and open http://127.0.0.1:5000:
   ```bash
   flask --app app run --debug
   ```

The app never creates or changes tables. The schema comes from the SQL files in
`database/migrations/`; see [MySQL setup](docs/database/mysql-setup.md).

## Tests

```bash
python -B -m unittest discover -s tests -q
```

The unit tests mock the database and Gemini and never read `.env`. `tests/integration_mysql.py`
and `tests/integration_interviews.py` run against a disposable local MySQL server, and
`tests/browser_interview_notes.py` needs Playwright and Chrome. See
[SQLAlchemy migration](docs/database/sqlalchemy-migration.md#verification) for how to run them.

## Project structure

| Path | Contents |
| --- | --- |
| `app.py` | The Flask app: settings, accounts, tracker, applications, interviews, dashboard |
| `ai_routes.py` | AI routes (blueprint `ai`): Profile, Fill from ad, AI insights |
| `application_form.py` | Renders the shared Add / Edit application page |
| `tracker_data.py` | Data for the Tracker and Interviews pages |
| `services/` | Data access and business rules: accounts, applications, interviews, dashboard, profile, AI, CSRF, time zones |
| `models.py` | SQLAlchemy mappings of the six existing tables |
| `orm_db.py` | The connection pool and one transaction per operation (`operation_session`) |
| `db.py` | Verified MySQL connections and the `flask db-check` command |
| `db_check.py` | Optional read-only schema and connection report |
| `database/` | SQL migrations and the opt-in hosted schema check (`verify_schema.py`) |
| `templates/` | Jinja pages and shared macros |
| `static/` | CSS and JavaScript |
| `tests/` | Unit, integration and browser tests |
| `docs/` | Design and feature documentation (below) |

## Security

- Every page with user data needs a login. The landing page, Login and Register are public.
- Every query is filtered by the logged-in user; other users' records return 404.
- Every POST checks a CSRF token. Logout is POST only.
- Session cookies are HttpOnly and SameSite=Lax. Set `SECURE_COOKIES=1` when serving over HTTPS.
- Pages for a logged-in user are sent with `Cache-Control: no-store`.

## Documentation

- [AI features](docs/ai/ai-features.md)
- [Interviews](docs/interviews/add-interview.md)
- [Starred applications, the status dropdown and interview results](docs/starred-and-interview-results.md)
- [Closing-date warnings](docs/deadline-warnings.md)
- [Database design](docs/database/database-design.md)
- [MySQL setup](docs/database/mysql-setup.md)
- [SQLAlchemy migration](docs/database/sqlalchemy-migration.md)
- [Migration 002 (the `follow_up_date` column, now used for stars)](docs/follow-up-dates.md)
