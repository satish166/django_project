from django.core.management.base import BaseCommand

from products_app.services.order_lifecycle import advance_order_lifecycle


class Command(BaseCommand):
    help = 'Automatically advance eligible orders (pending -> confirmed -> shipped, delivered -> completed) and send customer emails.'

    def handle(self, *args, **options):
        summary = advance_order_lifecycle()
        counts = summary['counts']
        self.stdout.write(
            self.style.SUCCESS(
                f"Order lifecycle updated: confirmed={counts['confirmed']}, "
                f"shipped={counts['shipped']}, completed={counts['completed']}, "
                f"emails_sent={counts['emails_sent']}, email_errors={counts['email_errors']}"
            )
        )
