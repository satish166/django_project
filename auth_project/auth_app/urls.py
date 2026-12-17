
from django.urls import path
from . import profile_views, views

urlpatterns = [
    path('register/', views.register_view, name='register'),
    path('login/', views.login_view, name='login'),
    path('logout/', views.logout_view, name='logout'),
    path('dashboard/', views.dashboard_view, name='dashboard'),
    path('profile/', profile_views.profile_view, name='profile'),
    path('addresses/<int:pk>/edit/', profile_views.edit_address_view, name='edit_address'),
    path('addresses/<int:pk>/delete/', profile_views.delete_address_view, name='delete_address'),
    path('addresses/<int:pk>/default/', profile_views.set_default_address_view, name='set_default_address'),
    path('pincode-lookup/', profile_views.pincode_lookup_view, name='pincode_lookup'),
    path('delete-account/', views.delete_account_view, name='delete_account'),

    # OTP Verification
    path('verify-otp/', views.verify_otp_view, name='verify_otp'),
    path('resend-otp/', views.resend_otp_view, name='resend_otp'),

    # Passwordless Email OTP Quick Sign-In / Auto-Account
    path('email-otp/', views.email_otp_login_view, name='email_otp_login'),
    path('email-otp/verify/', views.verify_email_otp_login_view, name='verify_email_otp_login'),
    path('email-otp/resend/', views.resend_email_otp_login_view, name='resend_email_otp_login'),

    # Forgot / Reset Password
    path('forgot-password/', views.forgot_password_view, name='forgot_password'),
    path('reset-password/', views.reset_password_view, name='reset_password'),
    path('resend-reset-otp/', views.resend_reset_otp_view, name='resend_reset_otp'),
]
