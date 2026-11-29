"""Missed checkout and overtime approval.

1. When a shift's scheduled end has passed and the employee is still checked
   in, an OvertimeRequest is raised and all company admins are notified.
2. An admin approves (with a cap in minutes) or rejects within
   OVERTIME_WINDOW_MINUTES.
3. Approved: the shift may run until scheduled_end + approved minutes, then it
   is closed automatically at that time.
4. Rejected, or no decision in the window: the shift is closed at its
   scheduled end with no overtime.
A manual checkout after the approved limit is recorded at the limit, so
overtime never exceeds what was approved.
"""
import datetime

from django.contrib.auth import get_user_model
from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounts.models import Role
from notifications import services as notification_services
from notifications.models import NotificationType

from .models import AttendanceRecord, AttendanceSource, AttendanceStatus, OvertimeRequest
from .services import _end_outside

OVERTIME_WINDOW_MINUTES = 15
DEFAULT_APPROVAL_MINUTES = 60
MAX_APPROVAL_MINUTES = 240


def scheduled_end_for(record):
    shift = record.shift
    if shift is None:
        return None
    end_date = record.date + datetime.timedelta(days=1) if shift.is_night_shift else record.date
    naive = datetime.datetime.combine(end_date, shift.end_time)
    return timezone.make_aware(naive, timezone.get_current_timezone())


def _approved_limit(req):
    return req.scheduled_end + datetime.timedelta(minutes=req.approved_minutes)


def _notify_admins(company, notification_type, title, body, data):
    User = get_user_model()
    for admin in User.objects.filter(company=company, role=Role.ADMIN, is_active=True):
        notification_services.create_notification(admin, notification_type, title, body, data=data)


def _close_record(record, check_out_at, approved_minutes=0):
    _end_outside(record, check_out_at)
    record.check_out_time = check_out_at
    record.check_out_source = AttendanceSource.SYSTEM
    record.working_minutes = max(0, int((check_out_at - record.check_in_time).total_seconds() // 60))
    record.is_early_exit = False
    record.early_exit_by_minutes = 0
    record.approved_overtime_minutes = approved_minutes
    half_day_threshold = record.shift.half_day_after_minutes if record.shift else 240
    record.status = (
        AttendanceStatus.HALF_DAY if record.working_minutes < half_day_threshold else AttendanceStatus.PRESENT
    )
    record.save()
    notification_services.notify_shift_end(record)


def process_shift_ends(now=None):
    """Run every few minutes (see the run_shift_jobs command)."""
    now = now or timezone.now()
    summary = {"raised": 0, "expired": 0, "limit_reached": 0}
    open_records = AttendanceRecord.objects.select_related("shift", "employee__user", "company").filter(
        check_in_time__isnull=False,
        check_out_time__isnull=True,
        shift__isnull=False,
    )
    for record in open_records:
        end = scheduled_end_for(record)
        if end is None or now < end or record.check_in_time >= end:
            continue
        employee_name = record.employee.user.get_full_name()
        req = OvertimeRequest.objects.filter(record=record).first()
        with transaction.atomic():
            if req is None:
                req = OvertimeRequest.objects.create(
                    record=record,
                    company=record.company,
                    scheduled_end=end,
                    expires_at=now + datetime.timedelta(minutes=OVERTIME_WINDOW_MINUTES),
                )
                _notify_admins(
                    record.company,
                    NotificationType.OVERTIME_REQUESTED,
                    f"Overtime request: {employee_name}",
                    f"Still checked in after shift end ({timezone.localtime(end):%H:%M}). "
                    f"Approve or reject within {OVERTIME_WINDOW_MINUTES} minutes.",
                    data={"overtime_request_id": req.id, "attendance_record_id": record.id},
                )
                summary["raised"] += 1
            elif req.status == OvertimeRequest.Status.PENDING and now >= req.expires_at:
                req.status = OvertimeRequest.Status.EXPIRED
                req.decided_at = now
                req.save(update_fields=["status", "decided_at"])
                _close_record(record, end)
                _notify_admins(
                    record.company,
                    NotificationType.OVERTIME_EXPIRED,
                    f"Shift closed: {employee_name}",
                    "No decision on overtime in time. The shift was closed at its scheduled end.",
                    data={"overtime_request_id": req.id, "attendance_record_id": record.id},
                )
                summary["expired"] += 1
            elif req.status == OvertimeRequest.Status.APPROVED and now >= _approved_limit(req):
                _close_record(record, _approved_limit(req), approved_minutes=req.approved_minutes)
                summary["limit_reached"] += 1
    return summary


def decide_overtime(user, req, approve, minutes=None, note=""):
    if req.status != OvertimeRequest.Status.PENDING:
        raise ValidationError({"detail": "This request has already been decided."})
    now = timezone.now()
    if now >= req.expires_at:
        raise ValidationError({"detail": "The 15-minute window has passed. The shift is closed at its scheduled end."})

    with transaction.atomic():
        record = AttendanceRecord.objects.select_for_update().select_related("shift", "employee__user").get(
            pk=req.record_id
        )
        req.decided_by = user
        req.decided_at = now
        employee_user = record.employee.user
        ref = {"overtime_request_id": req.id, "attendance_record_id": record.id}

        if approve:
            cap = int(minutes) if minutes else DEFAULT_APPROVAL_MINUTES
            cap = max(1, min(cap, MAX_APPROVAL_MINUTES))
            req.status = OvertimeRequest.Status.APPROVED
            req.approved_minutes = cap
            req.save()
            limit = timezone.localtime(_approved_limit(req))
            notification_services.create_notification(
                employee_user,
                NotificationType.OVERTIME_APPROVED,
                "Overtime approved",
                f"You may work until {limit:%H:%M}. Please check out when you finish.",
                data=ref,
            )
        else:
            req.status = OvertimeRequest.Status.REJECTED
            req.save()
            if record.check_out_time is None:
                _close_record(record, req.scheduled_end)
            notification_services.create_notification(
                employee_user,
                NotificationType.OVERTIME_REJECTED,
                "Overtime not approved",
                "Your shift was closed at its scheduled end time.",
                data=ref,
            )
    return req


def clamp_checkout_to_approval(record):
    """Call from end_shift before saving. If overtime was approved, a manual
    checkout after the approved limit is recorded at the limit."""
    req = OvertimeRequest.objects.filter(record=record, status=OvertimeRequest.Status.APPROVED).first()
    if req is None or record.check_out_time is None:
        return
    limit = _approved_limit(req)
    if record.check_out_time > limit:
        record.check_out_time = limit
        record.working_minutes = max(0, int((limit - record.check_in_time).total_seconds() // 60))
    actual_overtime = max(0, int((record.check_out_time - req.scheduled_end).total_seconds() // 60))
    record.approved_overtime_minutes = min(req.approved_minutes, actual_overtime)
