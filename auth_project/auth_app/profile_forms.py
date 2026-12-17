import re

from django import forms
from django.contrib.auth import password_validation
from django.db.models import Q

from .models import Address, User, UserProfile


PHONE_RE = re.compile(r'^[0-9+\-\s()]{7,20}$')


class UserDetailsForm(forms.Form):
    """Allow authenticated users to update full name, email, and phone number."""

    full_name = forms.CharField(
        max_length=150,
        required=True,
        label='Full Name',
        widget=forms.TextInput(attrs={'placeholder': 'Enter your full name', 'autocomplete': 'name'}),
    )
    email = forms.EmailField(
        max_length=254,
        required=True,
        label='Email Address',
        widget=forms.EmailInput(attrs={'placeholder': 'you@example.com', 'autocomplete': 'email'}),
    )
    phone = forms.CharField(
        max_length=20,
        required=False,
        label='Phone Number',
        widget=forms.TextInput(attrs={'placeholder': 'e.g. +91 9876543210', 'autocomplete': 'tel'}),
    )

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        if user is not None and 'initial' not in kwargs:
            kwargs['initial'] = {
                'full_name': user.full_name or user.first_name or '',
                'email': user.email or '',
                'phone': user.phone or getattr(getattr(user, 'profile', None), 'phone', '') or '',
            }
        super().__init__(*args, **kwargs)

    def clean_full_name(self):
        value = ' '.join((self.cleaned_data.get('full_name') or '').split())
        if not value:
            raise forms.ValidationError('Please enter your full name.')
        return value

    def clean_email(self):
        email = (self.cleaned_data.get('email') or '').strip().lower()
        if not email:
            raise forms.ValidationError('Please enter a valid email address.')
        conflict = User.objects.filter(
            Q(email__iexact=email) | Q(username__iexact=email)
        )
        if self.user is not None:
            conflict = conflict.exclude(pk=self.user.pk)
        if conflict.exists():
            raise forms.ValidationError('This email address is already linked to another account.')
        return email

    def clean_phone(self):
        phone = ' '.join((self.cleaned_data.get('phone') or '').split())
        if not phone:
            return ''
        digits_only = re.sub(r'\D', '', phone)
        if not PHONE_RE.match(phone) or not (7 <= len(digits_only) <= 15):
            raise forms.ValidationError('Enter a valid phone number (7 to 15 digits).')
        return phone

    def save(self):
        user = self.user
        old_email = (user.email or '').strip().lower()
        new_email = self.cleaned_data['email']
        full_name = self.cleaned_data['full_name']
        phone = self.cleaned_data['phone']

        user.full_name = full_name
        user.first_name = full_name.split(' ')[0][:150]
        user.email = new_email
        user.phone = phone or None
        if not user.username or user.username.strip().lower() == old_email:
            user.username = new_email
        user.save()

        UserProfile.objects.update_or_create(
            user=user,
            defaults={'phone': phone},
        )
        return user


class UserPasswordUpdateForm(forms.Form):
    """Validate and update a signed-in user's password."""

    current_password = forms.CharField(
        required=True,
        label='Current Password',
        widget=forms.PasswordInput(attrs={'placeholder': 'Enter current password', 'autocomplete': 'current-password'}),
    )
    new_password = forms.CharField(
        required=True,
        label='New Password',
        widget=forms.PasswordInput(attrs={'placeholder': 'Enter new password', 'autocomplete': 'new-password'}),
    )
    confirm_password = forms.CharField(
        required=True,
        label='Confirm New Password',
        widget=forms.PasswordInput(attrs={'placeholder': 'Confirm new password', 'autocomplete': 'new-password'}),
    )

    def __init__(self, *args, user=None, **kwargs):
        self.user = user
        self.requires_current_password = True if user is None else user.has_usable_password()
        super().__init__(*args, **kwargs)
        if not self.requires_current_password:
            self.fields['current_password'].required = False

    def clean_current_password(self):
        if not self.requires_current_password:
            return ''
        current = self.cleaned_data.get('current_password') or ''
        if self.user is not None and not self.user.check_password(current):
            raise forms.ValidationError('Current password is incorrect.')
        return current

    def clean(self):
        cleaned = super().clean()
        new_password = cleaned.get('new_password')
        confirm_password = cleaned.get('confirm_password')
        if new_password and confirm_password and new_password != confirm_password:
            self.add_error('confirm_password', 'New password and confirm password do not match.')
        if new_password and self.user is not None:
            password_validation.validate_password(new_password, user=self.user)
        return cleaned

    def save(self):
        self.user.set_password(self.cleaned_data['new_password'])
        self.user.save(update_fields=['password'])
        return self.user


class AddressForm(forms.ModelForm):
    """Create or update a shipping address for checkout and profile."""

    class Meta:
        model = Address
        fields = [
            'label',
            'full_name',
            'phone',
            'address_line1',
            'address_line2',
            'city',
            'state',
            'pincode',
            'is_default',
        ]
        widgets = {
            'label': forms.Select(),
            'full_name': forms.TextInput(attrs={'placeholder': 'Recipient full name'}),
            'phone': forms.TextInput(attrs={'placeholder': '10-digit mobile number'}),
            'address_line1': forms.TextInput(attrs={'placeholder': 'House / Flat no., Building, Street'}),
            'address_line2': forms.TextInput(attrs={'placeholder': 'Landmark, Area (optional)'}),
            'city': forms.TextInput(attrs={'placeholder': 'City / Town'}),
            'state': forms.TextInput(attrs={'placeholder': 'State'}),
            'pincode': forms.TextInput(attrs={'placeholder': 'PIN / Postal code'}),
        }

    def clean_full_name(self):
        value = ' '.join((self.cleaned_data.get('full_name') or '').split())
        if not value:
            raise forms.ValidationError('Recipient name is required.')
        return value

    def clean_phone(self):
        phone = ' '.join((self.cleaned_data.get('phone') or '').split())
        digits_only = re.sub(r'\D', '', phone)
        if not phone or not PHONE_RE.match(phone) or not (7 <= len(digits_only) <= 15):
            raise forms.ValidationError('Enter a valid delivery contact number.')
        return phone

    def clean_address_line1(self):
        value = ' '.join((self.cleaned_data.get('address_line1') or '').split())
        if not value:
            raise forms.ValidationError('Street / House address is required.')
        return value

    def clean_address_line2(self):
        return ' '.join((self.cleaned_data.get('address_line2') or '').split())

    def clean_city(self):
        value = ' '.join((self.cleaned_data.get('city') or '').split())
        if not value:
            raise forms.ValidationError('City is required.')
        return value

    def clean_state(self):
        value = ' '.join((self.cleaned_data.get('state') or '').split())
        if not value:
            raise forms.ValidationError('State is required.')
        return value

    def clean_pincode(self):
        value = (self.cleaned_data.get('pincode') or '').strip()
        if len(value) < 4:
            raise forms.ValidationError('Enter a valid PIN / postal code.')
        return value
