"""The Add / Edit application page, shared by the application routes (app.py) and Fill from ad (ai_routes.py)."""
from flask import render_template, url_for

from services import ai_service, application_service


def render_application_form(*, mode, form, action_url, application=None, errors=None, status=200,
                            suggested=(), prefill=None, prefill_error=None):
    """Render applications/form.html; returns (html, status).

    suggested, prefill and prefill_error belong to the Fill from ad box on the Add page.
    """
    return render_template(
        "applications/form.html", mode=mode, form=form, errors=errors or {},
        application=application, action_url=action_url, cancel_url=url_for("tracker"),
        ai_configured=ai_service.is_configured(),
        statuses=application_service.STATUSES,
        opportunity_types=application_service.OPPORTUNITY_TYPES,
        work_types=application_service.WORK_TYPES,
        suggested=sorted(suggested), prefill=prefill or {}, prefill_error=prefill_error,
    ), status
