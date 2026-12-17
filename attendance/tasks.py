"""
End-of-day absentee marking. Meant to run once daily (after the latest
shift's end_time across all companies) via Celery beat — see README for the
schedule snippet. Exposed as a plain function too so the management command
and any future admin "mark absent now" action can call it without needing a
Celery worker running (e.g. in local dev).
"""
from celery import shared_task
from django.utils import timezone

from companies.models import WorkingDay
from employees.models import Employee
from leaves.models import LeaveRequest
from notifications import services as notification_services
from policies.models import Holiday

from .models import AttendanceRecord, AttendanceSource, AttendanceStatus


def _off_day_rules(target_date):
    """Map (company_id, shift_id or None) -> is_working for this weekday."""
    rows = WorkingDay.objects.filter(weekday=target_date.weekday()).values_list(
        "company_id", "shift_id", "is_working"
    )
    return {(company_id, shift_id): is_working for company_id, shift_id, is_working in rows}


def _is_weekly_off(employee, rules):
    # A shift-specific rule wins; otherwise fall back to the company-wide rule (shift=None).
    key = (employee.company_id, employee.shift_id)
    if key in rules:
        return not rules[key]
    fallback = (employee.company_id, None)
    if fallback in rules:
        return not rules[fallback]
    return False


def mark_absentees_for_date(target_date=None):
    """Mark ABSENT every active employee who was expected to work target_date and
    has no record. Skips weekly offs, company holidays and approved leave."""
    target_date = target_date or timezone.localdate()
    marked = 0

    holiday_company_ids = set(
        Holiday.objects.filter(date=target_date).values_list("company_id", flat=True)
    )
    on_leave_employee_ids = set(
        LeaveRequest.objects.filter(
            status=LeaveRequest.Status.APPROVED,
            from_date__lte=target_date,
            to_date__gte=target_date,
        ).values_list("employee_id", flat=True)
    )
    rules = _off_day_rules(target_date)

    active_employees = (
        Employee.objects.filter(status=Employee.Status.ACTIVE)
        .exclude(attendance_records__date=target_date)
        .exclude(company_id__in=holiday_company_ids)
        .exclude(id__in=on_leave_employee_ids)
        .select_related("company", "branch", "shift")
    )
    for employee in active_employees.iterator():
        if _is_weekly_off(employee, rules):
            continue
        AttendanceRecord.objects.create(
            employee=employee,
            company=employee.company,
            branch=employee.branch,
            shift=employee.shift,
            date=target_date,
            status=AttendanceStatus.ABSENT,
            check_in_source=AttendanceSource.SYSTEM,
        )
        notification_services.notify_absent(employee, target_date)
        marked += 1
    return marked


@shared_task
def mark_absentees_task(target_date_iso=None):
    target_date = timezone.datetime.fromisoformat(target_date_iso).date() if target_date_iso else None
    return mark_absentees_for_date(target_date)
