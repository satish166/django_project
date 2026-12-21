from django.contrib import messages
from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_GET, require_POST

from auth_app.models import Address
from products_app.constants import COD_MAX_ORDER_AMOUNT, ONLINE_MAX_ORDER_AMOUNT
from products_app.models import Order
from products_app.services.delivery_service import estimate_delivery_eta
from products_app.services.order_services import (
    OrderValidationError,
    cancel_customer_order,
    create_cod_order_from_cart,
    shipping_payload_from_address,
    update_pending_order,
    validate_card_payment_payload,
    validate_payment_method_limit,
    validate_shipping_payload,
)
from products_app.services.store_services import get_cart_summary, get_store_header_context


def _safe_redirect(request, fallback='orders'):
    target = (request.POST.get('next') or request.GET.get('next') or '').strip()
    if target and url_has_allowed_host_and_scheme(
        target,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return target
    return fallback


def _default_form_values_for_user(user):
    return {
        'shipping_name': user.display_name,
        'shipping_phone': '' if user.display_phone == '—' else user.display_phone,
        'shipping_address_line1': '',
        'shipping_address_line2': '',
        'shipping_city': '',
        'shipping_state': '',
        'shipping_pincode': '',
        'address_label': Address.LABEL_HOME,
        'save_address': 'on',
        'order_notes': '',
    }


@require_GET
def delivery_eta_view(request):
    """Return predicted delivery date window JSON for a 6-digit Indian PIN code."""
    pincode = (request.GET.get('pincode') or '').strip()
    if len(pincode) != 6 or not pincode.isdigit():
        return JsonResponse({'error': 'Enter a valid 6-digit PIN code.'}, status=400)

    state = (request.GET.get('state') or '').strip()
    payment_method = (request.GET.get('payment_method') or Order.PAYMENT_COD).strip().lower()
    raw_items = (request.GET.get('total_items') or '1').strip()
    try:
        total_items = max(1, int(raw_items))
    except ValueError:
        total_items = 1

    eta = estimate_delivery_eta(
        pincode=pincode,
        state=state,
        total_items=total_items,
        payment_method=payment_method,
    )
    payload = {key: value for key, value in eta.items() if key != 'date_to'}
    return JsonResponse(payload)


@login_required
def checkout_view(request):
    """Display Cash-on-Delivery checkout and persist Order rows in DB on POST."""
    context = get_store_header_context(request)
    cart_summary = get_cart_summary(request)
    addresses = list(Address.objects.filter(user=request.user))
    default_address = next((addr for addr in addresses if addr.is_default), None)
    selected_address_id = (
        str(default_address.pk)
        if default_address is not None
        else (str(addresses[0].pk) if addresses else 'new')
    )
    form_values = _default_form_values_for_user(request.user)
    selected_payment_method = Order.PAYMENT_COD
    card_values = {
        'card_type': 'credit',
        'cardholder_name': request.user.display_name,
    }
    checkout_error = None

    if request.method == 'POST':
        selected_address_id = (request.POST.get('selected_address') or selected_address_id or 'new').strip()
        selected_payment_method = (request.POST.get('payment_method') or Order.PAYMENT_COD).strip().lower()
        order_notes = (request.POST.get('order_notes') or '').strip()
        card_values = {
            'card_type': (request.POST.get('card_type') or 'credit').strip().lower(),
            'cardholder_name': request.POST.get('cardholder_name', '').strip(),
        }
        form_values = {
            'shipping_name': request.POST.get('shipping_name', ''),
            'shipping_phone': request.POST.get('shipping_phone', ''),
            'shipping_address_line1': request.POST.get('shipping_address_line1', ''),
            'shipping_address_line2': request.POST.get('shipping_address_line2', ''),
            'shipping_city': request.POST.get('shipping_city', ''),
            'shipping_state': request.POST.get('shipping_state', ''),
            'shipping_pincode': request.POST.get('shipping_pincode', ''),
            'address_label': request.POST.get('address_label', Address.LABEL_HOME),
            'save_address': request.POST.get('save_address', ''),
            'order_notes': order_notes,
        }

        try:
            if selected_payment_method not in {Order.PAYMENT_COD, Order.PAYMENT_ONLINE}:
                raise OrderValidationError('Please select a valid payment method.')

            # Check cart limit first before card details so over-limit requests fail immediately
            validate_payment_method_limit(selected_payment_method, cart_summary['cart_subtotal'])

            card_info = None
            effective_notes = order_notes
            if selected_payment_method == Order.PAYMENT_ONLINE:
                card_info = validate_card_payment_payload(request.POST)
                effective_notes = (
                    f"{order_notes}\n{card_info['summary_note']}"
                    if order_notes
                    else card_info['summary_note']
                )

            if selected_address_id != 'new':
                chosen = Address.objects.filter(pk=selected_address_id, user=request.user).first()
                if chosen is None:
                    raise OrderValidationError('Selected delivery address could not be found.')
                shipping_data = shipping_payload_from_address(chosen)
                save_address = False
                address_label = chosen.label
            else:
                shipping_data = validate_shipping_payload(form_values)
                save_address = bool(form_values.get('save_address'))
                address_label = form_values.get('address_label') or Address.LABEL_HOME

            order = create_cod_order_from_cart(
                user=request.user,
                shipping_data=shipping_data,
                order_notes=effective_notes,
                save_address=save_address,
                address_label=address_label,
                payment_method=selected_payment_method,
            )
            if card_info is not None:
                messages.success(
                    request,
                    f"Order {order.order_number} placed successfully via {card_info['card_label']} ({card_info['brand']} •••• {card_info['last4']})!",
                )
            elif order.is_flagged_high_risk:
                messages.success(
                    request,
                    f'Order {order.order_number} placed with Cash on Delivery! Note: This order is marked for quick verification before dispatch.',
                )
            else:
                messages.success(
                    request,
                    f'Order {order.order_number} placed successfully with {order.get_payment_method_display()}!',
                )
            return redirect('order-detail', order_id=order.pk)
        except OrderValidationError as exc:
            checkout_error = str(exc)
            is_json_request = (
                request.headers.get('X-Requested-With') == 'XMLHttpRequest'
                or 'application/json' in request.headers.get('Accept', '')
            )
            if is_json_request:
                return JsonResponse({'error': checkout_error}, status=400)

    context.update({
        'cart_items': cart_summary['cart_items'],
        'cart_subtotal': cart_summary['cart_subtotal'],
        'cart_count': cart_summary['cart_count'],
        'addresses': addresses,
        'selected_address_id': selected_address_id,
        'selected_payment_method': selected_payment_method,
        'card_values': card_values,
        'cod_max_amount': COD_MAX_ORDER_AMOUNT,
        'online_max_amount': ONLINE_MAX_ORDER_AMOUNT,
        'form_values': form_values,
        'address_label_choices': Address.LABEL_CHOICES,
        'checkout_error': checkout_error,
    })
    return render(request, 'products/checkout.html', context)


@login_required
def orders_list_view(request):
    """Display the user's orders tab with filtering, tracking previews, and quick actions."""
    context = get_store_header_context(request)
    status_filter = (request.GET.get('status') or 'all').strip().lower()
    all_orders = list(
        Order.objects.filter(user=request.user).prefetch_related('items__product')
    )

    counts = {
        'all': len(all_orders),
        'active': sum(
            1
            for order in all_orders
            if order.status in {Order.STATUS_PENDING, Order.STATUS_CONFIRMED, Order.STATUS_SHIPPED}
        ),
        'delivered': sum(
            1
            for order in all_orders
            if order.status in {Order.STATUS_DELIVERED, Order.STATUS_COMPLETED}
        ),
        'cancelled': sum(1 for order in all_orders if order.status == Order.STATUS_CANCELLED),
    }

    if status_filter == 'active':
        filtered_orders = [
            order
            for order in all_orders
            if order.status in {Order.STATUS_PENDING, Order.STATUS_CONFIRMED, Order.STATUS_SHIPPED}
        ]
    elif status_filter == 'delivered':
        filtered_orders = [
            order
            for order in all_orders
            if order.status in {Order.STATUS_DELIVERED, Order.STATUS_COMPLETED}
        ]
    elif status_filter == 'cancelled':
        filtered_orders = [order for order in all_orders if order.status == Order.STATUS_CANCELLED]
    else:
        status_filter = 'all'
        filtered_orders = all_orders

    context.update({
        'orders': filtered_orders,
        'order_counts': counts,
        'status_filter': status_filter,
    })
    return render(request, 'products/orders.html', context)


@login_required
def order_detail_view(request, order_id):
    """Show full order tracking timeline, items, delivery address, and edit/cancel controls."""
    context = get_store_header_context(request)
    order = get_object_or_404(
        Order.objects.prefetch_related('items__product'),
        pk=order_id,
        user=request.user,
    )
    addresses = list(Address.objects.filter(user=request.user))
    delivery_code = ''
    out_for_delivery_message = ''
    if order.status == Order.STATUS_SHIPPED:
        from products_app.services.order_lifecycle import (
            format_out_for_delivery_message,
            generate_delivery_code,
        )
        delivery_code = generate_delivery_code(order)
        out_for_delivery_message = format_out_for_delivery_message(order)
    context.update({
        'order': order,
        'order_items': list(order.items.select_related('product')),
        'addresses': addresses,
        'delivery_code': delivery_code,
        'out_for_delivery_message': out_for_delivery_message,
    })
    return render(request, 'products/order_detail.html', context)


@login_required
@require_POST
def edit_order_view(request, order_id):
    """Update delivery details or item quantities of a pending order."""
    order = get_object_or_404(Order, pk=order_id, user=request.user)

    try:
        saved_address_id = (request.POST.get('apply_saved_address') or '').strip()
        if saved_address_id:
            saved_address = Address.objects.filter(pk=saved_address_id, user=request.user).first()
            if saved_address is None:
                raise OrderValidationError('Selected saved address was not found.')
            shipping_data = shipping_payload_from_address(saved_address)
        else:
            shipping_data = validate_shipping_payload(request.POST)

        item_quantities = {}
        for item in order.items.all():
            field_name = f'qty_{item.pk}'
            if field_name in request.POST:
                raw_qty = (request.POST.get(field_name) or '').strip()
                try:
                    item_quantities[item.pk] = int(raw_qty)
                except ValueError as exc:
                    raise OrderValidationError(f'Invalid quantity for {item.product.name}.') from exc

        order_notes = request.POST.get('order_notes', '')
        update_pending_order(
            order,
            shipping_data=shipping_data,
            order_notes=order_notes,
            item_quantities=item_quantities if item_quantities else None,
        )
        messages.success(request, f'Order {order.order_number} details updated.')
    except OrderValidationError as exc:
        messages.error(request, str(exc))

    return redirect('order-detail', order_id=order.pk)


@login_required
@require_POST
def cancel_order_view(request, order_id):
    """Cancel a pending/confirmed order and restore product stock."""
    order = get_object_or_404(Order, pk=order_id, user=request.user)
    try:
        cancel_customer_order(order)
        messages.success(request, f'Order {order.order_number} has been cancelled and stock restored.')
    except OrderValidationError as exc:
        messages.error(request, str(exc))

    next_target = _safe_redirect(request, fallback='')
    if next_target:
        return redirect(next_target)
    return redirect('order-detail', order_id=order.pk)
