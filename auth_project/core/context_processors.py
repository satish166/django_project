from django.db import OperationalError, ProgrammingError
from django.db.models import Prefetch

from .models import FooterColumn, FooterLink, NavigationItem, WebsiteSettings


def global_site_data(request):
    """Provide active WebsiteSettings, NavigationItem links, and FooterColumn links to all templates."""
    try:
        site_settings = WebsiteSettings.objects.first()

        header_items = list(
            NavigationItem.objects.filter(is_active=True).order_by('order', 'id')
        )

        footer_columns = list(
            FooterColumn.objects.filter(is_active=True)
            .prefetch_related(
                Prefetch(
                    'links',
                    queryset=FooterLink.objects.filter(is_active=True).order_by('order', 'id'),
                )
            )
            .order_by('order', 'id')
        )
    except (OperationalError, ProgrammingError):
        site_settings = None
        header_items = []
        footer_columns = []

    return {
        'site_settings': site_settings,
        'header_items': header_items,
        'footer_columns': footer_columns,
    }
