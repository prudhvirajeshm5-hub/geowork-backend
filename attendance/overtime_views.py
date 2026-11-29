from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.models import Role

from . import overtime as ot
from .models import OvertimeRequest


def _is_admin(user):
    return bool(user.is_superuser or user.role == Role.ADMIN)


def _row(req):
    rec = req.record
    emp = rec.employee
    return {
        "id": req.id,
        "status": req.status,
        "employee_name": emp.user.get_full_name(),
        "employee_code": emp.employee_code,
        "date": str(rec.date),
        "scheduled_end": req.scheduled_end.isoformat(),
        "expires_at": req.expires_at.isoformat(),
        "approved_minutes": req.approved_minutes,
        "attendance_record_id": rec.id,
    }


class OvertimeListView(APIView):
    """Admin: overtime requests for their company. Optional ?status=PENDING."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        if not _is_admin(request.user):
            return Response({"detail": "Only admins can view overtime requests."}, status=403)
        qs = OvertimeRequest.objects.select_related("record__employee__user").filter(company=request.user.company)
        status_filter = request.query_params.get("status")
        if status_filter:
            qs = qs.filter(status=status_filter)
        return Response({"results": [_row(r) for r in qs.order_by("-created_at")[:100]]})


class OvertimeDecideView(APIView):
    """Admin: body {"action": "approve" | "reject", "minutes": 60, "note": ""}."""

    permission_classes = [IsAuthenticated]

    def post(self, request, pk):
        if not _is_admin(request.user):
            return Response({"detail": "Only admins can decide overtime requests."}, status=403)
        action = request.data.get("action")
        if action not in ("approve", "reject"):
            return Response({"detail": "action must be 'approve' or 'reject'."}, status=400)
        minutes = request.data.get("minutes")
        try:
            minutes = int(minutes) if minutes not in (None, "") else None
        except (TypeError, ValueError):
            return Response({"detail": "minutes must be a whole number."}, status=400)
        req = (
            OvertimeRequest.objects.select_related("record__employee__user")
            .filter(pk=pk, company=request.user.company)
            .first()
        )
        if req is None:
            return Response({"detail": "Not found."}, status=404)
        ot.decide_overtime(request.user, req, action == "approve", minutes=minutes, note=str(request.data.get("note") or ""))
        req.refresh_from_db()
        return Response(_row(req))
