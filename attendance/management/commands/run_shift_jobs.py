from django.core.management.base import BaseCommand

from attendance import overtime


class Command(BaseCommand):
    help = (
        "Raise overtime requests after scheduled shift end, expire approvals that "
        "were not decided in time, and close shifts at their approved limit. "
        "Run every 5 minutes (Render cron job)."
    )

    def handle(self, *args, **options):
        summary = overtime.process_shift_ends()
        self.stdout.write(f"Shift jobs: {summary}")
