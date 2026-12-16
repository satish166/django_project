from decimal import Decimal
import re
import uuid

from django.db import transaction
from django.utils import timezone

from auth_app.models import Address
from products_app.models import CartItem, Order, OrderItem, Product

from products_app.constants import (
    COD_MAX_ORDER_AMOUNT,
    ONLINE_MAX_ORDER_AMOUNT,
    PAYMENT_METHOD_MAX_LIMITS,
)


PHONE_RE = re.compile(r'^[0-9+\-\s()]{7,20}$')


class OrderValidationError(Exception):
    """Raised when checkout or order mutation violates business or stock rules."""


def _generate_order_number():
    """Return a unique human-readable Verve Store order number."""
    prefix = timezone.now().strftime('%Y%m%d')
    for _ in range(10):
        candidate = f'VS-{prefix}-{uuid.uuid4().hex[:6].upper()}'
        if not Order.objects.filter(order_number=candidate).exists():
            return candidate
    return f'VS-{prefix}-{uuid.uuid4().hex[:10].upper()}'


def validate_shipping_payload(data):
    """Validate and normalize delivery contact and address fields."""
    full_name = ' '.join((data.get('shipping_name') or '').split())
    phone = ' '.join((data.get('shipping_phone') or '').split())
    address_line1 = ' '.join((data.get('shipping_address_line1') or '').split())
    address_line2 = ' '.join((data.get('shipping_address_line2') or '').split())
    city = ' '.join((data.get('shipping_city') or '').split())
    state = ' '.join((data.get('shipping_state') or '').split())
    pincode = (data.get('shipping_pincode') or '').strip()

    if not full_name:
        raise OrderValidationError('Please enter recipient full name.')
    digits_only = re.sub(r'\D', '', phone)
    if not phone or not PHONE_RE.match(phone) or not (7 <= len(digits_only) <= 15):
        raise OrderValidationError('Please enter a valid delivery phone number (7 to 15 digits).')
    if not address_line1:
        raise OrderValidationError('Please enter the street / house delivery address.')
    if not city:
        raise OrderValidationError('Please enter the delivery city.')
    if not state:
        raise OrderValidationError('Please enter the delivery state.')
    if len(pincode) < 4:
        raise OrderValidationError('Please enter a valid PIN / postal code.')

    return {
        'shipping_name': full_name,
        'shipping_phone': phone,
        'shipping_address_line1': address_line1,
        'shipping_address_line2': address_line2,
        'shipping_city': city,
        'shipping_state': state,
        'shipping_pincode': pincode,
    }

def validate_payment_method_limit(payment_method, total_amount):
    """Validate backend-calculated order total against the selected payment method limit."""
    method = (payment_method or '').strip().lower()
    if method not in PAYMENT_METHOD_MAX_LIMITS:
        raise OrderValidationError('Please select a valid payment method.')

    amount = Decimal(total_amount)
    max_limit = PAYMENT_METHOD_MAX_LIMITS[method]
    if max_limit is None:
        return

    if method == Order.PAYMENT_COD and amount > max_limit:
        raise OrderValidationError(
            f'COD is available only for orders up to ₹{max_limit:,.0f}. '
            'Please choose online payment for higher order amounts.'
        )

    if method == Order.PAYMENT_ONLINE and amount > max_limit:
        raise OrderValidationError(
            f'Online payment is available only for orders up to ₹{max_limit:,.0f}. '
            'Please reduce your cart amount to continue.'
        )


def _detect_card_brand(digits):
    if digits.startswith('4'):
        return 'Visa'
    if len(digits) >= 2 and digits[:2] in {'34', '37'}:
        return 'Amex'
    if len(digits) >= 2 and 51 <= int(digits[:2]) <= 55:
        return 'Mastercard'
    if len(digits) >= 4 and 2221 <= int(digits[:4]) <= 2720:
        return 'Mastercard'
    if digits.startswith(('60', '6521', '6522', '508', '81', '82')):
        return 'RuPay'
    return 'Card'


def _passes_luhn_check(digits):
    total = 0
    reverse_digits = digits[::-1]
    for idx, ch in enumerate(reverse_digits):
        num = int(ch)
        if idx % 2 == 1:
            num *= 2
            if num > 9:
                num -= 9
        total += num
    return total % 10 == 0


def validate_card_payment_payload(data):
    """Validate demo Credit/Debit card fields and return only non-sensitive masked metadata."""
    card_type = (data.get('card_type') or 'credit').strip().lower()
    if card_type not in {'credit', 'debit'}:
        raise OrderValidationError('Please choose Credit Card or Debit Card.')

    cardholder_name = ' '.join((data.get('cardholder_name') or '').split())
    if len(cardholder_name) < 2:
        raise OrderValidationError('Please enter the cardholder name.')

    raw_number = data.get('card_number') or ''
    digits = re.sub(r'[\s\-]+', '', raw_number)
    if not digits.isdigit() or not (13 <= len(digits) <= 19) or not _passes_luhn_check(digits):
        raise OrderValidationError('Please enter a valid Credit or Debit card number.')

    raw_expiry = (data.get('card_expiry') or '').strip()
    expiry_match = re.match(r'^(0[1-9]|1[0-2])\s*/\s*(\d{2}|\d{4})$', raw_expiry)
    if not expiry_match:
        raise OrderValidationError('Enter card expiry date in MM/YY format.')

    exp_month = int(expiry_match.group(1))
    raw_year = expiry_match.group(2)
    exp_year = int(raw_year) if len(raw_year) == 4 else 2000 + int(raw_year)
    now = timezone.now()
    if (exp_year, exp_month) < (now.year, now.month):
        raise OrderValidationError('This card has expired. Please use a valid expiry date.')

    brand = _detect_card_brand(digits)
    cvv = (data.get('card_cvv') or '').strip()
    expected_cvv_len = (4,) if brand == 'Amex' else (3, 4)
    if not cvv.isdigit() or len(cvv) not in expected_cvv_len:
        raise OrderValidationError('Please enter a valid CVV security code.')

    card_label = 'Credit Card' if card_type == 'credit' else 'Debit Card'
    last4 = digits[-4:]
    return {
        'card_type': card_type,
        'card_label': card_label,
        'brand': brand,
        'last4': last4,
        'summary_note': f'Payment (Demo): {card_label} ({brand} •••• {last4})',
    }

def shipping_payload_from_address(address):
    """Build order shipping snapshot dict from a saved Address instance."""
    return {
        'shipping_name': address.full_name,
        'shipping_phone': address.phone,
        'shipping_address_line1': address.address_line1,
        'shipping_address_line2': address.address_line2 or '',
        'shipping_city': address.city,
        'shipping_state': address.state,
        'shipping_pincode': address.pincode,
    }


@transaction.atomic
def create_cod_order_from_cart(
    user,
    shipping_data,
    order_notes='',
    save_address=False,
    address_label=Address.LABEL_HOME,
    payment_method=Order.PAYMENT_COD,
):
    """Create a pending order from user's CartItem rows atomically after limit checks."""
    normalized_method = (payment_method or Order.PAYMENT_COD).strip().lower()
    if normalized_method not in PAYMENT_METHOD_MAX_LIMITS:
        raise OrderValidationError('Please select a valid payment method.')

    cart_items = list(
        CartItem.objects.select_related('product')
        .filter(user=user)
        .order_by('id')
    )
    if not cart_items:
        raise OrderValidationError('Your shopping cart is empty. Add products before checking out.')

    product_ids = [item.product_id for item in cart_items]
    locked_products = {
        product.pk: product
        for product in Product.objects.select_for_update().filter(pk__in=product_ids)
    }

    total_amount = Decimal('0.00')
    validated_lines = []
    for cart_item in cart_items:
        product = locked_products.get(cart_item.product_id)
        if product is None or not product.available:
            raise OrderValidationError(
                f'{cart_item.product.name} is currently unavailable and cannot be ordered.'
            )
        if product.stock <= 0:
            raise OrderValidationError(f'{product.name} is currently out of stock.')
        if cart_item.quantity > product.stock:
            raise OrderValidationError(
                f'Only {product.stock} unit(s) available for {product.name}. Please update your cart.'
            )
        total_amount += product.price * cart_item.quantity
        validated_lines.append((product, cart_item.quantity))

    validate_payment_method_limit(normalized_method, total_amount)

    if save_address:
        valid_labels = {choice[0] for choice in Address.LABEL_CHOICES}
        Address.objects.create(
            user=user,
            label=address_label if address_label in valid_labels else Address.LABEL_HOME,
            full_name=shipping_data['shipping_name'],
            phone=shipping_data['shipping_phone'],
            address_line1=shipping_data['shipping_address_line1'],
            address_line2=shipping_data['shipping_address_line2'],
            city=shipping_data['shipping_city'],
            state=shipping_data['shipping_state'],
            pincode=shipping_data['shipping_pincode'],
        )

    total_items = sum(quantity for _, quantity in validated_lines)

    fraud_score = None
    if normalized_method == Order.PAYMENT_COD:
        from products_app.services.fraud_service import (
            build_cod_order_features,
            score_cod_order,
        )

        features = build_cod_order_features(
            user=user,
            total_amount=total_amount,
            total_items=total_items,
            pincode=shipping_data['shipping_pincode'],
        )
        fraud_score = score_cod_order(features)

    from products_app.services.delivery_service import estimate_delivery_eta

    eta = estimate_delivery_eta(
        pincode=shipping_data['shipping_pincode'],
        state=shipping_data['shipping_state'],
        total_items=total_items,
        payment_method=normalized_method,
    )

    order = Order.objects.create(
        user=user,
        order_number=_generate_order_number(),
        status=Order.STATUS_PENDING,
        payment_method=normalized_method,
        shipping_name=shipping_data['shipping_name'],
        shipping_phone=shipping_data['shipping_phone'],
        shipping_address_line1=shipping_data['shipping_address_line1'],
        shipping_address_line2=shipping_data['shipping_address_line2'],
        shipping_city=shipping_data['shipping_city'],
        shipping_state=shipping_data['shipping_state'],
        shipping_pincode=shipping_data['shipping_pincode'],
        order_notes=(order_notes or '').strip(),
        estimated_delivery_date=eta['date_to'],
        cod_failure_probability=fraud_score['failure_probability'] if fraud_score else None,
        cod_risk_label=fraud_score['risk_label'] if fraud_score else '',
        is_flagged_high_risk=fraud_score['is_flagged_high_risk'] if fraud_score else False,
        total_amount=total_amount,
    )

    for product, quantity in validated_lines:
        OrderItem.objects.create(
            order=order,
            product=product,
            quantity=quantity,
            unit_price=product.price,
            unit_cost=product.cost_price,
        )
        product.stock -= quantity
        product.save(update_fields=['stock'])

    CartItem.objects.filter(user=user).delete()
    return order


@transaction.atomic
def update_pending_order(order, shipping_data=None, order_notes=None, item_quantities=None):
    """Update delivery details and/or item quantities on a pending order safely."""
    locked_order = Order.objects.select_for_update().get(pk=order.pk)
    if not locked_order.can_edit:
        raise OrderValidationError(
            'This order can no longer be edited because it is already confirmed, shipped, completed, or cancelled.'
        )

    if shipping_data:
        for field, value in shipping_data.items():
            setattr(locked_order, field, value)

    if order_notes is not None:
        locked_order.order_notes = order_notes.strip()

    if item_quantities is not None:
        order_items = list(locked_order.items.select_related('product'))
        if not order_items:
            raise OrderValidationError('This order has no items to update.')

        product_ids = [item.product_id for item in order_items]
        locked_products = {
            product.pk: product
            for product in Product.objects.select_for_update().filter(pk__in=product_ids)
        }

        resulting_non_zero = 0
        for item in order_items:
            new_qty = item_quantities.get(item.pk, item.quantity)
            if new_qty < 0:
                raise OrderValidationError('Item quantity cannot be negative.')
            if new_qty > 0:
                resulting_non_zero += 1

        if resulting_non_zero == 0:
            raise OrderValidationError(
                'At least one item must remain in your order. Use Cancel Order to cancel the entire order.'
            )

        for item in order_items:
            new_qty = item_quantities.get(item.pk, item.quantity)
            delta = new_qty - item.quantity
            if delta == 0:
                continue

            product = locked_products[item.product_id]
            if delta > 0:
                if delta > product.stock:
                    raise OrderValidationError(
                        f'Only {product.stock} extra unit(s) available for {product.name}.'
                    )
                product.stock -= delta
            else:
                product.stock += abs(delta)
            product.save(update_fields=['stock'])

            if new_qty == 0:
                item.delete()
            else:
                item.quantity = new_qty
                item.save(update_fields=['quantity'])

    new_total = locked_order.recalculate_total(save=False)
    validate_payment_method_limit(locked_order.payment_method, new_total)

    if shipping_data or item_quantities is not None or not locked_order.estimated_delivery_date:
        from products_app.services.delivery_service import estimate_delivery_eta

        updated_items_count = sum(item.quantity for item in locked_order.items.all())
        eta = estimate_delivery_eta(
            pincode=locked_order.shipping_pincode,
            state=locked_order.shipping_state,
            total_items=max(1, updated_items_count),
            payment_method=locked_order.payment_method,
            when=locked_order.created_at,
        )
        locked_order.estimated_delivery_date = eta['date_to']

    locked_order.save()
    return locked_order


@transaction.atomic
def cancel_customer_order(order):
    """Cancel an eligible order and restore inventory stock back to each product."""
    locked_order = Order.objects.select_for_update().get(pk=order.pk)
    if not locked_order.can_cancel:
        raise OrderValidationError(
            'This order cannot be cancelled because it has already been shipped, delivered, or cancelled.'
        )

    order_items = list(locked_order.items.all())
    product_ids = [item.product_id for item in order_items]
    locked_products = {
        product.pk: product
        for product in Product.objects.select_for_update().filter(pk__in=product_ids)
    }

    for item in order_items:
        product = locked_products.get(item.product_id)
        if product is not None:
            product.stock += item.quantity
            product.save(update_fields=['stock'])

    locked_order.status = Order.STATUS_CANCELLED
    locked_order.save(update_fields=['status', 'updated_at'])
    return locked_order
