import datetime

from django.core.management.base import BaseCommand, CommandError
from django.utils import timezone

from companies.models import Company
from companies.subscription import ads_enabled, employee_limit


class Command(BaseCommand):
    help = (
        "Set a company's paid options after payment. Example: "
        "python manage.py set_subscription --company ACIS --extra-seats 2 --ad-free-days 30"
    )

    def add_arguments(self, parser):
        parser.add_argument("--company", required=True, help="Company name")
        parser.add_argument("--extra-seats", type=int, help="Total extra employee seats (replaces the old value)")
        parser.add_argument("--ad-free-days", type=int, help="Ad-free for this many days from today (0 turns it off)")

    def handle(self, *args, **options):
        try:
            company = Company.objects.get(name=options["company"])
        except Company.DoesNotExist:
            raise CommandError(f"No company named {options['company']!r}.")
        if options["extra_seats"] is not None:
            if options["extra_seats"] < 0:
                raise CommandError("--extra-seats cannot be negative.")
            company.extra_employee_seats = options["extra_seats"]
        if options["ad_free_days"] is not None:
            days = options["ad_free_days"]
            company.ad_free_until = timezone.now() + datetime.timedelta(days=days) if days > 0 else None
        company.save()
        self.stdout.write(
            f"{company.name}: employee limit {employee_limit(company)}, "
            f"ads {'on' if ads_enabled(company) else 'off'}, "
            f"ad-free until {company.ad_free_until or 'not set'}"
        )
