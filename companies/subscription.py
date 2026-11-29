"""Plan limits for the free and paid tiers.

Free: 1 admin (not counted) and 3 active employees, with ads.
Paid (monthly, managed by the company's subscription):
  - each extra employee seat: +1 employee allowed (INR 50 per month)
  - ad-free: ads hidden while ad_free_until is in the future (INR 129 per month)
Admin accounts are never counted toward the employee limit, even when they
also have an employee profile (for example, for leave approvals).
"""
from django.utils import timezone

from accounts.models import Role

FREE_EMPLOYEE_LIMIT = 3
FREE_ADMIN_LIMIT = 1
EXTRA_EMPLOYEE_PRICE_INR = 50
AD_FREE_PRICE_INR = 129


def employee_limit(company):
    return FREE_EMPLOYEE_LIMIT + (company.extra_employee_seats or 0)


def active_employee_count(company):
    from employees.models import Employee

    return (
        Employee.objects.filter(company=company, status=Employee.Status.ACTIVE)
        .exclude(user__role=Role.ADMIN)
        .count()
    )


def can_add_employee(company):
    """Returns (allowed, used, limit)."""
    used = active_employee_count(company)
    limit = employee_limit(company)
    return used < limit, used, limit


def ads_enabled(company, now=None):
    now = now or timezone.now()
    return not (company.ad_free_until and company.ad_free_until > now)
