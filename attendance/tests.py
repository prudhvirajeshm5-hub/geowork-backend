"""Tests for the end-of-day absentee job (attendance.tasks.mark_absentees_for_date)."""
import datetime
from unittest import mock

from django.test import TestCase

from accounts.models import User
from attendance.models import AttendanceRecord, AttendanceStatus
from attendance.tasks import mark_absentees_for_date
from companies.models import Company, ShiftTiming, WorkingDay
from employees.models import Employee
from leaves.models import LeaveRequest, LeaveType
from policies.models import Holiday

# A Monday, so weekday rules are easy to reason about.
TARGET = datetime.date(2026, 12, 14)
assert TARGET.weekday() == 0


class AbsenteeJobTests(TestCase):
    def setUp(self):
        self.company = Company.objects.create(name="Test Co", slug="test-co")
        self.shift = ShiftTiming.objects.create(
            company=self.company, name="Day", start_time=datetime.time(9), end_time=datetime.time(18)
        )
        self.leave_type = LeaveType.objects.create(company=self.company, code="CL", name="Casual Leave")
        self.notify = mock.patch("attendance.tasks.notification_services.notify_absent")
        self.notify.start()
        self.addCleanup(self.notify.stop)

    def make_employee(self, code, shift=None, status=Employee.Status.ACTIVE):
        user = User.objects.create(phone=f"+9199999{code:0>5}", company=self.company, first_name=f"E{code}")
        return Employee.objects.create(
            user=user, company=self.company, employee_code=str(code), shift=shift, status=status
        )

    def absent_ids(self):
        return set(
            AttendanceRecord.objects.filter(date=TARGET, status=AttendanceStatus.ABSENT).values_list(
                "employee_id", flat=True
            )
        )

    def test_plain_active_employee_is_marked_absent(self):
        emp = self.make_employee(1, shift=self.shift)
        self.assertEqual(mark_absentees_for_date(TARGET), 1)
        self.assertIn(emp.id, self.absent_ids())

    def test_disabled_employee_is_not_marked(self):
        emp = self.make_employee(2, shift=self.shift, status=Employee.Status.DISABLED)
        mark_absentees_for_date(TARGET)
        self.assertNotIn(emp.id, self.absent_ids())

    def test_approved_leave_covering_date_is_skipped(self):
        emp = self.make_employee(3, shift=self.shift)
        LeaveRequest.objects.create(
            company=self.company, employee=emp, leave_type=self.leave_type,
            from_date=TARGET - datetime.timedelta(days=1), to_date=TARGET + datetime.timedelta(days=1),
            status=LeaveRequest.Status.APPROVED,
        )
        mark_absentees_for_date(TARGET)
        self.assertNotIn(emp.id, self.absent_ids())

    def test_pending_leave_does_not_skip(self):
        emp = self.make_employee(4, shift=self.shift)
        LeaveRequest.objects.create(
            company=self.company, employee=emp, leave_type=self.leave_type,
            from_date=TARGET, to_date=TARGET, status=LeaveRequest.Status.PENDING,
        )
        mark_absentees_for_date(TARGET)
        self.assertIn(emp.id, self.absent_ids())

    def test_company_wide_weekly_off_is_skipped(self):
        emp = self.make_employee(5, shift=self.shift)
        WorkingDay.objects.create(company=self.company, shift=None, weekday=TARGET.weekday(), is_working=False)
        mark_absentees_for_date(TARGET)
        self.assertNotIn(emp.id, self.absent_ids())

    def test_shift_specific_working_day_overrides_company_off(self):
        emp = self.make_employee(6, shift=self.shift)
        WorkingDay.objects.create(company=self.company, shift=None, weekday=TARGET.weekday(), is_working=False)
        WorkingDay.objects.create(company=self.company, shift=self.shift, weekday=TARGET.weekday(), is_working=True)
        mark_absentees_for_date(TARGET)
        self.assertIn(emp.id, self.absent_ids())

    def test_company_holiday_skips_everyone(self):
        emp = self.make_employee(7, shift=self.shift)
        Holiday.objects.create(company=self.company, date=TARGET, name="Test Holiday")
        mark_absentees_for_date(TARGET)
        self.assertNotIn(emp.id, self.absent_ids())

    def test_existing_record_is_not_duplicated(self):
        emp = self.make_employee(8, shift=self.shift)
        AttendanceRecord.objects.create(
            employee=emp, company=self.company, shift=self.shift, date=TARGET,
            status=AttendanceStatus.PRESENT,
        )
        mark_absentees_for_date(TARGET)
        self.assertEqual(AttendanceRecord.objects.filter(employee=emp, date=TARGET).count(), 1)
        self.assertNotIn(emp.id, self.absent_ids())
