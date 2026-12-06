"""Careerly: a job application tracker for internship and graduate job seekers.

This module builds the Flask app and holds the pages and routes for accounts, the
tracker, applications, interviews and the dashboard. The AI routes (Profile, Fill
from ad, AI insights) are in ai_routes.py; data access lives in services/.
"""
import os
from datetime import timedelta

from db import DatabaseError, init_app

from dotenv import load_dotenv
from flask import Flask, abort, flash, g, jsonify, redirect, render_template, request, session, url_for
from flask_login import LoginManager, current_user, login_required, login_user, logout_user
from werkzeug.exceptions import RequestEntityTooLarge

from ai_routes import UPLOAD_ENDPOINTS, bp as ai_bp
from application_form import render_application_form

from services.csrf import clear_csrf_token, csrf_protect, init_app as init_csrf
from services import ai_features, ai_service, application_service, interview_service, dashboard_service
from services.interview_time import parse_dublin_datetime, utc_to_dublin

from services.auth_service import (
    EmailAlreadyExists,
    authenticate,
    create_user,
    get_user_by_id,
    validate_login,
    validate_registration,
    current_user_id
)
from tracker_data import (
    DISPLAY_DATE,
    EMPTY_TRACKER_PAGE,
    STATUS_THEMES,
    load_tracker_page,
    load_interviews_page,
)

load_dotenv()


app = Flask(__name__)
init_app(app)

secret_key = os.environ.get("SECRET_KEY")
if not secret_key or not secret_key.strip():
    raise RuntimeError("SECRET_KEY must be configured before starting Careerly.")
app.config["SECRET_KEY"] = secret_key

# Session and remember-me cookies:
# - HTTPONLY: JavaScript cannot read them, which limits the damage of an XSS bug.
# - SAMESITE=Lax: they are not sent on cross-site POSTs.
# - SECURE: sent over HTTPS only. Set SECURE_COOKIES=1 when the app is served over HTTPS;
#   leave it 0 or unset for local http://127.0.0.1.
# - PERMANENT_SESSION_LIFETIME: the longest a session lasts.
secure_cookies = os.environ.get("SECURE_COOKIES") == "1"
app.config.update(
    SESSION_COOKIE_HTTPONLY=True,
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=secure_cookies,
    REMEMBER_COOKIE_HTTPONLY=True,
    REMEMBER_COOKIE_SAMESITE="Lax",
    REMEMBER_COOKIE_SECURE=secure_cookies,
    PERMANENT_SESSION_LIFETIME=timedelta(hours=12),
)

init_csrf(app)

# AI features (ai_routes.py). Uploaded files (CVs, job ad pages) may be up to 5 MB;
# the request limit is a little higher to leave room for the rest of the form.
app.config["MAX_CONTENT_LENGTH"] = 6 * 1024 * 1024
app.register_blueprint(ai_bp)


@app.errorhandler(RequestEntityTooLarge)
def request_too_large(error):
    if request.endpoint not in UPLOAD_ENDPOINTS:
        return error  # Werkzeug's plain 413 page for anything that isn't a file upload
    flash("That file is too large. Upload a file up to 5 MB.", "danger")
    return redirect(url_for("ai.profile") if request.endpoint == "ai.upload_cv" else url_for("add_application"))

login_manager = LoginManager(app)
login_manager.login_view = "login"
login_manager.login_message = "Please log in to continue."
login_manager.login_message_category = "danger"


@app.errorhandler(DatabaseError)
def database_unavailable(error):
    return render_template("service-unavailable.html"), 503


@login_manager.user_loader
def load_user(user_id):
    """Flask-Login calls this on every request with the id from the session
    cookie. Returning None means "not logged in"."""
    try:
        return get_user_by_id(user_id)
    except DatabaseError:
        # Preserve the signed session identity for recovery on the next request.
        # This is an unavailable account lookup, not invalid credentials.
        g.auth_database_unavailable = True
        return None


@app.before_request
def account_service_availability():
    """When the account lookup failed, keep the public pages and logout working; everything else gets a 503."""
    if request.endpoint == "static":
        return None
    # Resolve Flask-Login once before a protected view or template can use it.
    current_user.is_authenticated
    if getattr(g, "auth_database_unavailable", False):
        public_read = request.method in ("GET", "HEAD") and request.endpoint in ("index", "login", "register")
        if not public_read and request.endpoint != "logout":
            return database_unavailable(None)


def safe_next_url(target):
    """Return target if it is a path on this site, else None (no open redirects)."""
    if (
        target
        and target.startswith("/")
        and not target.startswith("//")
        and "\\" not in target
    ):
        return target
    return None


# pages


@app.route("/")
def index():
    """Public landing page. Its tracker preview colours the statuses like the real tracker."""
    return render_template("index.html", status_themes=STATUS_THEMES)


@app.route("/dashboard")
@login_required
def dashboard():
    try:
        return render_template("dashboard.html", **dashboard_service.load_dashboard(current_user_id()))
    except DatabaseError as error:
        flash(str(error), "danger")
        return render_template("dashboard.html", **dashboard_service.EMPTY_DASHBOARD), 503


@app.route("/tracker")
@login_required
def tracker():
    """The applications table (with its filters), the next interviews and interview practice."""
    user_id = current_user_id()
    filters = dict(status=request.args.get("status", ""), company=request.args.get("company", ""),
                   role=request.args.get("role", ""), starred=request.args.get("starred") == "1")
    status_code = 200
    try:
        page = load_tracker_page(user_id, **filters)
    except DatabaseError as error:
        flash(str(error), "danger")
        page, status_code = EMPTY_TRACKER_PAGE, 503
    # Practice questions for the next interview are made in the background when missing.
    practice_application_id = page.get("practice_application_id")
    practice_job = ai_features.keep_up_to_date(
        user_id, practice_application_id,
        needed=not page.get("practice_questions"), include_fit=False) if practice_application_id else None
    return render_template(
        "tracker.html", **page, **filters, practice_job=practice_job,
        ai_configured=ai_service.is_configured(), status_themes=STATUS_THEMES,
    ), status_code


NOTES_SAVE_FAILED = "Could not save your notes. Check your tracker before retrying."
STAR_SAVE_FAILED = "Could not update the star. Please try again."
STATUS_SAVE_FAILED = "Could not change the status. Please try again."


def _save_from_tracker(save, answer, failure_message):
    """Run a small tracker save (star, status).

    tracker.js asks for JSON and gets `answer` (or the error, with 503). Without JavaScript
    the form posts normally: the failure is flashed and we go back to the page it came from.
    Not-found and validation errors are left to the caller's own handling.
    """
    wants_json = request.accept_mimetypes.best == "application/json"
    try:
        save()
    except DatabaseError:
        if wants_json:
            return jsonify(error=failure_message), 503
        flash(failure_message, "danger")
    else:
        if wants_json:
            return jsonify(answer)
    return redirect(safe_next_url(request.form.get("next")) or url_for("tracker"))


@app.route("/applications/<int:application_id>/notes", methods=["POST"])
@login_required
@csrf_protect
def save_application_notes(application_id):
    """Save the notes typed into an application's Notes panel; answers the tracker's editor in JSON."""
    try:
        saved = application_service.update_notes(
            current_user_id(), application_id, request.form.get("notes"))
    except application_service.ApplicationNotFound:
        abort(404)
    except application_service.ApplicationValidationError as error:
        if "notes" not in error.errors:
            abort(404)  # an out-of-range id in the address is simply not one of the user's
        return jsonify(error=error.errors["notes"]), 400
    except DatabaseError:
        return jsonify(error=NOTES_SAVE_FAILED), 503
    return jsonify(notes=saved["notes"] or "",
                   updated_text=utc_to_dublin(saved["updated_at"]).strftime(DISPLAY_DATE))

@app.post("/applications/<int:application_id>/star")
@login_required
@csrf_protect
def star_application(application_id):
    """Star (starred=1) or unstar an application from its Tracker row."""
    starred = request.form.get("starred") == "1"
    try:
        return _save_from_tracker(
            lambda: application_service.set_starred(current_user_id(), application_id, starred),
            {"starred": starred}, STAR_SAVE_FAILED)
    except (application_service.ApplicationNotFound, application_service.ApplicationValidationError):
        abort(404)


@app.post("/applications/<int:application_id>/status")
@login_required
@csrf_protect
def change_application_status(application_id):
    """Change an application's status from the dropdown in its Tracker row."""
    status = request.form.get("status")
    try:
        return _save_from_tracker(
            lambda: application_service.set_status(current_user_id(), application_id, status),
            {"status": status}, STATUS_SAVE_FAILED)
    except application_service.ApplicationNotFound:
        abort(404)
    except application_service.ApplicationValidationError as error:
        abort(400 if "status" in error.errors else 404)


@app.post("/interviews/<int:interview_id>/result")
@login_required
@csrf_protect
def record_interview_result(interview_id):
    """The "How did it go?" banner: set the application to Offer, Rejected or Withdrawn."""
    status = request.form.get("status")
    try:
        interview_service.record_result(current_user_id(), interview_id, status)
    except interview_service.InterviewNotFound:
        abort(404)
    except interview_service.InterviewValidationError as error:
        if "status" not in error.errors:
            abort(404)  # an out-of-range id in the address is simply not one of the user's
        abort(400)
    except DatabaseError:
        flash("Could not save the interview result. Please try again.", "danger")
    else:
        flash(f"Interview result saved. The application is now {status}.", "success")
    return redirect(safe_next_url(request.form.get("next")) or url_for("tracker"))


# ---------- Add, edit and delete an application ----------
# The only form fields the routes accept. The owner always comes from the
# logged-in user, and ids only from the address, never from the form.
# Notes are not here: they are edited in place on the tracker (save_application_notes).
APPLICATION_FIELDS = (
    "company", "job_title", "opportunity_type", "work_type", "status", "location",
    "job_url", "closing_date", "applied_at", "salary_text", "job_ad_text",
)


def application_form_values():
    return {name: request.form.get(name, "") for name in APPLICATION_FIELDS}


def application_prefill(application):
    """Form strings for a saved application: dates as YYYY-MM-DD, NULL as empty."""
    form = {}
    for name in APPLICATION_FIELDS:
        value = application.get(name)
        form[name] = value.isoformat() if hasattr(value, "isoformat") else (value or "")
    return form


def owned_application_or_404(application_id):
    try:
        return application_service.get_application(current_user_id(), application_id)
    except (application_service.ApplicationNotFound, application_service.ApplicationValidationError):
        abort(404)  # absent, foreign-owned and out-of-range ids all look the same


@app.route("/applications/new", methods=["GET", "POST"])
@login_required
@csrf_protect
def add_application():
    action_url = url_for("add_application")
    if request.method == "POST":
        form = application_form_values()
        try:
            application_service.create_application(current_user_id(), **form)
        except application_service.ApplicationValidationError as error:
            return render_application_form(mode="create", form=form, action_url=action_url,
                                           errors=error.errors, status=400)
        except DatabaseError:
            return render_application_form(
                mode="create", form=form, action_url=action_url, status=503,
                errors={"_form": "Could not save the application. Check your tracker before retrying."})
        flash("Application added.", "success")
        return redirect(url_for("tracker"))
    return render_application_form(mode="create", action_url=action_url,
                                   form={"status": application_service.DEFAULT_STATUS})


@app.route("/applications/<int:application_id>/edit", methods=["GET", "POST"])
@login_required
@csrf_protect
def edit_application(application_id):
    application = owned_application_or_404(application_id)
    action_url = url_for("edit_application", application_id=application_id)
    if request.method == "POST":
        form = application_form_values()
        try:
            application_service.update_application(current_user_id(), application_id, **form)
        except application_service.ApplicationNotFound:
            abort(404)  # it disappeared after the preflight read
        except application_service.ApplicationValidationError as error:
            return render_application_form(mode="edit", form=form, action_url=action_url,
                                           application=application, errors=error.errors, status=400)
        except DatabaseError:
            return render_application_form(
                mode="edit", form=form, action_url=action_url, application=application, status=503,
                errors={"_form": "Could not save the application. Check your tracker before retrying."})
        flash("Application updated.", "success")
        return redirect(url_for("tracker"))
    return render_application_form(mode="edit", form=application_prefill(application),
                                   action_url=action_url, application=application)


@app.route("/applications/<int:application_id>/delete", methods=["GET", "POST"])
@login_required
@csrf_protect
def delete_application(application_id):
    application = owned_application_or_404(application_id)
    error = None
    if request.method == "POST":
        try:
            result = application_service.delete_application(current_user_id(), application_id)
        except application_service.ApplicationNotFound:
            abort(404)
        except DatabaseError:
            error = "Could not delete the application. Check your tracker before retrying."
        else:
            count = result["interviews_deleted"]
            flash("Application deleted." if not count else
                  f"Application deleted, along with {count} interview{'' if count == 1 else 's'}.",
                  "success")
            return redirect(url_for("tracker"))
    return render_template("applications/delete.html", application=application,
                           error=error), 503 if error else 200


# ---------- Interviews ----------
# The form takes a Europe/Dublin date and time; it is stored as UTC.

def interview_form_values():
    """Whitelist editable fields; ownership/association never come from the form."""
    form = {name: request.form.get(name, "") for name in
            ("date", "time", "interview_type", "venue_or_link", "notes")}
    form["outcome"] = request.form.get("outcome", interview_service.DEFAULT_OUTCOME)
    return form


def interview_save_values(form):
    """Shared create/edit wall-clock parsing; the service validates other fields."""
    return dict(scheduled_at=parse_dublin_datetime(form["date"], form["time"]),
                interview_type=form["interview_type"], outcome=form["outcome"],
                venue_or_link=form["venue_or_link"] or None, notes=form["notes"] or None)


@app.route("/applications/<int:application_id>/interviews/new", methods=["GET", "POST"])
@login_required
@csrf_protect
def add_interview(application_id):
    user_id = current_user_id()
    form = interview_form_values()

    def show_form(errors=None, status=200, application=None):
        return render_template(
            "interviews/form.html", mode="create", application=application,
            form=form, errors=errors or {},
            action_url=url_for("add_interview", application_id=application_id),
            cancel_url=url_for("tracker"),
        ), status

    # Do not use any posted user_id/application_id/interview_id for authority.
    try:
        application = interview_service.get_owned_application(user_id, application_id)
    except (interview_service.InterviewNotFound, interview_service.InterviewValidationError):
        abort(404)
    except DatabaseError:
        return show_form({"_form": "Could not load the application. Please try again later."}, 503)

    if request.method == "POST":
        try:
            interview_service.create_interview(
                user_id, application_id, **interview_save_values(form),
            )
        except interview_service.InterviewNotFound:
            abort(404)  # Parent could have disappeared after the preflight read.
        except interview_service.InterviewValidationError as error:
            return show_form(error.errors, 400, application)
        except DatabaseError:
            return show_form({"_form": (
                "Could not save the interview. Check your Interviews page before retrying."
            )}, 503, application)
        flash("Interview added.", "success")
        return redirect(url_for("interviews"))
    return show_form(application=application)


def owned_interview_or_404(interview_id):
    try:
        return interview_service.get_interview(current_user_id(), interview_id)
    except (interview_service.InterviewNotFound, interview_service.InterviewValidationError):
        abort(404)


@app.route("/interviews/<int:interview_id>/edit", methods=["GET", "POST"])
@login_required
@csrf_protect
def edit_interview(interview_id):
    interview = owned_interview_or_404(interview_id)
    local = utc_to_dublin(interview["scheduled_at"])
    form = interview_form_values() if request.method == "POST" else dict(
        date=local.strftime("%Y-%m-%d"), time=local.strftime("%H:%M:%S"),
        interview_type=interview["interview_type"], venue_or_link=interview["venue_or_link"] or "",
        notes=interview["notes"] or "", outcome=interview["outcome"],
    )

    def show_form(errors=None, status=200):
        return render_template("interviews/form.html", mode="edit", application=interview,
                               form=form, errors=errors or {},
                               action_url=url_for("edit_interview", interview_id=interview_id),
                               cancel_url=url_for("interviews")), status

    if request.method == "POST":
        try:
            interview_service.update_interview(
                current_user_id(), interview_id, **interview_save_values(form))
        except interview_service.InterviewNotFound:
            abort(404)
        except interview_service.InterviewValidationError as error:
            return show_form(error.errors, 400)
        except DatabaseError:
            return show_form({"_form": "Could not save the interview. Check your Interviews page before retrying."}, 503)
        flash("Interview updated.", "success")
        return redirect(url_for("interviews"))
    return show_form()


@app.route("/interviews/<int:interview_id>/delete", methods=["GET", "POST"])
@login_required
@csrf_protect
def delete_interview(interview_id):
    interview = owned_interview_or_404(interview_id)
    error = None
    if request.method == "POST":
        try:
            # The service locks and rechecks ownership inside its write transaction.
            interview_service.delete_interview(current_user_id(), interview_id)
        except interview_service.InterviewNotFound:
            abort(404)
        except DatabaseError:
            error = "Could not delete the interview. Check your Interviews page before retrying."
        else:
            flash("Interview deleted.", "success")
            return redirect(url_for("interviews"))
    return render_template("interviews/delete.html", interview=interview,
                           scheduled_local=utc_to_dublin(interview["scheduled_at"]),
                           error=error), 503 if error else 200


@app.post("/interviews/<int:interview_id>/notes")
@login_required
@csrf_protect
def save_interview_notes(interview_id):
    """Save the notes typed into an interview's inline Notes panel on the Interviews page; answers in JSON."""
    user_id = current_user_id()
    try:
        # Preflight first, so valid-CSRF foreign requests return 404 even if
        # their input is invalid. The service rechecks under its write lock.
        interview_service.get_interview(user_id, interview_id)
    except (interview_service.InterviewNotFound, interview_service.InterviewValidationError):
        return jsonify(ok=False, message="Interview not found."), 404
    except DatabaseError:
        return jsonify(ok=False, message="Could not load the interview. Please try again later."), 503
    if "notes" not in request.form:
        return jsonify(ok=False, errors={"notes": "Supply notes, or an empty value to clear them."}), 400
    try:
        saved = interview_service.update_interview_notes(user_id, interview_id, notes=request.form["notes"])
    except interview_service.InterviewNotFound:
        return jsonify(ok=False, message="Interview not found."), 404
    except interview_service.InterviewValidationError as error:
        return jsonify(ok=False, errors=error.errors), 400
    except DatabaseError:
        return jsonify(ok=False, message="Could not save notes. Check saved notes before retrying."), 503
    return jsonify(ok=True, interview_id=saved["interview_id"], notes=saved["notes"])


# ---------- Accounts ----------

@app.route("/register", methods=["GET", "POST"])
def register():
    if current_user.is_authenticated:
        return redirect(url_for("tracker"))

    if request.method == "POST":
        # Passwords are never sent back into the form.
        form = {"name": request.form.get("name", ""), "email": request.form.get("email", "")}
        errors = validate_registration(request.form)
        if not errors:
            try:
                create_user(request.form)
            except EmailAlreadyExists:
                errors = {"email": "An account with this email already exists."}
        if errors:
            return render_template("register.html", errors=errors, form=form), 400
        flash("Account created. Please log in.", "success")
        return redirect(url_for("login"))

    return render_template("register.html", errors={}, form={})


@app.route("/interviews")
@login_required
def interviews():
    """Every interview of the user: upcoming soonest first, then past ones newest first."""
    return render_template("interviews/index.html", **load_interviews_page(current_user_id()))


@app.route("/interviews/new")
@login_required
def choose_interview_application():
    """'+ Add interview' on the Interviews page: pick the application, then open its add form.

    The chosen id is only passed on; add_interview checks the user owns it (404 otherwise).
    """
    application_id = request.args.get("application_id", type=int)
    if application_id:
        return redirect(url_for("add_interview", application_id=application_id))
    applications = interview_service.list_owned_applications(current_user_id())
    return render_template("interviews/choose.html", applications=applications)


@app.route("/login", methods=["GET", "POST"])
def login():
    if current_user.is_authenticated:
        return redirect(url_for("tracker"))

    if request.method == "POST":
        form = {"email": request.form.get("email", "")}

        errors = validate_login(request.form)
        if errors:
            return render_template("login.html", errors=errors, form=form), 400

        user = authenticate(request.form.get("email"), request.form.get("password"))
        if user is None:
            return render_template(
                "login.html",
                errors={},
                form=form,
                login_error="Email or password is incorrect.",
            ), 401

        login_user(user)
        return redirect(safe_next_url(request.args.get("next")) or url_for("tracker"))

    return render_template("login.html", errors={}, form={})

@app.route("/logout", methods=["POST"])
@csrf_protect
def logout():
    """Log out (POST with a CSRF token only) and land on the landing page."""
    logout_user()
    session.pop("user_id", None)  # Legacy pre-Flask-Login authentication key.
    session.pop("_remember_seconds", None)
    # Keep this marker until Flask-Login's response hook deletes the cookie.
    # Do not session.clear() after setting it, which would lose that operation.
    session["_remember"] = "clear"
    clear_csrf_token()
    flash("You have been logged out.", "success")
    return redirect(url_for("index"))


@app.after_request
def no_store_for_logged_in_pages(response):
    """Tell the browser not to cache pages served to a logged-in user, so Back after
    logging out does not show them again. Reads only the session cookie (no database),
    and leaves static files (CSS, JS) cacheable."""
    if request.endpoint != "static" and session.get("_user_id"):
        response.headers["Cache-Control"] = "no-store"
    return response
