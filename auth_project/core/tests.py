from django.test import TestCase
from django.urls import reverse

from .models import FooterColumn, FooterLink, NavigationItem, WebsiteSettings


class CoreSiteSettingsTests(TestCase):
    def test_default_header_and_footer_render_without_db_rows(self):
        response = self.client.get(reverse('home'))
        self.assertEqual(response.status_code, 200)
        self.assertIsNone(response.context['site_settings'])
        self.assertContains(response, 'id="site-header"')
        self.assertContains(response, 'Verve')
        self.assertContains(response, 'class="site-footer"')
        self.assertContains(response, 'id="header-search-form"')

    def test_custom_website_settings_nav_and_footer_links_render(self):
        settings_obj = WebsiteSettings.objects.create(
            site_name='Verve Boutique',
            header_enabled=True,
            footer_enabled=True,
            footer_description='Custom admin managed description.',
            copyright_text='© 2026 Verve Boutique Custom',
        )
        self.assertEqual(settings_obj.pk, 1)

        NavigationItem.objects.create(title='Deals', url='/shop/?sort=price_asc', order=1, is_active=True)
        NavigationItem.objects.create(title='DraftLink', url='/draft/', order=2, is_active=False)

        col = FooterColumn.objects.create(title='Company', order=1, is_active=True)
        FooterLink.objects.create(column=col, title='Catalog', url='/shop/', order=1, is_active=True)
        FooterLink.objects.create(column=col, title='Hidden', url='/hidden/', order=2, is_active=False)

        res = self.client.get(reverse('shop'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Verve Boutique')
        self.assertContains(res, 'Deals')
        self.assertNotContains(res, 'DraftLink')
        self.assertContains(res, 'Company')
        self.assertContains(res, 'Catalog')
        self.assertNotContains(res, 'Hidden')
        self.assertContains(res, 'Custom admin managed description.')
        self.assertContains(res, '© 2026 Verve Boutique Custom')
        self.assertContains(res, 'id="header-search-form"')

    def test_header_and_footer_can_be_disabled_via_website_settings(self):
        WebsiteSettings.objects.create(
            site_name='Minimal Mode',
            header_enabled=False,
            footer_enabled=False,
        )
        res = self.client.get(reverse('home'))
        self.assertEqual(res.status_code, 200)
        self.assertNotContains(res, 'id="site-header"')
        self.assertNotContains(res, 'class="site-footer"')

    def test_seed_core_defaults_creates_orders_nav_and_admin_controls_visibility(self):
        from django.core.management import call_command

        call_command('seed_core_defaults')
        orders_nav = NavigationItem.objects.get(title='Orders')
        self.assertEqual(orders_nav.url, '/orders/')
        self.assertTrue(orders_nav.is_active)
        self.assertTrue(
            FooterLink.objects.filter(column__title='Account & Bag', title='My Orders', url='/orders/').exists()
        )
        self.assertTrue(
            FooterLink.objects.filter(column__title='Account & Bag', title='Profile & Addresses', url='/auth/profile/').exists()
        )

        # When Orders is active in Admin, it appears in header nav
        shop_html = self.client.get(reverse('shop')).content.decode('utf-8')
        primary_nav = shop_html.split('class="primary-nav"', 1)[1].split('</nav>', 1)[0]
        self.assertIn('href="/orders/"', primary_nav)

        # Deactivating Orders in Admin hides it from header nav
        orders_nav.is_active = False
        orders_nav.save()
        updated_html = self.client.get(reverse('shop')).content.decode('utf-8')
        updated_nav = updated_html.split('class="primary-nav"', 1)[1].split('</nav>', 1)[0]
        self.assertNotIn('href="/orders/"', updated_nav)
