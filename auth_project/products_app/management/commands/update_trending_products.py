from django.core.management.base import BaseCommand
from django.utils import timezone

from products_app.services.trending_service import refresh_trending_products


class Command(BaseCommand):
    help = 'Refresh the TrendingProduct snapshot table according to TrendingSettings timer.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--force',
            action='store_true',
            help='Ignore the configured timer and refresh immediately.',
        )

    def handle(self, *args, **options):
        force = bool(options.get('force'))
        result = refresh_trending_products(force=force)
        status = result['status']
        now_str = timezone.localtime(timezone.now()).strftime('%Y-%m-%d %H:%M:%S')

        if status == 'refreshed':
            next_at = (
                timezone.localtime(result['next_refresh_at']).strftime('%Y-%m-%d %H:%M:%S')
                if result['next_refresh_at']
                else 'N/A'
            )
            self.stdout.write(
                self.style.SUCCESS(
                    f"[{now_str}] Trending products refreshed ({result['count']} item(s)). Next auto refresh: {next_at}"
                )
            )
        elif status == 'disabled':
            self.stdout.write(f"[{now_str}] Trending auto-refresh is disabled in Admin settings.")
        else:
            next_at = (
                timezone.localtime(result['next_refresh_at']).strftime('%Y-%m-%d %H:%M:%S')
                if result['next_refresh_at']
                else 'N/A'
            )
            self.stdout.write(
                f"[{now_str}] Skipped (not due yet). Next auto refresh: {next_at}"
            )
