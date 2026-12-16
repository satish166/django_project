from django.core.management.base import BaseCommand
from django.db import transaction

from core.models import FooterColumn, FooterLink, NavigationItem, WebsiteSettings
from products_app.models import Category


class Command(BaseCommand):
    help = 'Seed default WebsiteSettings, Header Menu Items, and Footer Columns/Links.'

    def handle(self, *args, **options):
        with transaction.atomic():
            WebsiteSettings.objects.get_or_create(
                pk=1,
                defaults={
                    'site_name': 'Verve Store',
                    'header_enabled': True,
                    'footer_enabled': True,
                    'footer_description': (
                        'Curated everyday essentials, desk gear, and lifestyle accessories — '
                        'designed for fast discovery with visual search and effortless shopping.'
                    ),
                    'copyright_text': '© 2026 Verve Store. Curated Essentials & Smart Shopping.',
                },
            )

            default_nav = [
                ('Home', '/', 1),
                ('Shop', '/shop/', 2),
                ('Orders', '/orders/', 3),
            ]
            for title, url, order in default_nav:
                NavigationItem.objects.get_or_create(
                    title=title,
                    defaults={'url': url, 'order': order, 'is_active': True},
                )

            category_links = [
                (cat.name, f'/shop/?category={cat.slug}', idx)
                for idx, cat in enumerate(Category.objects.order_by('id')[:4], start=1)
            ] or [('Browse Catalog', '/shop/', 1)]

            default_columns = [
                (
                    'Shop & Discover',
                    1,
                    [
                        ('Home Dashboard', '/', 1),
                        ('All Products (Catalog)', '/shop/', 2),
                        ('Search by Image', '#visual-search-modal', 3),
                        ('Saved Wishlist', '/wishlist/', 4),
                    ],
                ),
                ('Categories', 2, category_links),
                (
                    'Account & Bag',
                    3,
                    [
                        ('Shopping Cart', '/cart/', 1),
                        ('Sign In', '/auth/login/', 2),
                        ('Create Account', '/auth/register/', 3),
                        ('My Orders', '/orders/', 4),
                        ('Profile & Addresses', '/auth/profile/', 5),
                    ],
                ),
            ]

            for col_title, col_order, links in default_columns:
                col, _ = FooterColumn.objects.get_or_create(
                    title=col_title,
                    defaults={'order': col_order, 'is_active': True},
                )
                for link_title, link_url, link_order in links:
                    FooterLink.objects.get_or_create(
                        column=col,
                        title=link_title,
                        defaults={'url': link_url, 'order': link_order, 'is_active': True},
                    )

        self.stdout.write(self.style.SUCCESS('Seeded default core WebsiteSettings, NavigationItem, and Footer rows.'))
