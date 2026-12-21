from django.core.management.base import BaseCommand

from products_app.services.order_lifecycle import advance_order_lifecycle


class Command(BaseCommand):
    help = 'Automatically advance eligible orders (pending -> confirmed -> shipped, delivered -> completed) and optionally trigger Twilio delivery calls.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--trigger-calls',
            action='store_true',
            help='Trigger Twilio delivery confirmation calls for shipped orders due today or earlier.',
        )

    def handle(self, *args, **options):
        summary = advance_order_lifecycle(trigger_calls=bool(options['trigger_calls']))
        counts = summary['counts']
        self.stdout.write(
            self.style.SUCCESS(
                f"Order lifecycle updated: confirmed={counts['confirmed']}, "
                f"shipped={counts['shipped']}, completed={counts['completed']}, "
                f"calls_triggered={counts['calls_triggered']}, call_errors={counts['call_errors']}"
            )
        )
