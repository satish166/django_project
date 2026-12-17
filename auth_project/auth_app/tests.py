import re
from datetime import timedelta

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .models import EmailOTP

User = get_user_model()


@override_settings(EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend')
class ForgotPasswordFlowTests(TestCase):
    def setUp(self):
        self.email = 'resetuser@example.com'
        self.old_password = 'OldStrongPassword123!'
        self.new_password = 'NewStrongPassword456!'
        self.user = User.objects.create_user(
            username=self.email,
            email=self.email,
            password=self.old_password,
            full_name='Reset User',
            phone='9876543210',
            is_active=True,
        )

    def _extract_latest_otp(self):
        match = re.search(r'\b(\d{6})\b', mail.outbox[-1].body)
        self.assertIsNotNone(match)
        return match.group(1)

    def _start_reset_flow(self, email=None):
        return self.client.post(
            reverse('forgot_password'),
            {'email': self.email if email is None else email},
        )

    def test_login_page_has_forgot_link_and_forgot_page_renders(self):
        login_res = self.client.get(reverse('login'))
        self.assertEqual(login_res.status_code, 200)
        self.assertContains(login_res, reverse('forgot_password'))

        forgot_res = self.client.get(reverse('forgot_password'))
        self.assertEqual(forgot_res.status_code, 200)
        self.assertContains(forgot_res, 'Forgot Password')

    def test_forgot_password_rejects_empty_unknown_or_inactive_email(self):
        User.objects.create_user(
            username='inactive@example.com',
            email='inactive@example.com',
            password=self.old_password,
            full_name='Inactive User',
            phone='9876543211',
            is_active=False,
        )

        for candidate in ('', 'missing@example.com', 'inactive@example.com'):
            res = self._start_reset_flow(candidate)
            self.assertEqual(res.status_code, 200)
            self.assertEqual(len(mail.outbox), 0)
            self.assertNotIn('reset_user_id', self.client.session)

    def test_forgot_password_sends_otp_and_redirects_to_reset(self):
        res = self._start_reset_flow(self.email.upper())
        self.assertRedirects(res, reverse('reset_password'))
        self.assertEqual(self.client.session.get('reset_user_id'), self.user.id)
        self.assertEqual(len(mail.outbox), 1)
        self.assertIn('Password Reset OTP', mail.outbox[0].subject)
        self.assertTrue(EmailOTP.objects.filter(email=self.email).exists())

    def test_reset_password_requires_active_session(self):
        res = self.client.get(reverse('reset_password'))
        self.assertRedirects(res, reverse('forgot_password'))

    def test_reset_password_rejects_invalid_and_expired_otp(self):
        self._start_reset_flow()
        invalid_res = self.client.post(
            reverse('reset_password'),
            {
                'otp': '000000',
                'new_password': self.new_password,
                'confirm_password': self.new_password,
            },
        )
        self.assertEqual(invalid_res.status_code, 200)
        self.assertContains(invalid_res, 'Invalid OTP.')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.old_password))

        otp = self._extract_latest_otp()
        EmailOTP.objects.filter(email=self.email).update(
            expire_at=timezone.now() - timedelta(minutes=1),
        )
        expired_res = self.client.post(
            reverse('reset_password'),
            {
                'otp': otp,
                'new_password': self.new_password,
                'confirm_password': self.new_password,
            },
        )
        self.assertEqual(expired_res.status_code, 200)
        self.assertContains(expired_res, 'OTP expired.')

    def test_reset_password_validates_match_and_strength_before_consuming_otp(self):
        self._start_reset_flow()
        otp = self._extract_latest_otp()

        mismatch_res = self.client.post(
            reverse('reset_password'),
            {
                'otp': otp,
                'new_password': self.new_password,
                'confirm_password': 'DifferentPassword123!',
            },
        )
        self.assertEqual(mismatch_res.status_code, 200)
        self.assertContains(mismatch_res, 'Passwords do not match.')
        self.assertTrue(EmailOTP.objects.filter(email=self.email).exists())

        weak_res = self.client.post(
            reverse('reset_password'),
            {
                'otp': otp,
                'new_password': '123',
                'confirm_password': '123',
            },
        )
        self.assertEqual(weak_res.status_code, 200)
        self.assertTrue(EmailOTP.objects.filter(email=self.email).exists())

    def test_resend_reset_otp_replaces_otp_and_succeeds(self):
        self._start_reset_flow()
        resend_res = self.client.post(reverse('resend_reset_otp'), follow=True)
        self.assertRedirects(resend_res, reverse('reset_password'))
        self.assertEqual(len(mail.outbox), 2)
        self.assertContains(resend_res, f'A new OTP has been sent to {self.email}.')

        new_otp = self._extract_latest_otp()
        reset_res = self.client.post(
            reverse('reset_password'),
            {
                'otp': new_otp,
                'new_password': self.new_password,
                'confirm_password': self.new_password,
            },
            follow=True,
        )
        self.assertRedirects(reset_res, reverse('login'))
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password(self.new_password))

    def test_complete_password_reset_updates_password_and_allows_login(self):
        self._start_reset_flow()
        otp = self._extract_latest_otp()

        reset_res = self.client.post(
            reverse('reset_password'),
            {
                'otp': otp,
                'new_password': self.new_password,
                'confirm_password': self.new_password,
            },
            follow=True,
        )
        self.assertRedirects(reset_res, reverse('login'))
        self.assertContains(
            reset_res,
            'Password reset successful. Please login with your new password.',
        )
        self.assertIsNone(self.client.session.get('reset_user_id'))
        self.assertFalse(EmailOTP.objects.filter(email=self.email).exists())

        old_login = self.client.post(
            reverse('login'),
            {'email': self.email, 'password': self.old_password},
        )
        self.assertEqual(old_login.status_code, 200)
        self.assertContains(old_login, 'Invalid email or password.')

        new_login = self.client.post(
            reverse('login'),
            {'email': self.email, 'password': self.new_password},
        )
        self.assertRedirects(new_login, reverse('dashboard'))


class ProfileAndAddressTests(TestCase):
    def setUp(self):
        self.password = 'StrongPass123!'
        self.user = User.objects.create_user(
            username='alice@example.com',
            email='alice@example.com',
            password=self.password,
            full_name='Alice Sharma',
            phone='9876543210',
            is_active=True,
        )
        self.other_user = User.objects.create_user(
            username='bob@example.com',
            email='bob@example.com',
            password=self.password,
            full_name='Bob Verma',
            phone='9123456789',
            is_active=True,
        )

    def test_login_supports_safe_next_redirect(self):
        checkout_url = reverse('checkout')
        res = self.client.post(
            reverse('login'),
            {'email': 'alice@example.com', 'password': self.password, 'next': checkout_url},
        )
        self.assertRedirects(res, checkout_url, fetch_redirect_response=False)

        self.client.logout()
        unsafe_res = self.client.post(
            reverse('login'),
            {'email': 'alice@example.com', 'password': self.password, 'next': 'https://evil.example.com/phish'},
        )
        self.assertRedirects(unsafe_res, reverse('dashboard'))

    def test_profile_updates_user_details_and_enforces_email_uniqueness(self):
        from .models import UserProfile

        profile_url = reverse('profile')
        anon_res = self.client.get(profile_url)
        self.assertRedirects(anon_res, f"{reverse('login')}?next={profile_url}", fetch_redirect_response=False)

        self.client.force_login(self.user)
        dup_res = self.client.post(
            profile_url,
            {
                'action': 'update_details',
                'full_name': 'Alice Updated',
                'email': 'bob@example.com',
                'phone': '+91 9988776655',
            },
        )
        self.assertEqual(dup_res.status_code, 200)
        self.assertContains(dup_res, 'already linked to another account')
        self.user.refresh_from_db()
        self.assertEqual(self.user.email, 'alice@example.com')

        ok_res = self.client.post(
            profile_url,
            {
                'action': 'update_details',
                'full_name': 'Alice Kaur',
                'email': 'alice.kaur@example.com',
                'phone': '+91 9988776655',
            },
            follow=True,
        )
        self.assertRedirects(ok_res, profile_url)
        self.user.refresh_from_db()
        self.assertEqual(self.user.full_name, 'Alice Kaur')
        self.assertEqual(self.user.first_name, 'Alice')
        self.assertEqual(self.user.email, 'alice.kaur@example.com')
        self.assertEqual(self.user.username, 'alice.kaur@example.com')
        self.assertEqual(self.user.phone, '+91 9988776655')
        self.assertEqual(UserProfile.objects.get(user=self.user).phone, '+91 9988776655')

    def test_profile_password_update_works_and_keeps_session(self):
        self.client.force_login(self.user)
        res = self.client.post(
            reverse('profile'),
            {
                'action': 'update_password',
                'current_password': self.password,
                'new_password': 'BrandNewPassword789!',
                'confirm_password': 'BrandNewPassword789!',
            },
            follow=True,
        )
        self.assertRedirects(res, reverse('profile'))
        self.assertContains(res, 'Your password has been changed successfully.')
        self.user.refresh_from_db()
        self.assertTrue(self.user.check_password('BrandNewPassword789!'))

    def test_address_crud_default_switching_and_isolation(self):
        from .models import Address

        self.client.force_login(self.user)
        profile_url = reverse('profile')

        # First saved address automatically becomes default
        self.client.post(
            profile_url,
            {
                'action': 'save_address',
                'label': 'home',
                'full_name': 'Alice Sharma',
                'phone': '9876543210',
                'address_line1': '12 Rose Avenue',
                'address_line2': 'Phase 2',
                'city': 'Mohali',
                'state': 'Punjab',
                'pincode': '160055',
            },
        )
        first = Address.objects.get(user=self.user)
        self.assertTrue(first.is_default)

        # Second address marked as default switches default flag cleanly
        self.client.post(
            profile_url,
            {
                'action': 'save_address',
                'label': 'work',
                'full_name': 'Alice Office',
                'phone': '9876500001',
                'address_line1': 'Plot 42 IT Park',
                'address_line2': '',
                'city': 'Chandigarh',
                'state': 'Chandigarh',
                'pincode': '160101',
                'is_default': 'on',
            },
        )
        self.assertEqual(Address.objects.filter(user=self.user).count(), 2)
        first.refresh_from_db()
        second = Address.objects.get(user=self.user, label='work')
        self.assertFalse(first.is_default)
        self.assertTrue(second.is_default)

        # Edit address
        self.client.post(
            reverse('edit_address', args=[first.pk]),
            {
                'label': 'home',
                'full_name': 'Alice Home Updated',
                'phone': '9876543210',
                'address_line1': '99 Rose Avenue',
                'address_line2': '',
                'city': 'Mohali',
                'state': 'Punjab',
                'pincode': '160059',
            },
        )
        first.refresh_from_db()
        self.assertEqual(first.full_name, 'Alice Home Updated')
        self.assertEqual(first.pincode, '160059')

        # Deleting current default promotes remaining address
        self.client.post(reverse('delete_address', args=[second.pk]))
        first.refresh_from_db()
        self.assertTrue(first.is_default)

        # Other user cannot edit or delete Alice's address
        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(reverse('edit_address', args=[first.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('delete_address', args=[first.pk])).status_code, 404)


class PincodeLookupTests(TestCase):
    def _mock_urlopen_payload(self, payload_obj):
        import json
        from unittest.mock import MagicMock

        mock_resp = MagicMock()
        mock_resp.read.return_value = json.dumps(payload_obj).encode('utf-8')
        mock_resp.__enter__.return_value = mock_resp
        mock_resp.__exit__.return_value = False
        return mock_resp

    def test_pincode_lookup_rejects_invalid_pincode_without_external_call(self):
        from unittest.mock import patch

        with patch('auth_app.pincode_service.urllib.request.urlopen') as mock_urlopen:
            res = self.client.get(reverse('pincode_lookup'), {'pincode': '1234'})

        self.assertEqual(res.status_code, 400)
        self.assertIn('6-digit Indian PIN code', res.json()['error'])
        mock_urlopen.assert_not_called()

    def test_pincode_lookup_parses_city_and_state_and_skips_na_district(self):
        from unittest.mock import patch

        sample_response = [
            {
                'Status': 'Success',
                'Message': 'Number of pincode(s) found:1',
                'PostOffice': [
                    {
                        'Name': 'Balongi',
                        'District': 'Rupnagar',
                        'Block': 'S.A.S.Nagar (Mohali)',
                        'State': 'Punjab',
                    }
                ],
            }
        ]
        with patch(
            'auth_app.pincode_service.urllib.request.urlopen',
            return_value=self._mock_urlopen_payload(sample_response),
        ):
            res = self.client.get(reverse('pincode_lookup'), {'pincode': '160055'})

        self.assertEqual(res.status_code, 200)
        self.assertEqual(
            res.json(),
            {
                'pincode': '160055',
                'city': 'Rupnagar',
                'state': 'Punjab',
                'post_office': 'Balongi',
            },
        )

        # Falls back to Block/Division if District is NA
        fallback_response = [
            {
                'Status': 'Success',
                'PostOffice': [
                    {
                        'Name': 'Connaught Place',
                        'District': 'NA',
                        'Block': 'New Delhi',
                        'State': 'Delhi',
                    }
                ],
            }
        ]
        with patch(
            'auth_app.pincode_service.urllib.request.urlopen',
            return_value=self._mock_urlopen_payload(fallback_response),
        ):
            fallback_res = self.client.get(reverse('pincode_lookup'), {'pincode': '110001'})
        self.assertEqual(fallback_res.status_code, 200)
        self.assertEqual(fallback_res.json()['city'], 'New Delhi')
        self.assertEqual(fallback_res.json()['state'], 'Delhi')

    def test_pincode_lookup_handles_not_found_and_upstream_errors(self):
        import urllib.error
        from unittest.mock import patch

        error_payload = [{'Message': 'No records found', 'Status': 'Error', 'PostOffice': None}]
        with patch(
            'auth_app.pincode_service.urllib.request.urlopen',
            return_value=self._mock_urlopen_payload(error_payload),
        ):
            not_found_res = self.client.get(reverse('pincode_lookup'), {'pincode': '999999'})
        self.assertEqual(not_found_res.status_code, 404)
        self.assertIn('No records found', not_found_res.json()['error'])

        with patch(
            'auth_app.pincode_service.urllib.request.urlopen',
            side_effect=urllib.error.URLError('timeout'),
        ):
            down_res = self.client.get(reverse('pincode_lookup'), {'pincode': '110001'})
        self.assertEqual(down_res.status_code, 502)
        self.assertIn('manually', down_res.json()['error'])

    def test_pincode_autofill_hooks_rendered_on_profile_page(self):
        user = User.objects.create_user(
            username='pinuser@example.com',
            email='pinuser@example.com',
            password='StrongPassword123!',
            is_active=True,
        )
        self.client.force_login(user)
        res = self.client.get(reverse('profile'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'data-pincode-group')
        self.assertContains(res, reverse('pincode_lookup'))
        self.assertContains(res, 'js/pincode_lookup.js')
        self.assertNotContains(res, 'data-pincode-btn')
        self.assertNotContains(res, 'account-modal')
        self.assertNotContains(res, 'Account Quick View')
        html = res.content.decode('utf-8')
        dropdown_html = html.split('class="profile-dropdown"', 1)[1].split('</div>\n            </details>', 1)[0]
        self.assertIn('Profile &amp; Addresses', dropdown_html)
        self.assertIn('My Orders', dropdown_html)
        self.assertIn('Sign Out', dropdown_html)
        self.assertNotIn('My Wishlist', dropdown_html)
        self.assertNotIn('My Storefront', dropdown_html)
        self.assertNotIn('Shopping Cart', dropdown_html)


class EmailOTPQuickLoginTests(TestCase):
    def setUp(self):
        from django.core.cache import cache
        cache.clear()

    def test_guest_cart_merges_on_new_email_otp_account_and_set_password(self):
        import re
        from django.core import mail
        from products_app.models import CartItem, Category, Product

        cat = Category.objects.create(name='Electronics', slug='electronics')
        prod = Product.objects.create(
            category=cat,
            name='Wireless Headphones',
            price='1999.00',
            description='Audio',
            stock=5,
            available=True,
        )

        # Guest adds item to session cart
        add_res = self.client.post(
            reverse('add-to-cart', args=[prod.id]),
            {'quantity': '2'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(add_res.status_code, 200)
        self.assertEqual(self.client.session.get('guest_cart'), {str(prod.id): 2})

        # Login page shows Email OTP button with next=/checkout/
        login_res = self.client.get(reverse('login'), {'next': reverse('checkout')})
        self.assertContains(login_res, 'Continue with Email OTP')

        # Request OTP for brand-new email
        email = 'newbuyer@example.com'
        send_res = self.client.post(
            reverse('email_otp_login'),
            {'email': email, 'next': reverse('checkout')},
        )
        self.assertRedirects(send_res, reverse('verify_email_otp_login'))
        self.assertEqual(len(mail.outbox), 1)
        otp = re.search(r'\b(\d{6})\b', mail.outbox[0].body).group(1)

        # Wrong OTP fails
        bad_res = self.client.post(reverse('verify_email_otp_login'), {'otp': '000000'})
        self.assertEqual(bad_res.status_code, 200)
        self.assertFalse(User.objects.filter(email=email).exists())

        # Correct OTP creates passwordless user, merges cart, redirects to /checkout/
        ok_res = self.client.post(reverse('verify_email_otp_login'), {'otp': otp})
        self.assertRedirects(ok_res, reverse('checkout'))

        user = User.objects.get(email=email)
        self.assertTrue(user.is_active)
        self.assertFalse(user.has_usable_password())
        self.assertEqual(CartItem.objects.get(user=user, product=prod).quantity, 2)
        self.assertFalse(self.client.session.get('guest_cart'))

        # Profile shows Set Password (no Current Password field) and saves cleanly
        prof_get = self.client.get(reverse('profile'))
        self.assertContains(prof_get, 'Set Password')
        self.assertNotContains(prof_get, 'Enter current password')

        pw_res = self.client.post(
            reverse('profile'),
            {
                'action': 'update_password',
                'new_password': 'StrongNewPassword99!',
                'confirm_password': 'StrongNewPassword99!',
            },
        )
        self.assertRedirects(pw_res, reverse('profile'))
        user.refresh_from_db()
        self.assertTrue(user.has_usable_password())
        self.assertTrue(user.check_password('StrongNewPassword99!'))

    def test_existing_user_otp_login_preserves_password_and_rate_limits(self):
        import re
        from django.core import mail

        existing = User.objects.create_user(
            username='existing@example.com',
            email='existing@example.com',
            password='OriginalPassword123!',
            is_active=True,
        )
        self.client.post(reverse('email_otp_login'), {'email': existing.email})
        otp = re.search(r'\b(\d{6})\b', mail.outbox[-1].body).group(1)

        ok_res = self.client.post(reverse('verify_email_otp_login'), {'otp': otp})
        self.assertRedirects(ok_res, reverse('dashboard'))

        existing.refresh_from_db()
        self.assertTrue(existing.check_password('OriginalPassword123!'))

        # Logout and hit rate limit on 6th OTP request within 10 minutes
        self.client.logout()
        for _ in range(4):
            self.client.post(reverse('email_otp_login'), {'email': existing.email})
        limited = self.client.post(reverse('email_otp_login'), {'email': existing.email})
        self.assertContains(limited, 'Too many OTP requests')



