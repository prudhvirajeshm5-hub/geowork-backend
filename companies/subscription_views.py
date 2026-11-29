from django.contrib.auth import get_user_model
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Role

from .subscription import (
    AD_FREE_PRICE_INR,
    EXTRA_EMPLOYEE_PRICE_INR,
    FREE_ADMIN_LIMIT,
    active_employee_count,
    ads_enabled,
    employee_limit,
)


class SubscriptionStatusView(APIView):
    """GET /api/v1/company/subscription/ - plan limits and ad status for the admin's company."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        company = getattr(request.user, "company", None)
        if company is None:
            return Response({"detail": "This account is not linked to a company."}, status=403)
        User = get_user_model()
        return Response(
            {
                "company": company.name,
                "employees_used": active_employee_count(company),
                "employee_limit": employee_limit(company),
                "extra_employee_seats": company.extra_employee_seats,
                "admins": User.objects.filter(company=company, role=Role.ADMIN, is_active=True).count(),
                "admin_limit": FREE_ADMIN_LIMIT,
                "ads_enabled": ads_enabled(company),
                "ad_free_until": company.ad_free_until.isoformat() if company.ad_free_until else None,
                "prices": {
                    "extra_employee_per_month": EXTRA_EMPLOYEE_PRICE_INR,
                    "ad_free_per_month": AD_FREE_PRICE_INR,
                },
            }
        )
