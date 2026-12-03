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
