from django.contrib import messages
from django.contrib.auth import update_session_auth_hash
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from products_app.models import Order
from products_app.services.store_services import get_store_header_context

from .models import Address
from .pincode_service import PincodeLookupError, fetch_city_state_by_pincode
from .profile_forms import AddressForm, UserDetailsForm, UserPasswordUpdateForm


def _safe_next_redirect(request, fallback='profile'):
    candidate = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


def _build_profile_context(
    request,
    details_form=None,
    address_form=None,
    password_form=None,
    editing_address=None,
):
    context = get_store_header_context(request)
    addresses = list(Address.objects.filter(user=request.user))
    if details_form is None:
        details_form = UserDetailsForm(user=request.user)
    if password_form is None:
        password_form = UserPasswordUpdateForm(user=request.user)
    if address_form is None:
        initial = {}
        if not addresses:
            initial = {
                'full_name': request.user.display_name,
                'phone': '' if request.user.display_phone == '—' else request.user.display_phone,
                'is_default': True,
            }
        address_form = AddressForm(instance=editing_address, initial=initial if editing_address is None else None)

    context.update({
        'details_form': details_form,
        'password_form': password_form,
        'address_form': address_form,
        'editing_address': editing_address,
        'addresses': addresses,
        'orders_count': Order.objects.filter(user=request.user).count(),
        'next_url': _safe_next_redirect(request, fallback=''),
    })
    return context


@login_required
def profile_view(request):
    """Display and process user details updates, password updates, and saved addresses."""
    edit_id = request.GET.get('edit_address')
    editing_address = None
    if edit_id:
        editing_address = get_object_or_404(Address, pk=edit_id, user=request.user)

    if request.method == 'POST':
        action = (request.POST.get('action') or 'update_details').strip()
        next_target = _safe_next_redirect(request, fallback='')

        if action == 'update_details':
            details_form = UserDetailsForm(request.POST, user=request.user)
            if details_form.is_valid():
                details_form.save()
                messages.success(request, 'Your account details have been updated.')
                return redirect(next_target or 'profile')
            return render(
                request,
                'auth/profile.html',
                _build_profile_context(request, details_form=details_form),
            )

        if action == 'update_password':
            password_form = UserPasswordUpdateForm(request.POST, user=request.user)
            if password_form.is_valid():
                user = password_form.save()
                update_session_auth_hash(request, user)
                messages.success(request, 'Your password has been changed successfully.')
                return redirect('profile')
            return render(
                request,
                'auth/profile.html',
                _build_profile_context(request, password_form=password_form),
            )

        if action == 'save_address':
            address_id = request.POST.get('address_id')
            instance = None
            if address_id:
                instance = get_object_or_404(Address, pk=address_id, user=request.user)
            address_form = AddressForm(request.POST, instance=instance)
            if address_form.is_valid():
                saved = address_form.save(commit=False)
                saved.user = request.user
                saved.save()
                messages.success(
                    request,
                    'Delivery address updated.' if instance else 'New delivery address saved.',
                )
                return redirect(next_target or 'profile')
            return render(
                request,
                'auth/profile.html',
                _build_profile_context(
                    request,
                    address_form=address_form,
                    editing_address=instance,
                ),
            )

    return render(
        request,
        'auth/profile.html',
        _build_profile_context(request, editing_address=editing_address),
    )


@login_required
def edit_address_view(request, pk):
    """Edit an existing saved delivery address."""
    address = get_object_or_404(Address, pk=pk, user=request.user)
    if request.method == 'POST':
        form = AddressForm(request.POST, instance=address)
        if form.is_valid():
            saved = form.save(commit=False)
            saved.user = request.user
            saved.save()
            messages.success(request, 'Delivery address updated.')
            return redirect(_safe_next_redirect(request, fallback='profile'))
    else:
        form = AddressForm(instance=address)

    return render(
        request,
        'auth/profile.html',
        _build_profile_context(request, address_form=form, editing_address=address),
    )


@login_required
@require_POST
def delete_address_view(request, pk):
    """Delete a saved delivery address owned by the current user."""
    address = get_object_or_404(Address, pk=pk, user=request.user)
    was_default = address.is_default
    address.delete()
    if was_default:
        replacement = Address.objects.filter(user=request.user).first()
        if replacement:
            replacement.is_default = True
            replacement.save()
    messages.success(request, 'Delivery address removed.')
    return redirect(_safe_next_redirect(request, fallback='profile'))


@login_required
@require_POST
def set_default_address_view(request, pk):
    """Promote one of the user's saved addresses as the default address."""
    address = get_object_or_404(Address, pk=pk, user=request.user)
    address.is_default = True
    address.save()
    messages.success(request, f'"{address.get_label_display()}" address set as default.')
    return redirect(_safe_next_redirect(request, fallback='profile'))


@require_GET
def pincode_lookup_view(request):
    """Look up Indian city and state from a 6-digit PIN code via api.postalpincode.in."""
    pincode = request.GET.get('pincode', '')
    try:
        result = fetch_city_state_by_pincode(pincode)
        return JsonResponse(result)
    except PincodeLookupError as exc:
        return JsonResponse({'error': exc.message}, status=exc.status_code)
