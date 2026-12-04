import logging
import random
from datetime import timedelta

from django.shortcuts import redirect, render
from django.contrib.auth import authenticate, login, logout
from django.contrib.auth.decorators import login_required
from .models import *
from django.contrib.auth.hashers import make_password, check_password
from django.core.mail import send_mail
from django.utils import timezone

from .forms import RegisterForm
from .models import EmailOTP, UserProfile
from products_app.views import home_dashboard_view

logger = logging.getLogger(__name__)


def send_otp(email):
    otp = str(random.randint(100000, 999999))

    EmailOTP.objects.filter(email=email).delete()

    EmailOTP.objects.create(
        email=email,
        otp_hash=make_password(otp),
        expire_at=timezone.now() + timedelta(minutes=5)
    )

    send_mail(
        subject='Email Verification OTP',
        message=f'Your OTP is {otp}. It expires in 5 minutes.',
        from_email=None,
        recipient_list=[email],
        fail_silently=False,
    )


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

        otp_record = EmailOTP.objects.filter(
            email=user.email
        ).order_by('-created_at').first()

        if not otp_record:
            return render(request, 'auth/verify_otp.html',
                          {'error': 'OTP not found. Please resend OTP.'})

        if otp_record.is_expired():
            return render(request, 'auth/verify_otp.html',
                          {'error': 'OTP expired. Please resend OTP.'})

        if not check_password(otp, otp_record.otp_hash):
            return render(request, 'auth/verify_otp.html',
                          {'error': 'Invalid OTP.'})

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
                        'error': 'Please verify your email OTP first.'
                    })

        if user is not None:
            login(request, user)
            return redirect('dashboard')

        return render(request, 'auth/login.html', {
            'email': email,
            'error': 'Invalid email or password.'
        })

    return render(request, 'auth/login.html')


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

