"""Rebuild or check the lineup totals the API reads."""

from django.conf import settings
from django.core.management.base import BaseCommand, CommandError

from app.helpers.totals import count_wrong_totals, rebuild_totals


class Command(BaseCommand):
    help = (
        "Rebuild the lineup totals from the saved possessions. The API keeps using "
        "the old totals until the rebuild finishes."
    )

    def add_arguments(self, parser):
        parser.add_argument(
            "--check",
            action="store_true",
            help="Compare the totals with the saved possessions without changing them",
        )

    def handle(self, *args, **options):
        database = settings.DATABASES["default"]
        self.stdout.write(f"Database: {database['NAME']} on {database['HOST']}")

        if options["check"]:
            wrong = count_wrong_totals()
            if wrong:
                raise CommandError(
                    f"{wrong} lineup totals are wrong. Run this command without "
                    "--check to rebuild them."
                )
            self.stdout.write(self.style.SUCCESS("All lineup totals are correct"))
            return

        rows = rebuild_totals()
        self.stdout.write(self.style.SUCCESS(f"Rebuilt {rows} lineup totals"))
