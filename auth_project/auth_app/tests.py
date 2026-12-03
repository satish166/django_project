import re
from django.core import mail
from django.test import TestCase, override_settings
from django.urls import reverse

from .models import EmailOTP, User


@override_settings(
    EMAIL_BACKEND='django.core.mail.backends.locmem.EmailBackend',
    DEFAULT_FROM_EMAIL='noreply@example.com',
)
class AuthOtpFlowTests(TestCase):
    def test_register_sends_otp_and_verifies_user(self):
        register_res = self.client.post(
            reverse('register'),
            {
                'full_name': 'Test User',
                'phone': '9876543210',
                'email': 'testuser@example.com',
                'password1': 'StrongPass987!',
                'password2': 'StrongPass987!',
            },
        )
        self.assertRedirects(register_res, reverse('verify_otp'))
        self.assertEqual(len(mail.outbox), 1)
        self.assertEqual(mail.outbox[0].to, ['testuser@example.com'])

        match = re.search(r'\b(\d{6})\b', mail.outbox[0].body)
        self.assertIsNotNone(match)
        otp_code = match.group(1)

        user = User.objects.get(email='testuser@example.com')
        self.assertFalse(user.is_active)

        verify_res = self.client.post(reverse('verify_otp'), {'otp': otp_code})
        self.assertRedirects(verify_res, reverse('dashboard'))

        user.refresh_from_db()
        self.assertTrue(user.is_active)
        self.assertFalse(EmailOTP.objects.filter(email='testuser@example.com').exists())
