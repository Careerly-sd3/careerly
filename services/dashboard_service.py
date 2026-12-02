"""Everything the dashboard shows for one user, read in one read-only transaction."""
from datetime import timedelta

from sqlalchemy import case, desc, func, select

from models import Company, Interview, JobApplication
from orm_db import operation_session
from services.application_service import STATUSES
from services.common import now_utc as _now_utc
from services.interview_service import FINAL_STATUSES
from services.interview_time import utc_to_dublin

OUTCOME_ORDER = ("Passed", "Failed", "Pending")
RESPONDED_STATUSES = ("Interview", "Offer", "Rejected")
CHART_WEEKS = 12
TOP_COMPANIES = 8
UPCOMING_LIMIT = 5
RECENT_LIMIT = 10

# What the page shows when the data cannot be loaded.
EMPTY_DASHBOARD = {
    "total_applications": 0,
    "total_interviews": 0,
    "offers": 0,
    "offer_rate": 0,
    "status_data": [],
    "apps_per_week": [],
    "interview_outcomes": [],
    "interview_types": [],
    "top_companies": [],
    "response_rate": {"responded": 0, "total": 0, "rate": 0},
    "upcoming": [],
    "awaiting_results": [],
    "recent_applications": [],
    "work_type_breakdown": [],
}


def _percent(part, whole):
    return round(part / whole * 100) if whole else 0


def _user_interviews(*columns):
    """SELECT columns FROM Interview joined to its application and company; the owner filter is the caller's."""
    return (select(*columns)
            .select_from(Interview)
            .join(JobApplication, JobApplication.application_id == Interview.application_id)
            .join(Company, Company.company_id == JobApplication.company_id))


def _grouped_counts(session, statement, label, *, limit=None):
    """Rows of {label: value, "cnt": n}, biggest count first, for a grouped SELECT of (value, count as cnt)."""
    statement = statement.order_by(desc("cnt"))
    if limit:
        statement = statement.limit(limit)
    return [{label: value, "cnt": count} for value, count in session.execute(statement).all()]


def _status_counts(session, user_id):
    counts = dict(session.execute(
        select(JobApplication.status, func.count())
        .where(JobApplication.user_id == user_id)
        .group_by(JobApplication.status)
    ).all())
    return [{"status": status, "count": counts.get(status, 0)} for status in STATUSES]


def _interview_outcomes(session, user_id):
    outcome = func.coalesce(Interview.outcome, "Pending").label("outcome")
    counts = dict(session.execute(
        _user_interviews(outcome, func.count())
        .where(JobApplication.user_id == user_id)
        .group_by("outcome")
    ).all())
    return [{"outcome": name, "count": counts.get(name, 0)} for name in OUTCOME_ORDER]


def _response_rate(session, user_id):
    responded, total = session.execute(
        select(func.sum(case((JobApplication.status.in_(RESPONDED_STATUSES), 1), else_=0)), func.count())
        .where(JobApplication.user_id == user_id, JobApplication.status != "Saved")
    ).one()
    responded, total = int(responded or 0), int(total or 0)
    return {"responded": responded, "total": total, "rate": _percent(responded, total)}


def _work_type_breakdown(session, user_id):
    work_type = func.coalesce(JobApplication.work_type, "Unspecified").label("work_type")
    return _grouped_counts(session, select(work_type, func.count().label("cnt"))
                           .where(JobApplication.user_id == user_id).group_by("work_type"), "work_type")


def _interview_types(session, user_id):
    return _grouped_counts(session, _user_interviews(Interview.interview_type, func.count().label("cnt"))
                           .where(JobApplication.user_id == user_id).group_by(Interview.interview_type),
                           "interview_type")


def _top_companies(session, user_id):
    return _grouped_counts(session, select(Company.name, func.count().label("cnt"))
                           .select_from(JobApplication)
                           .join(Company, Company.company_id == JobApplication.company_id)
                           .where(JobApplication.user_id == user_id)
                           .group_by(Company.company_id, Company.name), "company", limit=TOP_COMPANIES)


def _chart_start(today):
    """The Monday that starts the first of the chart's CHART_WEEKS weeks (the last one holds today)."""
    return today - timedelta(days=today.weekday(), weeks=CHART_WEEKS - 1)


def weekly_counts(applied_per_day, today):
    """[{"week_start": Monday, "cnt": n}] for the last CHART_WEEKS weeks, quiet weeks as 0.

    applied_per_day maps an applied date to how many applications were sent that day.
    An empty list means nothing was applied for in those weeks (the page shows its empty state).
    """
    first_monday = _chart_start(today)
    totals = [0] * CHART_WEEKS
    for day, count in applied_per_day.items():
        week = (day - first_monday).days // 7
        if 0 <= week < CHART_WEEKS:
            totals[week] += count
    if not any(totals):
        return []
    return [{"week_start": first_monday + timedelta(weeks=week), "cnt": total}
            for week, total in enumerate(totals)]


def _apps_per_week(session, user_id, today):
    rows = session.execute(
        select(JobApplication.applied_at, func.count())
        .where(JobApplication.user_id == user_id, JobApplication.applied_at >= _chart_start(today))
        .group_by(JobApplication.applied_at)
    ).all()
    return weekly_counts(dict(rows), today)


def _upcoming_interviews(session, user_id, now_utc):
    rows = session.execute(
        _user_interviews(Interview.interview_id, Interview.scheduled_at, Interview.interview_type,
                         JobApplication.job_title, Company.name.label("company"))
        .where(JobApplication.user_id == user_id, Interview.scheduled_at >= now_utc)
        .order_by(Interview.scheduled_at, Interview.interview_id)
        .limit(UPCOMING_LIMIT)
    ).mappings()
    return [dict(row, scheduled_at=utc_to_dublin(row["scheduled_at"])) for row in rows]


def _awaiting_results(session, user_id, now_utc):
    """Past interviews whose outcome is still Pending, newest first.
    Skipped once the application is finished (Offer, Rejected or Withdrawn)."""
    rows = session.execute(
        _user_interviews(Interview.interview_id, Interview.scheduled_at,
                         JobApplication.job_title, Company.name.label("company"))
        .where(JobApplication.user_id == user_id,
               Interview.scheduled_at < now_utc,
               func.coalesce(Interview.outcome, "Pending") == "Pending",
               JobApplication.status.notin_(FINAL_STATUSES))
        .order_by(Interview.scheduled_at.desc(), Interview.interview_id)
    ).mappings()
    return [dict(row, scheduled_at=utc_to_dublin(row["scheduled_at"])) for row in rows]


def _recent_applications(session, user_id):
    rows = session.execute(
        select(JobApplication.application_id, JobApplication.job_title, JobApplication.status,
               JobApplication.applied_at, JobApplication.created_at, Company.name.label("company"))
        .select_from(JobApplication)
        .join(Company, Company.company_id == JobApplication.company_id)
        .where(JobApplication.user_id == user_id)
        .order_by(JobApplication.application_id.desc())
        .limit(RECENT_LIMIT)
    ).mappings()
    return [dict(row, created_at=utc_to_dublin(row["created_at"]) if row["created_at"] else None)
            for row in rows]


def load_dashboard(user_id):
    now_utc = _now_utc()
    with operation_session(
        read_only=True,
        error_message="Could not load your dashboard data. Please try again later.",
    ) as session:
        status_data = _status_counts(session, user_id)
        interview_outcomes = _interview_outcomes(session, user_id)
        total_applications = sum(item["count"] for item in status_data)
        offers = next(item["count"] for item in status_data if item["status"] == "Offer")
        return {
            "total_applications": total_applications,
            "total_interviews": sum(item["count"] for item in interview_outcomes),
            "offers": offers,
            "offer_rate": _percent(offers, total_applications),
            "status_data": status_data,
            "apps_per_week": _apps_per_week(session, user_id, utc_to_dublin(now_utc).date()),
            "interview_outcomes": interview_outcomes,
            "interview_types": _interview_types(session, user_id),
            "top_companies": _top_companies(session, user_id),
            "response_rate": _response_rate(session, user_id),
            "upcoming": _upcoming_interviews(session, user_id, now_utc),
            "awaiting_results": _awaiting_results(session, user_id, now_utc),
            "recent_applications": _recent_applications(session, user_id),
            "work_type_breakdown": _work_type_breakdown(session, user_id),
        }
