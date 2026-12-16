import logging
import random
from datetime import timedelta

from django.contrib import messages
from django.shortcuts import redirect, render
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from django.contrib.auth.password_validation import validate_password
from django.core.exceptions import ValidationError
from .models import *
from django.contrib.auth.hashers import make_password, check_password
from django.core.mail import send_mail
from django.utils import timezone

from .forms import RegisterForm
from .models import EmailOTP, UserProfile
from products_app.views import home_dashboard_view

logger = logging.getLogger(__name__)


def send_otp(email, subject='Email Verification OTP', purpose=None):
    otp = str(random.randint(100000, 999999))

    EmailOTP.objects.filter(email=email).delete()

    EmailOTP.objects.create(
        email=email,
        otp_hash=make_password(otp),
        expire_at=timezone.now() + timedelta(minutes=5)
    )

    otp_label = f'{purpose} OTP' if purpose else 'OTP'
    send_mail(
        subject=subject,
        message=f'Your {otp_label} is {otp}. It expires in 5 minutes.',
        from_email=None,
        recipient_list=[email],
        fail_silently=False,
    )


def _verify_user_otp(email, otp):
    """Validate an email OTP and return ``(otp_record, error_message)``."""
    otp_record = EmailOTP.objects.filter(
        email=email
    ).order_by('-created_at').first()

    if not otp_record:
        return None, 'OTP not found. Please resend OTP.'
    if otp_record.is_expired():
        return None, 'OTP expired. Please resend OTP.'
    if not check_password(otp, otp_record.otp_hash):
        return None, 'Invalid OTP.'
    return otp_record, None


def _get_reset_user(request):
    """Return the active user stored in the password-reset session, or ``None``."""
    user_id = request.session.get('reset_user_id')
    if not user_id:
        return None
    return User.objects.filter(id=user_id, is_active=True).first()


# Register View
def register_view(request):
    if request.method == 'POST':
        form = RegisterForm(request.POST)

        if form.is_valid():
            user = form.save(commit=False)

            email = form.cleaned_data['email'][:150]
            full_name = form.cleaned_data['full_name'].strip()
            user.username = email
            user.email = email
            user.phone = form.cleaned_data['phone'].strip()
            user.full_name = full_name
            user.first_name = full_name[:150]
            user.set_password(form.cleaned_data['password1'])

            user.is_active = False
            user.save()

            UserProfile.objects.create(
                user=user,
                phone=form.cleaned_data['phone'].strip()
            )
            try:
                send_otp(user.email)
            except Exception:
                logger.exception('Failed to send registration OTP email.')
                user.delete()
                form.add_error(None, 'Unable to send OTP. Please try again.')
                return render(request, 'auth/register.html', {'form': form})

            request.session['pending_user_id'] = user.id
            return redirect('verify_otp')

    else:
        form = RegisterForm()

    return render(request, 'auth/register.html', {'form': form})


# Verify OTP View
def verify_otp_view(request):
    user_id = request.session.get('pending_user_id')

    if not user_id:
        return redirect('register')

    try:
        user = User.objects.get(id=user_id, is_active=False)
    except User.DoesNotExist:
        return redirect('register')

    if request.method == 'POST':
        otp = request.POST.get('otp', '').strip()

        otp_record, otp_error = _verify_user_otp(user.email, otp)
        if otp_error:
            return render(request, 'auth/verify_otp.html', {'error': otp_error})

        user.is_active = True
        user.save()

        otp_record.is_verified = True
        otp_record.save()

        otp_record.delete()
        request.session.pop('pending_user_id', None)

        login(request, user)
        return redirect('dashboard')

    return render(request, 'auth/verify_otp.html')


# Resend OTP View
def resend_otp_view(request):
    user_id = request.session.get('pending_user_id')

    if not user_id:
        return redirect('register')

    try:
        user = User.objects.get(id=user_id, is_active=False)
        send_otp(user.email)
    except User.DoesNotExist:
        return redirect('register')
    except Exception:
        logger.exception('Failed to resend OTP email.')
        return render(request, 'auth/verify_otp.html',
                      {'error': 'Unable to resend OTP. Try again.'})

    return render(request, 'auth/verify_otp.html',
                  {'message': 'New OTP sent to your email.'})


# Login View
def login_view(request):
    next_url = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if request.method == 'POST':
        email = request.POST.get('email', '').strip().lower()
        password = request.POST.get('password', '')

        user = authenticate(request, username=email, password=password)
        if user is None:
            user_obj = User.objects.filter(email__iexact=email).first()
            if user_obj:
                user = authenticate(request, username=user_obj.username, password=password)
                if user is None and not user_obj.is_active and user_obj.check_password(password):
                    return render(request, 'auth/login.html', {
                        'email': email,
                        'next': next_url,
                        'error': 'Please verify your email OTP first.'
                    })

        if user is not None:
            login(request, user)
            from django.utils.http import url_has_allowed_host_and_scheme
            if next_url and url_has_allowed_host_and_scheme(
                next_url,
                allowed_hosts={request.get_host()},
                require_https=request.is_secure(),
            ):
                return redirect(next_url)
            return redirect('dashboard')

        return render(request, 'auth/login.html', {
            'email': email,
            'next': next_url,
            'error': 'Invalid email or password.'
        })

    return render(request, 'auth/login.html', {'next': next_url})


# Dashboard View
# @login_required(login_url='login')
def dashboard_view(request):
    return home_dashboard_view(request, template_name='auth/dashboard.html')


# Logout View
def logout_view(request):
    logout(request)
    return redirect('login')


@login_required(login_url='login')
def delete_account_view(request):
   
    if request.method == 'POST':
        user = request.user
        logout(request)
        user.delete()

        return redirect('register')

    return redirect('dashboard')


def forgot_password_view(request):
    """Send a password reset OTP to an active user's registered email."""
    if request.method == 'POST':
        email = request.POST.get('email', '').strip()
        if not email:
            return render(
                request,
                'auth/forgot_password.html',
                {'error': 'Please enter your registered email.'},
            )

        user = User.objects.filter(
            email__iexact=email,
            is_active=True,
        ).order_by('id').first()
        if not user:
            return render(
                request,
                'auth/forgot_password.html',
                {
                    'error': 'No active account found with this email.',
                    'email': email,
                },
            )

        try:
            send_otp(
                user.email,
                subject='Password Reset OTP',
                purpose='password reset',
            )
        except Exception:
            logger.exception('Failed to send password reset OTP email.')
            return render(
                request,
                'auth/forgot_password.html',
                {
                    'error': 'Unable to send OTP right now. Please try again.',
                    'email': email,
                },
            )

        request.session['reset_user_id'] = user.id
        messages.success(
            request,
            f'A 6-digit password reset OTP has been sent to {user.email}.',
        )
        return redirect('reset_password')

    return render(
        request,
        'auth/forgot_password.html',
        {'email': request.GET.get('email', '').strip()},
    )


def reset_password_view(request):
    """Verify password reset OTP and update the user's password."""
    user = _get_reset_user(request)
    if not user:
        return redirect('forgot_password')

    if request.method == 'POST':
        otp = request.POST.get('otp', '').strip()
        new_password = request.POST.get('new_password', '')
        confirm_password = request.POST.get('confirm_password', '')

        otp_record, otp_error = _verify_user_otp(user.email, otp)
        if otp_error:
            return render(
                request,
                'auth/reset_password.html',
                {'error': otp_error, 'email': user.email},
            )

        if not new_password or not confirm_password:
            return render(
                request,
                'auth/reset_password.html',
                {
                    'error': 'Please enter and confirm your new password.',
                    'email': user.email,
                },
            )

        if new_password != confirm_password:
            return render(
                request,
                'auth/reset_password.html',
                {'error': 'Passwords do not match.', 'email': user.email},
            )

        try:
            validate_password(new_password, user=user)
        except ValidationError as exc:
            return render(
                request,
                'auth/reset_password.html',
                {'error': ' '.join(exc.messages), 'email': user.email},
            )

        user.set_password(new_password)
        user.save(update_fields=['password'])

        otp_record.delete()
        request.session.pop('reset_user_id', None)

        messages.success(
            request,
            'Password reset successful. Please login with your new password.',
        )
        return redirect('login')

    return render(request, 'auth/reset_password.html', {'email': user.email})


def resend_reset_otp_view(request):
    """Resend the password reset OTP for the user in the current session."""
    user = _get_reset_user(request)
    if not user:
        return redirect('forgot_password')

    if request.method != 'POST':
        return redirect('reset_password')

    try:
        send_otp(
            user.email,
            subject='Password Reset OTP',
            purpose='password reset',
        )
    except Exception:
        logger.exception('Failed to resend password reset OTP email.')
        messages.error(request, 'Unable to resend OTP right now. Please try again.')
        return redirect('reset_password')

    messages.success(request, f'A new OTP has been sent to {user.email}.')
    return redirect('reset_password')