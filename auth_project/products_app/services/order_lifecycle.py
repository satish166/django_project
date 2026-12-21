from __future__ import annotations

import base64
import hashlib
import hmac
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from datetime import timedelta

from django.conf import settings
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone

from products_app.models import Order


DELIVERY_VERIFIED_MARKER = '[Delivery Verified]'
OUT_FOR_DELIVERY_MSG_MARKER = '[Out-for-Delivery Msg]'


def generate_delivery_code(order: Order) -> str:
    """Return a deterministic 4-digit delivery verification code for an order."""
    if not order.pk:
        raise ValueError('Order must be saved before generating a delivery code.')
    secret = (settings.SECRET_KEY or 'verve-delivery-fallback').encode('utf-8')
    payload = f'verve-delivery-code:{order.pk}:{order.order_number}'.encode('utf-8')
    digest = hmac.new(secret, payload, hashlib.sha256).hexdigest()
    code_num = int(digest[:8], 16) % 10000
    return f'{code_num:04d}'


def verify_delivery_code(order: Order, raw_code: str | int | None) -> bool:
    """Verify a customer-provided 4-digit delivery code in constant time."""
    code = str(raw_code if raw_code is not None else '').strip()
    if len(code) != 4 or not code.isdigit():
        return False
    expected = generate_delivery_code(order)
    return hmac.compare_digest(code, expected)


def _append_note(existing_notes: str | None, line: str) -> str:
    existing = (existing_notes or '').strip()
    if not existing:
        return line
    if line in existing:
        return existing
    return f'{existing}\n{line}'


class DeliveryVerificationError(Exception):
    def __init__(self, code: str, message: str, status_code: int = 400):
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code


def normalize_phone_e164(raw_phone: str) -> str | None:
    """Convert Indian 10-digit or formatted phone numbers to E.164 (+91XXXXXXXXXX)."""
    raw = (raw_phone or '').strip()
    if not raw:
        return None
    if raw.startswith('+'):
        digits = '+' + re.sub(r'\D', '', raw[1:])
        return digits if 10 <= len(digits) <= 16 else None
    digits = re.sub(r'\D', '', raw)
    if len(digits) == 11 and digits.startswith('0'):
        digits = digits[1:]
    if len(digits) == 10:
        return f'+91{digits}'
    if len(digits) == 12 and digits.startswith('91'):
        return f'+{digits}'
    return None


def send_out_for_delivery_sms(order: Order, message_body: str | None = None) -> dict | None:
    """Send Out-for-Delivery SMS via Twilio Messages API if TWILIO_* env vars are set."""
    sid = (os.environ.get('TWILIO_ACCOUNT_SID') or getattr(settings, 'TWILIO_ACCOUNT_SID', '') or '').strip()
    token = (os.environ.get('TWILIO_AUTH_TOKEN') or getattr(settings, 'TWILIO_AUTH_TOKEN', '') or '').strip()
    from_number = (os.environ.get('TWILIO_PHONE_NUMBER') or getattr(settings, 'TWILIO_PHONE_NUMBER', '') or '').strip()
    if not (sid and token and from_number):
        return None

    to_number = normalize_phone_e164(order.shipping_phone)
    if not to_number:
        return None

    body = message_body or format_out_for_delivery_message(order)
    endpoint = f'https://api.twilio.com/2010-04-01/Accounts/{sid}/Messages.json'
    payload = urllib.parse.urlencode({
        'To': to_number,
        'From': from_number,
        'Body': body,
    }).encode('utf-8')
    auth_b64 = base64.b64encode(f'{sid}:{token}'.encode('utf-8')).decode('ascii')
    req = urllib.request.Request(
        endpoint,
        data=payload,
        method='POST',
        headers={
            'Authorization': f'Basic {auth_b64}',
            'Content-Type': 'application/x-www-form-urlencoded',
        },
    )
    with urllib.request.urlopen(req, timeout=12) as resp:
        return json.loads(resp.read().decode('utf-8'))


def format_out_for_delivery_message(order: Order) -> str:
    """Return a concise customer-facing Out for Delivery text message with 4-digit code."""
    code = generate_delivery_code(order)
    cod_note = f' Keep Rs. {order.total_amount} ready for COD.' if order.payment_method == Order.PAYMENT_COD else ''
    return (
        f'Verve Store: Your order #{order.order_number} is Out for Delivery today. '
        f'Share 4-digit code {code} with the delivery agent.{cod_note}'
    )


def send_order_lifecycle_email(order: Order, event: str) -> bool:
    """Send a customer email notification for order lifecycle milestones."""
    recipient = (getattr(order.user, 'email', '') or '').strip() if order.user_id else ''
    if not recipient:
        return False

    customer_name = (order.shipping_name or getattr(order.user, 'full_name', '') or 'Customer').strip()
    order_num = order.order_number
    from_email = (
        (getattr(settings, 'DEFAULT_FROM_EMAIL', '') or '').strip()
        or (getattr(settings, 'EMAIL_HOST_USER', '') or '').strip()
        or 'noreply@vervestore.local'
    )

    if event == Order.STATUS_CONFIRMED:
        subject = f'Verve Store — Order #{order_num} Confirmed'
        body = (
            f'Hi {customer_name},\n\n'
            f'Your Verve Store order #{order_num} has been confirmed and is being prepared for dispatch.\n'
            f'Total Amount: Rs. {order.total_amount} ({order.payment_method.upper()})\n\n'
            'Thank you for shopping with Verve Store!'
        )
    elif event == Order.STATUS_SHIPPED:
        code = generate_delivery_code(order)
        eta_text = order.estimated_delivery_date.strftime('%d %b %Y') if order.estimated_delivery_date else 'Soon'
        cod_line = (
            f'Please keep Rs. {order.total_amount} ready for Cash on Delivery.\n'
            if order.payment_method == Order.PAYMENT_COD
            else ''
        )
        subject = f'Verve Store — Order #{order_num} Out for Delivery (Code: {code})'
        body = (
            f'Hi {customer_name},\n\n'
            f'Great news! Your Verve Store order #{order_num} has been shipped and is Out for Delivery.\n'
            f'Estimated Delivery: {eta_text}\n'
            f'Delivery Verification Code: {code}\n'
            f'{cod_line}'
            'Please share this 4-digit code with the delivery agent when your order arrives.\n\n'
            'Thank you for shopping with Verve Store!'
        )
    elif event == Order.STATUS_DELIVERED:
        subject = f'Verve Store — Order #{order_num} Delivered'
        body = (
            f'Hi {customer_name},\n\n'
            f'Your Verve Store order #{order_num} has been delivered and verified.\n'
            'We hope you love your purchase!\n\n'
            'Verve Store'
        )
    elif event == Order.STATUS_COMPLETED:
        subject = f'Verve Store — Order #{order_num} Completed'
        body = (
            f'Hi {customer_name},\n\n'
            f'Your Verve Store order #{order_num} is now marked as completed.\n'
            'Thank you for shopping with Verve Store!'
        )
    else:
        subject = f'Verve Store — Order #{order_num} Update ({order.get_status_display()})'
        body = (
            f'Hi {customer_name},\n\n'
            f'Your Verve Store order #{order_num} status is now: {order.get_status_display()}.\n\n'
            'Verve Store'
        )

    send_mail(
        subject=subject,
        message=body,
        from_email=from_email,
        recipient_list=[recipient],
        fail_silently=False,
    )
    return True


def complete_delivery_with_code(
    order_id: int,
    raw_code: str | int | None,
    *,
    actor_label: str = '',
    send_email: bool = True,
) -> Order:
    """Verify the 4-digit delivery code and mark a shipped order as delivered."""
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None:
            raise DeliveryVerificationError('order_not_found', 'Order not found.', status_code=404)

        if order.status != Order.STATUS_SHIPPED:
            raise DeliveryVerificationError(
                'invalid_order_status',
                f'Order #{order.order_number} must be in shipped/out-for-delivery state to verify delivery (current: {order.status}).',
                status_code=409,
            )

        if not verify_delivery_code(order, raw_code):
            raise DeliveryVerificationError(
                'invalid_delivery_code',
                'Invalid 4-digit delivery verification code.',
                status_code=400,
            )

        now = timezone.now()
        actor_suffix = f' by {actor_label}' if actor_label else ''
        order.status = Order.STATUS_DELIVERED
        order.delivered_at = now
        order.order_notes = _append_note(
            order.order_notes,
            f'{DELIVERY_VERIFIED_MARKER} Code verified{actor_suffix} at {now.strftime("%Y-%m-%d %H:%M UTC")}.',
        )
        order.save(update_fields=['status', 'delivered_at', 'order_notes', 'updated_at'])

    if send_email:
        try:
            send_order_lifecycle_email(order, Order.STATUS_DELIVERED)
        except Exception:
            pass
    return order


def advance_order_lifecycle(now=None, *, send_emails: bool = True) -> dict:
    """
    Advance eligible orders through:
      pending -> confirmed (>= 1h)
      confirmed -> shipped (>= 24h or estimated_delivery_date <= today + 1 day)
      delivered -> completed (>= 24h after delivered_at)
    Sends customer email notifications and records Out-for-Delivery text message on shipped.
    """
    current_time = now or timezone.now()
    today = timezone.localdate(current_time) if timezone.is_aware(current_time) else current_time.date()

    confirmed_ids: list[int] = []
    shipped_ids: list[int] = []
    completed_ids: list[int] = []
    emails_sent_ids: list[int] = []
    email_errors: list[dict] = []
    out_for_delivery_messages: list[dict] = []

    candidate_ids = list(
        Order.objects.filter(
            status__in=[
                Order.STATUS_PENDING,
                Order.STATUS_CONFIRMED,
                Order.STATUS_DELIVERED,
            ]
        ).values_list('id', flat=True)
    )

    for order_id in candidate_ids:
        transitioned_event: str | None = None
        transitioned_order: Order | None = None

        with transaction.atomic():
            order = Order.objects.select_for_update().filter(pk=order_id).first()
            if order is None:
                continue

            if order.status == Order.STATUS_PENDING:
                if current_time - order.created_at >= timedelta(hours=1):
                    order.status = Order.STATUS_CONFIRMED
                    order.order_notes = _append_note(
                        order.order_notes,
                        f'[Auto-Progress] Order confirmed at {current_time.strftime("%Y-%m-%d %H:%M UTC")}.',
                    )
                    order.save(update_fields=['status', 'order_notes', 'updated_at'])
                    confirmed_ids.append(order.id)
                    transitioned_event = Order.STATUS_CONFIRMED
                    transitioned_order = order

            elif order.status == Order.STATUS_CONFIRMED:
                due_soon = (
                    order.estimated_delivery_date is not None
                    and order.estimated_delivery_date <= today + timedelta(days=1)
                )
                if (current_time - order.created_at >= timedelta(hours=24)) or due_soon:
                    order.status = Order.STATUS_SHIPPED
                    text_msg = format_out_for_delivery_message(order)
                    order.order_notes = _append_note(
                        order.order_notes,
                        f'[Auto-Progress] Order shipped & out for delivery at {current_time.strftime("%Y-%m-%d %H:%M UTC")}.',
                    )
                    order.order_notes = _append_note(
                        order.order_notes,
                        f'{OUT_FOR_DELIVERY_MSG_MARKER} {text_msg}',
                    )
                    order.save(update_fields=['status', 'order_notes', 'updated_at'])
                    shipped_ids.append(order.id)
                    out_for_delivery_messages.append({
                        'order_id': order.id,
                        'order_number': order.order_number,
                        'phone': order.shipping_phone,
                        'message': text_msg,
                    })
                    transitioned_event = Order.STATUS_SHIPPED
                    transitioned_order = order

            elif order.status == Order.STATUS_DELIVERED:
                delivered_ref = order.delivered_at or order.updated_at
                if current_time - delivered_ref >= timedelta(hours=24):
                    order.status = Order.STATUS_COMPLETED
                    order.order_notes = _append_note(
                        order.order_notes,
                        f'[Auto-Progress] Order completed at {current_time.strftime("%Y-%m-%d %H:%M UTC")}.',
                    )
                    order.save(update_fields=['status', 'order_notes', 'updated_at'])
                    completed_ids.append(order.id)
                    transitioned_event = Order.STATUS_COMPLETED
                    transitioned_order = order

        if send_emails and transitioned_order is not None and transitioned_event is not None:
            try:
                if send_order_lifecycle_email(transitioned_order, transitioned_event):
                    emails_sent_ids.append(transitioned_order.id)
            except Exception as exc:
                email_errors.append({'order_id': transitioned_order.id, 'error': str(exc)})
            if transitioned_event == Order.STATUS_SHIPPED:
                try:
                    send_out_for_delivery_sms(transitioned_order)
                except Exception:
                    pass

    return {
        'checked_at': current_time.isoformat(),
        'confirmed': confirmed_ids,
        'shipped': shipped_ids,
        'completed': completed_ids,
        'emails_sent': emails_sent_ids,
        'email_errors': email_errors,
        'out_for_delivery_messages': out_for_delivery_messages,
        'counts': {
            'confirmed': len(confirmed_ids),
            'shipped': len(shipped_ids),
            'completed': len(completed_ids),
            'emails_sent': len(emails_sent_ids),
            'email_errors': len(email_errors),
            'messages_created': len(out_for_delivery_messages),
        },
    }
