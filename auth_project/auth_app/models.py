from django.conf import settings
from django.db import models
from django.utils import timezone

from django.contrib.auth.models import AbstractUser

class User(AbstractUser):
    full_name = models.CharField(max_length=150, blank=True, null=True)
    phone = models.CharField(max_length=20, blank=True, null=True)      
    password = models.CharField(max_length=128)

    @property
    def display_name(self):
        return self.full_name or self.first_name or self.username

    @property
    def display_phone(self):
        if self.phone:
            return self.phone
        profile = getattr(self, 'profile', None)
        return profile.phone if profile and profile.phone else '—'

    def __str__(self):
        return self.username
        
    
class UserProfile(models.Model):
    user = models.OneToOneField(User, on_delete=models.CASCADE, related_name='profile')
    phone = models.CharField(max_length=20)

    def __str__(self):
        return f'{self.user.email} - {self.phone}'


class EmailOTP(models.Model):
    email = models.EmailField()
    otp_hash = models.CharField(max_length=128)
    created_at = models.DateTimeField(auto_now_add=True)
    expire_at = models.DateTimeField()
    is_verified = models.BooleanField(default=False)

    def is_expired(self):
        return timezone.now() > self.expire_at

    def __str__(self):
        return self.email


class Address(models.Model):
    """Saved shipping address linked to a registered user."""

    LABEL_HOME = 'home'
    LABEL_WORK = 'work'
    LABEL_OTHER = 'other'
    LABEL_CHOICES = [
        (LABEL_HOME, 'Home'),
        (LABEL_WORK, 'Work'),
        (LABEL_OTHER, 'Other'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='addresses',
    )
    label = models.CharField(max_length=20, choices=LABEL_CHOICES, default=LABEL_HOME)
    full_name = models.CharField(max_length=150)
    phone = models.CharField(max_length=20)
    address_line1 = models.CharField(max_length=255)
    address_line2 = models.CharField(max_length=255, blank=True, default='')
    city = models.CharField(max_length=100)
    state = models.CharField(max_length=100)
    pincode = models.CharField(max_length=20)
    is_default = models.BooleanField(default=False, db_index=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-is_default', '-updated_at', '-id']
        verbose_name_plural = 'Addresses'

    def save(self, *args, **kwargs):
        if self.user_id and not self.is_default:
            has_other = Address.objects.filter(user_id=self.user_id).exclude(pk=self.pk).exists()
            if not has_other:
                self.is_default = True
        super().save(*args, **kwargs)
        if self.is_default and self.user_id:
            Address.objects.filter(user_id=self.user_id).exclude(pk=self.pk).update(is_default=False)

    @property
    def formatted_address(self):
        parts = [self.address_line1.strip()]
        if self.address_line2 and self.address_line2.strip():
            parts.append(self.address_line2.strip())
        city_state = ', '.join(part for part in [self.city.strip(), self.state.strip()] if part)
        if self.pincode and self.pincode.strip():
            city_state = f'{city_state} - {self.pincode.strip()}' if city_state else self.pincode.strip()
        if city_state:
            parts.append(city_state)
        return ', '.join(part for part in parts if part)

    def __str__(self):
        return f'{self.full_name} ({self.get_label_display()}) - {self.city}'

