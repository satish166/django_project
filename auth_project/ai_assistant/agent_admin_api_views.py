from datetime import datetime, timedelta
from decimal import Decimal, InvalidOperation
import hashlib
import hmac
import json
import os

from django.conf import settings
from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.http import HttpResponse, JsonResponse
from django.urls import reverse
from django.utils import timezone
from django.views.decorators.csrf import csrf_exempt
from rest_framework.permissions import BasePermission
from rest_framework.response import Response

from products_app.models import Order, Product
from products_app.services.order_lifecycle import (
    DeliveryVerificationError,
    advance_order_lifecycle,
    complete_delivery_with_code,
)
from products_app.services.order_services import OrderValidationError, cancel_customer_order
from products_app.services.trending_service import refresh_trending_products

from .agent_api_views import AgentAPIView, _is_strict_int, _money
from .agent_auth import agent_error
from .models import AgentAuditLog, AgentIdempotencyKey
from .twilio_voice import (
    TwilioCallError,
    build_delivery_twiml,
    build_dtmf_response_twiml,
    build_signed_public_url,
    normalize_phone_e164,
    trigger_twilio_call,
    verify_twilio_signature,
)

LOW_STOCK_DEFAULT = getattr(settings, 'AGENT_LOW_STOCK_THRESHOLD', 5)
IDEMPOTENCY_TTL_HOURS = 24
TRENDING_REFRESH_COOLDOWN_SECONDS = 300

ALLOWED_ORDER_TRANSITIONS = {
    Order.STATUS_PENDING: [Order.STATUS_CONFIRMED, Order.STATUS_CANCELLED],
    Order.STATUS_CONFIRMED: [Order.STATUS_SHIPPED, Order.STATUS_CANCELLED],
    Order.STATUS_SHIPPED: [Order.STATUS_DELIVERED, Order.STATUS_CANCELLED],
    Order.STATUS_DELIVERED: [Order.STATUS_COMPLETED],
    Order.STATUS_COMPLETED: [],
    Order.STATUS_CANCELLED: [],
}


class IsActiveStaff(BasePermission):
    """Strictly verify active staff status from DB (never trust JWT role claims)."""

    message = 'Admin access is required.'

    def has_permission(self, request, view):
        user = request.user
        return bool(user and user.is_authenticated and user.is_active and user.is_staff)


class AgentAdminAPIView(AgentAPIView):
    permission_classes = [IsActiveStaff]


def _mask_email(email: str) -> str:
    clean = (email or '').strip()
    if '@' not in clean:
        return '***'
    local, domain = clean.split('@', 1)
    prefix = local[:1] if local else '*'
    return f'{prefix}***@{domain}'


def _parse_iso_date(raw: str):
    if not raw:
        return None
    try:
        return datetime.strptime(raw.strip(), '%Y-%m-%d').date()
    except ValueError:
        return None


def _hash_payload(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


def _validate_idempotency_key(request):
    idem_key = (request.META.get('HTTP_IDEMPOTENCY_KEY') or '').strip()
    if not idem_key:
        return None, agent_error(
            'missing_idempotency_key',
            'Idempotency-Key header (16 to 64 characters) is required.',
            status=400,
        )
    if not (16 <= len(idem_key) <= 64):
        return None, agent_error(
            'invalid_idempotency_key',
            'Idempotency-Key must be between 16 and 64 characters.',
            status=400,
        )
    return idem_key, None


def _order_payment_status(order: Order) -> str:
    return 'not_required' if order.payment_method == Order.PAYMENT_COD else 'pending'


# --- 1. Admin Orders List ---

class AdminOrdersListAPI(AgentAdminAPIView):
    def get(self, request):
        status_filter = (request.GET.get('status') or 'all').strip().lower()
        allowed_statuses = {'all', Order.STATUS_PENDING, Order.STATUS_CONFIRMED, Order.STATUS_SHIPPED, Order.STATUS_DELIVERED, Order.STATUS_COMPLETED, Order.STATUS_CANCELLED}
        if status_filter not in allowed_statuses:
            return agent_error('invalid_status', 'Invalid status filter.', status=400)

        try:
            limit = max(1, min(int(request.GET.get('limit') or 20), 50))
        except ValueError:
            limit = 20

        qs = Order.objects.select_related('user').prefetch_related('items').order_by('-id')
        if status_filter != 'all':
            qs = qs.filter(status=status_filter)

        q = (request.GET.get('q') or '').strip()
        if q:
            cond = Q(order_number__icontains=q) | Q(user__email__icontains=q)
            if q.isdigit():
                cond |= Q(pk=int(q))
            qs = qs.filter(cond)

        date_from = _parse_iso_date(request.GET.get('date_from') or '')
        if date_from:
            qs = qs.filter(created_at__date__gte=date_from)
        date_to = _parse_iso_date(request.GET.get('date_to') or '')
        if date_to:
            qs = qs.filter(created_at__date__lte=date_to)

        raw_cursor = (request.GET.get('cursor') or '').strip()
        if raw_cursor:
            if not raw_cursor.isdigit():
                return agent_error('invalid_cursor', 'cursor must be a numeric order ID.', status=400)
            qs = qs.filter(id__lt=int(raw_cursor))

        rows = list(qs[: limit + 1])
        has_more = len(rows) > limit
        page = rows[:limit]
        next_cursor = str(page[-1].id) if has_more and page else None

        results = [
            {
                'id': o.id,
                'order_number': o.order_number,
                'customer': {
                    'id': o.user_id,
                    'name': o.user.display_name if o.user_id else '',
                    'email_masked': _mask_email(o.user.email if o.user_id else ''),
                },
                'status': o.status,
                'payment_method': o.payment_method,
                'payment_status': _order_payment_status(o),
                'final_amount': _money(o.total_amount),
                'currency': 'INR',
                'created_at': o.created_at.isoformat(),
                'item_count': sum(item.quantity for item in o.items.all()),
            }
            for o in page
        ]
        return Response({'ok': True, 'results': results, 'next_cursor': next_cursor})


# --- 2. Admin Order Detail ---

class AdminOrderDetailAPI(AgentAdminAPIView):
    def get(self, request, order_id):
        order = (
            Order.objects.select_related('user')
            .prefetch_related('items__product')
            .filter(pk=order_id)
            .first()
        )
        if order is None:
            return agent_error('not_found', 'Order not found.', status=404)

        return Response({
            'ok': True,
            'order': {
                'id': order.id,
                'order_number': order.order_number,
                'customer': {
                    'id': order.user_id,
                    'name': order.user.display_name if order.user_id else '',
                    'email_masked': _mask_email(order.user.email if order.user_id else ''),
                },
                'status': order.status,
                'payment_method': order.payment_method,
                'payment_status': _order_payment_status(order),
                'final_amount': _money(order.total_amount),
                'currency': 'INR',
                'items': [
                    {
                        'product_id': item.product_id,
                        'name': item.product.name,
                        'unit_price': _money(item.unit_price),
                        'quantity': item.quantity,
                        'line_total': _money(item.line_revenue),
                    }
                    for item in order.items.all()
                ],
                'address': {
                    'full_name': order.shipping_name,
                    'phone': order.shipping_phone,
                    'line1': order.shipping_address_line1,
                    'line2': order.shipping_address_line2 or '',
                    'city': order.shipping_city,
                    'state': order.shipping_state,
                    'pincode': order.shipping_pincode,
                },
                'status_history': order.tracking_steps,
                'created_at': order.created_at.isoformat(),
                'updated_at': order.updated_at.isoformat(),
            },
        })


# --- 3. Admin Order Status Update ---

class AdminOrderStatusAPI(AgentAdminAPIView):
    def patch(self, request, order_id):
        data = request.data if isinstance(request.data, dict) else {}
        if data.get('confirmed') is not True:
            return agent_error('confirmation_required', 'confirmed must be true to update order status.', status=400)

        target_status = (data.get('status') or '').strip().lower()
        note = ' '.join(str(data.get('note') or '').split())[:250]

        with transaction.atomic():
            order = Order.objects.select_for_update().filter(pk=order_id).first()
            if order is None:
                return agent_error('not_found', 'Order not found.', status=404)

            prev_status = order.status
            allowed = ALLOWED_ORDER_TRANSITIONS.get(prev_status, [])
            if target_status not in allowed:
                return agent_error(
                    'invalid_transition',
                    f'Cannot transition order from {prev_status} to {target_status or "(empty)"}.',
                    status=409,
                    allowed=allowed,
                )

            if target_status == Order.STATUS_CANCELLED:
                if order.can_cancel:
                    try:
                        order = cancel_customer_order(order)
                    except OrderValidationError as exc:
                        return agent_error('invalid_transition', str(exc), status=409, allowed=allowed)
                else:
                    # Shipped -> cancelled by admin restores product stock atomically
                    items = list(order.items.all())
                    locked_products = {
                        p.pk: p for p in Product.objects.select_for_update().filter(pk__in=[i.product_id for i in items])
                    }
                    for item in items:
                        prod = locked_products.get(item.product_id)
                        if prod is not None:
                            prod.stock += item.quantity
                            prod.save(update_fields=['stock'])
                    order.status = Order.STATUS_CANCELLED
                    order.save(update_fields=['status', 'updated_at'])
            else:
                order.status = target_status
                update_fields = ['status', 'updated_at']
                if target_status == Order.STATUS_DELIVERED and not order.delivered_at:
                    order.delivered_at = timezone.now()
                    update_fields.append('delivered_at')
                order.save(update_fields=update_fields)

            if note:
                note_line = f'Admin status note ({target_status}): {note}'
                order.order_notes = f'{order.order_notes}\n{note_line}' if order.order_notes else note_line
                order.save(update_fields=['order_notes', 'updated_at'])

            AgentAuditLog.objects.create(
                actor=request.user,
                action='order_status_update',
                object_id=str(order.id),
                before_json={'status': prev_status},
                after_json={'status': order.status},
                reason=note,
            )

        return Response({
            'ok': True,
            'order': {
                'id': order.id,
                'status': order.status,
                'updated_at': order.updated_at.isoformat(),
            },
        })


# --- 4. Admin Products List ---

class AdminProductsListAPI(AgentAdminAPIView):
    def get(self, request):
        try:
            limit = max(1, min(int(request.GET.get('limit') or 20), 50))
        except ValueError:
            limit = 20

        qs = Product.objects.select_related('category').order_by('id')
        q = (request.GET.get('q') or '').strip()
        if q:
            qs = qs.filter(Q(name__icontains=q) | Q(description__icontains=q))
        category = (request.GET.get('category') or '').strip()
        if category:
            qs = qs.filter(Q(category__name__icontains=category) | Q(category__slug__icontains=category))
        if (request.GET.get('low_stock') or '').strip().lower() in {'1', 'true', 'yes'}:
            qs = qs.filter(stock__lte=LOW_STOCK_DEFAULT)

        products = [
            {
                'id': p.id,
                'name': p.name,
                'price': _money(p.price),
                'stock': p.stock,
                'available': p.available,
                'category': p.category.name if p.category else None,
                'low_stock': p.stock <= LOW_STOCK_DEFAULT,
            }
            for p in qs[:limit]
        ]
        return Response({'ok': True, 'count': len(products), 'products': products})


# --- 5. Admin Product Stock Update ---

class AdminProductStockAPI(AgentAdminAPIView):
    def patch(self, request, product_id):
        idem_key, err = _validate_idempotency_key(request)
        if err is not None:
            return err

        data = request.data if isinstance(request.data, dict) else {}
        if data.get('confirmed') is not True:
            return agent_error('confirmation_required', 'confirmed must be true to update stock.', status=400)

        has_stock = 'stock' in data and data.get('stock') is not None
        has_delta = 'delta' in data and data.get('delta') is not None
        if has_stock == has_delta:
            return agent_error('invalid_request', 'Provide either stock or delta, not both.', status=400)

        if has_stock and (not _is_strict_int(data['stock']) or data['stock'] < 0):
            return agent_error('invalid_stock', 'stock must be an integer of 0 or more.', status=400)
        if has_delta and not _is_strict_int(data['delta']):
            return agent_error('invalid_delta', 'delta must be an integer.', status=400)

        reason = ' '.join(str(data.get('reason') or '').split())[:250]
        if not reason:
            return agent_error('reason_required', 'A reason is required for stock updates.', status=400)

        req_hash = _hash_payload({
            'action': 'stock',
            'product_id': product_id,
            'stock': data.get('stock') if has_stock else None,
            'delta': data.get('delta') if has_delta else None,
            'reason': reason,
        })
        cutoff = timezone.now() - timedelta(hours=IDEMPOTENCY_TTL_HOURS)

        try:
            with transaction.atomic():
                AgentIdempotencyKey.objects.filter(user=request.user, created_at__lt=cutoff).delete()
                existing = AgentIdempotencyKey.objects.select_for_update().filter(
                    user=request.user, key=idem_key
                ).first()
                if existing is not None:
                    if existing.request_hash != req_hash:
                        return agent_error('idempotency_conflict', 'Idempotency-Key reused with different body.', status=409)
                    replayed = dict(existing.response_json)
                    replayed['replayed'] = True
                    return Response(replayed, status=200)

                product = Product.objects.select_for_update().filter(pk=product_id).first()
                if product is None:
                    return agent_error('not_found', 'Product not found.', status=404)

                prev_stock = product.stock
                new_stock = data['stock'] if has_stock else prev_stock + data['delta']
                if new_stock < 0:
                    return agent_error('negative_stock', 'Resulting stock cannot be negative.', status=422)

                product.stock = new_stock
                product.save(update_fields=['stock'])

                AgentAuditLog.objects.create(
                    actor=request.user,
                    action='product_stock_update',
                    object_id=str(product.id),
                    before_json={'stock': prev_stock},
                    after_json={'stock': new_stock},
                    reason=reason,
                )
                body = {
                    'ok': True,
                    'product': {'id': product.id, 'stock': new_stock, 'previous_stock': prev_stock},
                }
                AgentIdempotencyKey.objects.create(
                    user=request.user,
                    key=idem_key,
                    request_hash=req_hash,
                    response_json=body,
                )
        except IntegrityError:
            return agent_error('idempotency_conflict', 'Idempotency-Key reused with different body.', status=409)

        return Response(body, status=200)


# --- 6. Admin Product Price Update ---

class AdminProductPriceAPI(AgentAdminAPIView):
    def patch(self, request, product_id):
        idem_key, err = _validate_idempotency_key(request)
        if err is not None:
            return err

        data = request.data if isinstance(request.data, dict) else {}
        if data.get('confirmed') is not True:
            return agent_error('confirmation_required', 'confirmed must be true to update price.', status=400)

        try:
            new_price = Decimal(str(data.get('price'))).quantize(Decimal('0.01'))
        except (InvalidOperation, TypeError, ValueError):
            return agent_error('invalid_price', 'Provide a valid decimal price.', status=400)
        if new_price <= Decimal('0.00'):
            return agent_error('invalid_price', 'price must be greater than 0.', status=400)

        confirm_large = data.get('confirm_large_change') is True
        req_hash = _hash_payload({
            'action': 'price',
            'product_id': product_id,
            'price': str(new_price),
            'confirm_large_change': confirm_large,
        })
        cutoff = timezone.now() - timedelta(hours=IDEMPOTENCY_TTL_HOURS)

        try:
            with transaction.atomic():
                AgentIdempotencyKey.objects.filter(user=request.user, created_at__lt=cutoff).delete()
                existing = AgentIdempotencyKey.objects.select_for_update().filter(
                    user=request.user, key=idem_key
                ).first()
                if existing is not None:
                    if existing.request_hash != req_hash:
                        return agent_error('idempotency_conflict', 'Idempotency-Key reused with different body.', status=409)
                    replayed = dict(existing.response_json)
                    replayed['replayed'] = True
                    return Response(replayed, status=200)

                product = Product.objects.select_for_update().filter(pk=product_id).first()
                if product is None:
                    return agent_error('not_found', 'Product not found.', status=404)

                prev_price = product.price
                if prev_price > Decimal('0.00'):
                    pct_change = abs(new_price - prev_price) / prev_price
                    if pct_change > Decimal('0.30') and not confirm_large:
                        return agent_error(
                            'large_price_change',
                            'Price change exceeds 30%. Re-submit with confirm_large_change=true after explicit confirmation.',
                            status=409,
                            previous_price=_money(prev_price),
                            requested_price=_money(new_price),
                        )

                product.price = new_price
                product.save(update_fields=['price'])

                AgentAuditLog.objects.create(
                    actor=request.user,
                    action='product_price_update',
                    object_id=str(product.id),
                    before_json={'price': _money(prev_price)},
                    after_json={'price': _money(new_price)},
                    reason=' '.join(str(data.get('reason') or '').split())[:250],
                )
                body = {
                    'ok': True,
                    'product': {
                        'id': product.id,
                        'price': _money(new_price),
                        'previous_price': _money(prev_price),
                    },
                }
                AgentIdempotencyKey.objects.create(
                    user=request.user,
                    key=idem_key,
                    request_hash=req_hash,
                    response_json=body,
                )
        except IntegrityError:
            return agent_error('idempotency_conflict', 'Idempotency-Key reused with different body.', status=409)

        return Response(body, status=200)


# --- 7. Low-Stock Report ---

class AdminLowStockReportAPI(AgentAdminAPIView):
    def get(self, request):
        try:
            threshold = max(0, int(request.GET.get('threshold', LOW_STOCK_DEFAULT)))
        except ValueError:
            threshold = LOW_STOCK_DEFAULT
        try:
            limit = max(1, min(int(request.GET.get('limit') or 50), 100))
        except ValueError:
            limit = 50

        rows = list(
            Product.objects.filter(stock__lte=threshold)
            .order_by('stock', 'id')[:limit]
        )
        return Response({
            'ok': True,
            'threshold': threshold,
            'count': len(rows),
            'items': [
                {'product_id': p.id, 'name': p.name, 'stock': p.stock}
                for p in rows
            ],
        })


# --- 8. High-Risk COD Report (staff-only cod_failure_probability) ---

class AdminCodRiskReportAPI(AgentAdminAPIView):
    def get(self, request):
        try:
            min_risk = float(request.GET.get('min_risk', '0.7'))
        except ValueError:
            return agent_error('invalid_min_risk', 'min_risk must be a number between 0 and 1.', status=400)
        if not (0.0 <= min_risk <= 1.0):
            return agent_error('invalid_min_risk', 'min_risk must be between 0 and 1.', status=400)

        status_filter = (request.GET.get('status') or Order.STATUS_PENDING).strip().lower()
        try:
            limit = max(1, min(int(request.GET.get('limit') or 50), 100))
        except ValueError:
            limit = 50

        qs = (
            Order.objects.select_related('user')
            .filter(
                payment_method=Order.PAYMENT_COD,
                cod_failure_probability__isnull=False,
                cod_failure_probability__gte=min_risk,
            )
            .order_by('-cod_failure_probability', '-created_at')
        )
        if status_filter != 'all':
            qs = qs.filter(status=status_filter)

        orders = list(qs[:limit])
        return Response({
            'ok': True,
            'count': len(orders),
            'orders': [
                {
                    'order_id': o.id,
                    'order_number': o.order_number,
                    'customer_masked': _mask_email(o.user.email if o.user_id else ''),
                    'final_amount': _money(o.total_amount),
                    'cod_failure_probability': round(float(o.cod_failure_probability), 4),
                    'cod_risk_label': o.cod_risk_label,
                    'created_at': o.created_at.isoformat(),
                }
                for o in orders
            ],
        })


# --- 9. Trending Products Refresh ---

class AdminTrendingRefreshAPI(AgentAdminAPIView):
    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        if data.get('confirmed') is not True:
            return agent_error('confirmation_required', 'confirmed must be true to refresh trending products.', status=400)

        rl_key = 'agent_admin_trending_refresh_rl'
        if not cache.add(rl_key, 1, timeout=TRENDING_REFRESH_COOLDOWN_SECONDS):
            return agent_error(
                'rate_limited',
                'Trending products can only be refreshed once every 5 minutes.',
                status=429,
            )

        result = refresh_trending_products(force=True)
        AgentAuditLog.objects.create(
            actor=request.user,
            action='trending_refresh',
            object_id='trending',
            before_json=None,
            after_json={'count': result['count'], 'status': result['status']},
        )
        return Response({
            'ok': True,
            'refreshed_at': result['refreshed_at'].isoformat() if result['refreshed_at'] else None,
            'count': result['count'],
        })


# --- 10. Delivery-Day Orders & Twilio Voice Call Demo ---

class AdminOrdersDueTodayAPI(AgentAdminAPIView):
    def get(self, request):
        today = timezone.localdate()
        all_active = (request.GET.get('all_active') or '').strip().lower() in {'1', 'true', 'yes'}
        qs = Order.objects.filter(
            status__in=[Order.STATUS_PENDING, Order.STATUS_CONFIRMED, Order.STATUS_SHIPPED]
        ).order_by('-id')
        if not all_active:
            qs = qs.filter(estimated_delivery_date=today)

        orders = [
            {
                'order_id': o.id,
                'order_number': o.order_number,
                'status': o.status,
                'payment_method': o.payment_method,
                'total_amount': _money(o.total_amount),
                'estimated_delivery_date': (
                    o.estimated_delivery_date.isoformat() if o.estimated_delivery_date else None
                ),
                'shipping_name': o.shipping_name,
                'phone_e164': normalize_phone_e164(o.shipping_phone),
            }
            for o in qs[:50]
        ]
        return Response({'ok': True, 'date': today.isoformat(), 'count': len(orders), 'orders': orders})


class AdminTriggerDeliveryCallAPI(AgentAdminAPIView):
    def post(self, request, order_id):
        order = Order.objects.filter(pk=order_id).first()
        if order is None:
            return agent_error('not_found', 'Order not found.', status=404)
        if order.status in {Order.STATUS_DELIVERED, Order.STATUS_COMPLETED, Order.STATUS_CANCELLED}:
            return agent_error(
                'order_not_callable',
                f'Cannot place a delivery confirmation call for a {order.status} order.',
                status=409,
            )

        data = request.data if isinstance(request.data, dict) else {}
        raw_phone = data.get('to_phone') or order.shipping_phone
        to_number = normalize_phone_e164(raw_phone)
        if not to_number:
            return agent_error('invalid_phone', 'Order does not have a valid phone number.', status=400)

        twiml_url = build_signed_public_url(request, reverse('agent-twilio-voice', args=[order.id]))
        try:
            call_data = trigger_twilio_call(to_number, twiml_url)
        except RuntimeError as exc:
            return agent_error('not_configured', str(exc), status=503)
        except TwilioCallError as exc:
            return agent_error('twilio_error', str(exc), status=502)

        AgentAuditLog.objects.create(
            actor=request.user,
            action='delivery_call_triggered',
            object_id=str(order.id),
            before_json={'status': order.status},
            after_json={'call_sid': call_data.get('sid', ''), 'to': to_number},
        )
        return Response({
            'ok': True,
            'order_id': order.id,
            'order_number': order.order_number,
            'call_sid': call_data.get('sid', ''),
            'status': call_data.get('status', 'queued'),
            'to': to_number,
        })


@csrf_exempt
def twilio_delivery_voice_webhook(request, order_id):
    """Serve TwiML greeting and Gather DTMF (1=confirm, 2=reschedule) for Twilio."""
    if not verify_twilio_signature(request):
        return HttpResponse('Forbidden', status=403)

    order = Order.objects.filter(pk=order_id).first()
    if order is None:
        return HttpResponse(
            '<?xml version="1.0" encoding="UTF-8"?><Response><Say>Order not found. Goodbye.</Say></Response>',
            content_type='application/xml',
        )

    gather_url = build_signed_public_url(request, reverse('agent-twilio-dtmf', args=[order.id]))
    return HttpResponse(build_delivery_twiml(order, gather_url), content_type='application/xml')


@csrf_exempt
def twilio_delivery_dtmf_webhook(request, order_id):
    """Handle customer DTMF keypress (1=confirm delivery, 2=reschedule +1 day)."""
    if not verify_twilio_signature(request):
        return HttpResponse('Forbidden', status=403)

    digit = (request.POST.get('Digits') or '').strip()
    with transaction.atomic():
        order = Order.objects.select_for_update().filter(pk=order_id).first()
        if order is None:
            return HttpResponse(
                '<?xml version="1.0" encoding="UTF-8"?><Response><Say>Order not found. Goodbye.</Say></Response>',
                content_type='application/xml',
            )

        prev_status = order.status
        prev_eta = order.estimated_delivery_date.isoformat() if order.estimated_delivery_date else None
        update_fields = ['order_notes', 'updated_at']

        if digit == '1':
            if order.status == Order.STATUS_PENDING:
                order.status = Order.STATUS_CONFIRMED
                update_fields.append('status')
            note = '[Delivery Call] Customer pressed 1: Confirmed delivery for today.'
            order.order_notes = f'{order.order_notes}\n{note}' if order.order_notes else note
            order.save(update_fields=update_fields)
        elif digit == '2':
            base_date = order.estimated_delivery_date or timezone.localdate()
            order.estimated_delivery_date = base_date + timedelta(days=1)
            update_fields.append('estimated_delivery_date')
            note = f'[Delivery Call] Customer pressed 2: Rescheduled delivery to {order.estimated_delivery_date.isoformat()}.'
            order.order_notes = f'{order.order_notes}\n{note}' if order.order_notes else note
            order.save(update_fields=update_fields)

        if digit in {'1', '2'}:
            AgentAuditLog.objects.create(
                actor=None,
                action='delivery_call_dtmf',
                object_id=str(order.id),
                before_json={'status': prev_status, 'eta': prev_eta},
                after_json={
                    'status': order.status,
                    'eta': order.estimated_delivery_date.isoformat() if order.estimated_delivery_date else None,
                    'digit': digit,
                },
                reason=f'Twilio DTMF digit {digit}',
            )

    return HttpResponse(build_dtmf_response_twiml(digit, order), content_type='application/xml')


class AdminVerifyDeliveryAPI(AgentAdminAPIView):
    def post(self, request, order_id: int):
        if request.data.get('confirmed') is not True:
            return agent_error(
                'confirmation_required',
                'confirmed=true is required to verify delivery.',
                status_code=400,
            )

        raw_code = request.data.get('code')
        if raw_code is None or str(raw_code).strip() == '':
            return agent_error('validation_error', 'code is required.', status_code=400)

        before_order = Order.objects.filter(pk=order_id).first()
        prev_status = before_order.status if before_order else None

        try:
            order = complete_delivery_with_code(
                order_id,
                raw_code,
                actor_label=getattr(request.user, 'email', '') or str(request.user.pk),
            )
        except DeliveryVerificationError as exc:
            return agent_error(exc.code, exc.message, status_code=exc.status_code)

        AgentAuditLog.objects.create(
            actor=request.user,
            action='verify_delivery_code',
            object_id=str(order.id),
            before_json={'status': prev_status},
            after_json={
                'status': order.status,
                'delivered_at': order.delivered_at.isoformat() if order.delivered_at else None,
            },
            reason='4-digit delivery verification code confirmed',
        )

        return Response(
            {
                'ok': True,
                'order': {
                    'id': order.id,
                    'order_number': order.order_number,
                    'status': order.status,
                    'delivered_at': order.delivered_at.isoformat() if order.delivered_at else None,
                },
            }
        )


@csrf_exempt
def cron_advance_orders_view(request):
    """Advance order lifecycle automatically via Vercel Cron (GET) or webhook/n8n (POST)."""
    if request.method not in ('GET', 'POST'):
        return JsonResponse(
            {'ok': False, 'error': {'code': 'method_not_allowed', 'message': 'GET or POST required.'}},
            status=405,
        )

    auth_header = (request.META.get('HTTP_AUTHORIZATION') or '').strip()
    token = ''
    if auth_header.lower().startswith('bearer '):
        token = auth_header[7:].strip()

    allowed_secrets = [
        secret
        for secret in (
            (os.environ.get('CRON_SECRET') or '').strip(),
            (getattr(settings, 'AGENT_JWT_SECRET', '') or '').strip(),
        )
        if secret
    ]
    if not token or not any(hmac.compare_digest(token, secret) for secret in allowed_secrets):
        return JsonResponse(
            {'ok': False, 'error': {'code': 'unauthorized', 'message': 'Invalid or missing cron bearer token.'}},
            status=401,
        )

    trigger_calls = str(request.GET.get('trigger_calls', '')).strip().lower() in {'1', 'true', 'yes'}
    if request.method == 'POST' and request.body:
        try:
            body = json.loads(request.body.decode('utf-8'))
            if isinstance(body, dict) and 'trigger_calls' in body:
                trigger_calls = bool(body.get('trigger_calls'))
        except (ValueError, UnicodeDecodeError):
            pass

    summary = advance_order_lifecycle(trigger_calls=trigger_calls)
    AgentAuditLog.objects.create(
        actor=None,
        action='cron_advance_orders',
        object_id='batch',
        before_json={},
        after_json=summary['counts'],
        reason=f'Automated order lifecycle run (trigger_calls={trigger_calls})',
    )
    return JsonResponse({'ok': True, **summary})
