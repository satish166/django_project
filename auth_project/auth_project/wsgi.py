"""
WSGI config for auth_project project.

It exposes the WSGI callable as a module-level variable named ``application``.

For more information on this file, see
https://docs.djangoproject.com/en/6.1/howto/deployment/wsgi/
"""

import logging
import os

from django.core.wsgi import get_wsgi_application

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'auth_project.settings')

application = get_wsgi_application()

logger = logging.getLogger(__name__)

_REQUIRED_MIGRATIONS = {
    ('auth_app', '0003_address'),
    ('core', '0001_initial'),
    ('products_app', '0008_trendingsettings_trendingproduct'),
    ('ai_assistant', '0001_initial'),
    ('ai_assistant', '0002_agentidempotencykey'),
    ('ai_assistant', '0003_agentauditlog'),
}
_ADVISORY_LOCK_ID = 73492108


def _has_required_migrations(connection):
    try:
        with connection.cursor() as cursor:
            cursor.execute(
                'SELECT app, name FROM django_migrations WHERE '
                '(app = %s AND name = %s) OR '
                '(app = %s AND name = %s) OR '
                '(app = %s AND name = %s) OR '
                '(app = %s AND name = %s) OR '
                '(app = %s AND name = %s) OR '
                '(app = %s AND name = %s)',
                [
                    'auth_app', '0003_address',
                    'core', '0001_initial',
                    'products_app', '0008_trendingsettings_trendingproduct',
                    'ai_assistant', '0001_initial',
                    'ai_assistant', '0002_agentidempotencykey',
                    'ai_assistant', '0003_agentauditlog',
                ],
            )
            found = {(row[0], row[1]) for row in cursor.fetchall()}
        return _REQUIRED_MIGRATIONS.issubset(found)
    except Exception:
        return False


def _ensure_vercel_migrations():
    """Run pending migrations and safe idempotent seeds once on Vercel when schema lags behind."""
    if os.environ.get('VERCEL', '').strip().lower() not in {'1', 'true', 'yes', 'on'}:
        return

    from django.core.management import call_command
    from django.db import connection

    try:
        if _has_required_migrations(connection):
            return

        locked = False
        try:
            if connection.vendor == 'postgresql':
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_lock(%s)', [_ADVISORY_LOCK_ID])
                    locked = True

            if not _has_required_migrations(connection):
                logger.info('Applying pending Vercel database migrations and defaults...')
                call_command('migrate', interactive=False, verbosity=1)
                call_command('seed_core_defaults')
                call_command('update_trending_products', force=True)
                logger.info('Vercel database bootstrap completed successfully.')
        finally:
            if locked:
                with connection.cursor() as cursor:
                    cursor.execute('SELECT pg_advisory_unlock(%s)', [_ADVISORY_LOCK_ID])
    except Exception:
        logger.exception('Vercel auto-migration bootstrap failed.')
    finally:
        connection.close()


_ensure_vercel_migrations()
