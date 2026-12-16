from datetime import timedelta
from decimal import Decimal
import hashlib
import json
import re
import time

from django.core.cache import cache
from django.db import IntegrityError, transaction
from django.http import Http404, JsonResponse
from django.utils import timezone
from django.views.decorators.http import require_POST
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from auth_app.models import Address, UserProfile
from auth_app.profile_forms import AddressForm, PHONE_RE
from products_app.models import CartItem, Order, Product
from products_app.services.delivery_service import estimate_delivery_eta
from products_app.services.order_services import (
    OrderValidationError,
    cancel_customer_order,
    create_cod_order_from_cart,
    shipping_payload_from_address,
    validate_payment_method_limit,
    validate_shipping_payload,
)
from products_app.services.store_services import (
    add_product_to_cart,
    clear_cart_entries,
    get_cart_summary,
    remove_cart_entry,
    update_cart_entry,
)

from .agent_auth import (
    AgentJWTAuthentication,
    agent_error,
    agent_exception_handler,
    issue_agent_jwt,
    user_role,
)
from .models import AgentIdempotencyKey, ChatMessage, Conversation

TOKEN_RATE_LIMIT_REQUESTS = 10
TOKEN_RATE_LIMIT_WINDOW_SECONDS = 60
IDEMPOTENCY_TTL_HOURS = 24
CARD_FIELD_PREFIX = 'card_'


def _money(value) -> str:
    return f'{Decimal(str(value)):.2f}'


def _is_strict_int(value) -> bool:
    return isinstance(value, int) and not isinstance(value, bool)


def _is_rate_limited(key: str, limit: int, window_seconds: int) -> bool:
    now = time.time()
    timestamps = cache.get(key, [])
    if not isinstance(timestamps, list):
        timestamps = []
    recent = [ts for ts in timestamps if now - ts < window_seconds]
    if len(recent) >= limit:
        cache.set(key, recent, timeout=window_seconds)
        return True
    recent.append(now)
    cache.set(key, recent, timeout=window_seconds)
    return False


def _serialize_cart(request) -> dict:
    summary = get_cart_summary(request)
    items = []
    for entry in summary['cart_items']:
        product = entry['product']
        items.append({
            'item_id': entry['item_id'],
            'product_id': product.id,
            'name': product.name,
            'unit_price': _money(product.price),
            'quantity': entry['quantity'],
            'stock': product.stock,
            'line_total': _money(entry['line_total']),
            'image_url': product.image or '',
        })
    subtotal = _money(summary['cart_subtotal'])
    return {
        'items': items,
        'cart_count': summary['cart_count'],
        'subtotal': subtotal,
        'discount': '0.00',
        'final_amount': subtotal,
        'currency': 'INR',
    }


def _serialize_address(address: Address) -> dict:
    return {
        'id': address.id,
        'label': address.label,
        'full_name': address.full_name,
        'phone': address.phone,
        'line1': address.address_line1,
        'line2': address.address_line2 or '',
        'city': address.city,
        'state': address.state,
        'pincode': address.pincode,
        'is_default': address.is_default,
    }


def _serialize_shipping_dict(shipping_data: dict) -> dict:
    return {
        'full_name': shipping_data['shipping_name'],
        'phone': shipping_data['shipping_phone'],
        'line1': shipping_data['shipping_address_line1'],
        'line2': shipping_data.get('shipping_address_line2') or '',
        'city': shipping_data['shipping_city'],
        'state': shipping_data['shipping_state'],
        'pincode': shipping_data['shipping_pincode'],
    }


def _normalize_shipping_input(raw: dict) -> dict:
    if not isinstance(raw, dict):
        raise OrderValidationError('Shipping address must be a JSON object.')
    return validate_shipping_payload({
        'shipping_name': raw.get('full_name') or raw.get('shipping_name') or '',
        'shipping_phone': raw.get('phone') or raw.get('shipping_phone') or '',
        'shipping_address_line1': raw.get('line1') or raw.get('address_line1') or raw.get('shipping_address_line1') or '',
        'shipping_address_line2': raw.get('line2') or raw.get('address_line2') or raw.get('shipping_address_line2') or '',
        'shipping_city': raw.get('city') or raw.get('shipping_city') or '',
        'shipping_state': raw.get('state') or raw.get('shipping_state') or '',
        'shipping_pincode': raw.get('pincode') or raw.get('shipping_pincode') or '',
    })


def _serialize_order(order: Order, include_tracking: bool = False) -> dict:
    payment_status = 'not_required' if order.payment_method == Order.PAYMENT_COD else 'pending'
    data = {
        'id': order.id,
        'order_number': order.order_number,
        'status': order.status,
        'payment_method': order.payment_method,
        'payment_status': payment_status,
        'total_amount': _money(order.total_amount),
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
        'shipping': {
            'full_name': order.shipping_name,
            'phone': order.shipping_phone,
            'line1': order.shipping_address_line1,
            'line2': order.shipping_address_line2 or '',
            'city': order.shipping_city,
            'state': order.shipping_state,
            'pincode': order.shipping_pincode,
        },
        'created_at': order.created_at.isoformat(),
    }
    if include_tracking:
        eta = estimate_delivery_eta(
            pincode=order.shipping_pincode,
            state=order.shipping_state,
            total_items=max(1, sum(i.quantity for i in order.items.all())),
            payment_method=order.payment_method,
            when=order.created_at,
        )
        eta_payload = {k: v for k, v in eta.items() if k != 'date_to'}
        data['eta'] = eta_payload
        data['estimated_delivery_date'] = (
            order.estimated_delivery_date.isoformat()
            if order.estimated_delivery_date
            else None
        )
        data['tracking_steps'] = order.tracking_steps
    return data


def _serialize_profile(user) -> dict:
    phone = user.phone or getattr(getattr(user, 'profile', None), 'phone', '') or ''
    return {
        'id': user.pk,
        'name': user.display_name,
        'first_name': user.first_name or '',
        'last_name': user.last_name or '',
        'email': user.email or '',
        'phone': phone,
        'role': user_role(user),
    }


def _form_error_message(form) -> str:
    for field, errs in form.errors.items():
        if errs:
            return f'{field}: {errs[0]}' if field != '__all__' else str(errs[0])
    return 'Invalid input.'


def _request_hash(payload: dict) -> str:
    canonical = json.dumps(payload, sort_keys=True, separators=(',', ':'), ensure_ascii=False)
    return hashlib.sha256(canonical.encode('utf-8')).hexdigest()


class AgentAPIView(APIView):
    """Base DRF view enforcing AgentJWTAuthentication and uniform JSON envelopes."""

    authentication_classes = [AgentJWTAuthentication]
    permission_classes = [IsAuthenticated]

    def get_exception_handler(self):
        return agent_exception_handler


# --- 1. Token & Me ---

@require_POST
def agent_token_view(request):
    """Mint a 15-minute HS256 JWT for an already session+CSRF-authenticated user."""
    if not request.user.is_authenticated or not request.user.is_active:
        return JsonResponse(
            {
                'ok': False,
                'error': {
                    'code': 'unauthorized',
                    'message': 'Please sign in to obtain an agent token.',
                },
            },
            status=401,
        )

    rl_key = f'agent_token_rl:user:{request.user.pk}'
    if _is_rate_limited(rl_key, TOKEN_RATE_LIMIT_REQUESTS, TOKEN_RATE_LIMIT_WINDOW_SECONDS):
        return JsonResponse(
            {
                'ok': False,
                'error': {
                    'code': 'rate_limited',
                    'message': 'Too many token requests. Please wait a minute.',
                },
            },
            status=429,
        )

    try:
        token, expires_in = issue_agent_jwt(request.user)
    except RuntimeError as exc:
        return JsonResponse(
            {'ok': False, 'error': {'code': 'not_configured', 'message': str(exc)}},
            status=503,
        )

    return JsonResponse({
        'ok': True,
        'token': token,
        'expires_in': expires_in,
        'user': {
            'id': request.user.pk,
            'name': request.user.display_name,
            'role': user_role(request.user),
        },
    })


def agent_history_view(request):
    """Persistent DB chat history scoped strictly to the session-authenticated user."""
    if not request.user.is_authenticated or not request.user.is_active:
        return JsonResponse(
            {'ok': False, 'error': {'code': 'unauthorized', 'message': 'Please sign in first.'}},
            status=401,
        )

    if request.method == 'GET':
        conv = Conversation.objects.filter(user=request.user).first()
        if conv is None:
            return JsonResponse({'ok': True, 'session_id': '', 'messages': []})
        msgs = list(conv.messages.all().order_by('-created_at', '-id')[:40])
        msgs.reverse()
        serialized = []
        for m in msgs:
            meta = m.pending_action_json if isinstance(m.pending_action_json, dict) else {}
            serialized.append({
                'id': m.id,
                'role': m.role,
                'content': m.content,
                'products': m.products_json if isinstance(m.products_json, list) else [],
                'nav_path': meta.get('nav_path') or None,
                'is_error': bool(meta.get('is_error', False)),
                'created_at': m.created_at.isoformat(),
            })
        return JsonResponse({'ok': True, 'session_id': conv.session_key or '', 'messages': serialized})

    if request.method == 'DELETE':
        Conversation.objects.filter(user=request.user).delete()
        return JsonResponse({'ok': True, 'messages': []})

    if request.method == 'POST':
        try:
            payload = json.loads(request.body.decode('utf-8') or '{}')
        except (UnicodeDecodeError, json.JSONDecodeError):
            return JsonResponse(
                {'ok': False, 'error': {'code': 'invalid_json', 'message': 'Invalid JSON body.'}},
                status=400,
            )
        if not isinstance(payload, dict):
            return JsonResponse(
                {'ok': False, 'error': {'code': 'invalid_json', 'message': 'Expected JSON object.'}},
                status=400,
            )

        role = (payload.get('role') or '').strip().lower()
        if role not in {ChatMessage.ROLE_USER, ChatMessage.ROLE_ASSISTANT}:
            return JsonResponse(
                {'ok': False, 'error': {'code': 'invalid_role', 'message': 'role must be user or assistant.'}},
                status=400,
            )
        content = str(payload.get('content') or '').strip()[:4000]
        if not content:
            return JsonResponse(
                {'ok': False, 'error': {'code': 'empty_content', 'message': 'content cannot be empty.'}},
                status=400,
            )

        raw_products = payload.get('products') or []
        safe_products = []
        if isinstance(raw_products, list):
            for p in raw_products[:6]:
                if not isinstance(p, dict) or 'id' not in p:
                    continue
                img = str(p.get('image') or '').strip()
                if img and not img.startswith(('https://', '/')):
                    img = ''
                safe_products.append({
                    'id': p.get('id'),
                    'name': str(p.get('name') or '')[:120],
                    'price': str(p.get('price') or '')[:20],
                    'stock': int(p.get('stock') or 0) if str(p.get('stock', '')).isdigit() else 0,
                    'image': img[:500],
                    'url': f"/products/{int(p['id'])}/" if str(p['id']).isdigit() else '/shop/',
                })

        nav_path = payload.get('nav_path')
        meta = {}
        if isinstance(nav_path, str) and nav_path.startswith('/') and not nav_path.startswith('//'):
            meta['nav_path'] = nav_path[:200]
        if payload.get('is_error') is True:
            meta['is_error'] = True

        session_id = str(payload.get('session_id') or '').strip()[:64]
        conv = Conversation.objects.filter(user=request.user).first()
        if conv is None:
            conv = Conversation.objects.create(
                user=request.user,
                session_key=session_id,
                title=content[:80] if role == ChatMessage.ROLE_USER else 'Shopping Chat',
            )
        else:
            update_fields = ['updated_at']
            if session_id and conv.session_key != session_id:
                conv.session_key = session_id
                update_fields.append('session_key')
            if conv.title in {'Shopping Chat', ''} and role == ChatMessage.ROLE_USER:
                conv.title = content[:80]
                update_fields.append('title')
            conv.save(update_fields=update_fields)

        msg = ChatMessage.objects.create(
            conversation=conv,
            role=role,
            content=content,
            products_json=safe_products,
            pending_action_json=meta or None,
        )
        return JsonResponse({'ok': True, 'id': msg.id}, status=201)

    return JsonResponse(
        {'ok': False, 'error': {'code': 'method_not_allowed', 'message': 'Method not allowed.'}},
        status=405,
    )


class AgentMeAPI(AgentAPIView):
    def get(self, request):
        user = request.user
        return Response({
            'ok': True,
            'user': {
                'id': user.pk,
                'name': user.display_name,
                'email': user.email or '',
                'role': user_role(user),
            },
        })


# --- 2. Cart ---

class AgentCartAPI(AgentAPIView):
    def get(self, request):
        return Response({'ok': True, 'cart': _serialize_cart(request)})

    def delete(self, request):
        clear_cart_entries(request)
        return Response({'ok': True, 'cart': _serialize_cart(request)})


class AgentCartItemsAPI(AgentAPIView):
    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        product_id = data.get('product_id')
        quantity = data.get('quantity', 1)

        if not _is_strict_int(product_id) or product_id < 1:
            return agent_error('invalid_product_id', 'product_id must be a positive integer.', status=400)
        if not _is_strict_int(quantity) or quantity < 1:
            return agent_error('invalid_quantity', 'quantity must be an integer of 1 or more.', status=400)

        product = Product.objects.filter(pk=product_id).first()
        if product is None:
            return agent_error('product_not_found', 'Product not found.', status=404)
        if not product.available:
            return agent_error('product_unavailable', f'{product.name} is currently unavailable.', status=400)
        if product.stock <= 0:
            return agent_error('out_of_stock', f'{product.name} is currently out of stock.', status=400, available=0)

        existing = CartItem.objects.filter(user=request.user, product=product).first()
        current_qty = existing.quantity if existing else 0
        if current_qty + quantity > product.stock:
            return agent_error(
                'quantity_exceeds_stock',
                f'Only {product.stock} unit(s) of {product.name} available in stock.',
                status=400,
                available=product.stock,
            )

        ok, msg, status_code = add_product_to_cart(request, product.id, quantity=quantity)
        if not ok:
            return agent_error('cart_update_failed', msg, status=status_code)
        return Response({'ok': True, 'cart': _serialize_cart(request)}, status=201)


class AgentCartItemDetailAPI(AgentAPIView):
    def patch(self, request, item_id):
        data = request.data if isinstance(request.data, dict) else {}
        cart_item = (
            CartItem.objects.select_related('product')
            .filter(pk=item_id, user=request.user)
            .first()
        )
        if cart_item is None:
            return agent_error('not_found', 'Cart item not found.', status=404)

        action = data.get('action')
        has_qty = 'quantity' in data and data.get('quantity') is not None
        if action and has_qty:
            return agent_error('invalid_request', 'Send either quantity or action, not both.', status=400)

        product = cart_item.product
        if not product.available:
            return agent_error('product_unavailable', f'{product.name} is currently unavailable.', status=400)
        if product.stock <= 0:
            return agent_error('out_of_stock', f'{product.name} is currently out of stock.', status=400, available=0)

        if has_qty:
            raw_qty = data.get('quantity')
            if not _is_strict_int(raw_qty) or raw_qty < 1:
                return agent_error(
                    'invalid_quantity',
                    'quantity must be an integer of 1 or more. Use DELETE to remove an item.',
                    status=400,
                )
            target_qty = raw_qty
            clean_action = ''
        elif action in {'increment', 'decrement'}:
            clean_action = action
            target_qty = cart_item.quantity + (1 if action == 'increment' else -1)
            if target_qty < 1:
                return agent_error(
                    'invalid_quantity',
                    'Quantity cannot drop below 1. Use DELETE to remove this item.',
                    status=400,
                )
        else:
            return agent_error(
                'invalid_request',
                'Provide quantity (>= 1) or action ("increment" or "decrement").',
                status=400,
            )

        if target_qty > product.stock:
            return agent_error(
                'quantity_exceeds_stock',
                f'Only {product.stock} unit(s) of {product.name} available in stock.',
                status=400,
                available=product.stock,
            )

        ok, msg, status_code = update_cart_entry(
            request,
            cart_item.id,
            action=clean_action,
            raw_quantity=target_qty if not clean_action else None,
        )
        if not ok:
            return agent_error('cart_update_failed', msg, status=status_code)
        return Response({'ok': True, 'cart': _serialize_cart(request)})

    def delete(self, request, item_id):
        try:
            remove_cart_entry(request, item_id)
        except Http404:
            return agent_error('not_found', 'Cart item not found.', status=404)
        return Response({'ok': True, 'cart': _serialize_cart(request)})


# --- 3. Addresses & Profile ---

def _address_form_data(raw: dict, existing: Address | None = None) -> dict:
    def _pick(new_keys, fallback):
        for key in new_keys:
            if key in raw and raw[key] is not None:
                return raw[key]
        return fallback

    return {
        'label': _pick(('label',), existing.label if existing else Address.LABEL_HOME),
        'full_name': _pick(('full_name',), existing.full_name if existing else ''),
        'phone': _pick(('phone',), existing.phone if existing else ''),
        'address_line1': _pick(('line1', 'address_line1'), existing.address_line1 if existing else ''),
        'address_line2': _pick(('line2', 'address_line2'), existing.address_line2 if existing else ''),
        'city': _pick(('city',), existing.city if existing else ''),
        'state': _pick(('state',), existing.state if existing else ''),
        'pincode': _pick(('pincode',), existing.pincode if existing else ''),
        'is_default': _pick(('is_default',), existing.is_default if existing else False),
    }


class AgentAddressesAPI(AgentAPIView):
    def get(self, request):
        addresses = Address.objects.filter(user=request.user)
        return Response({'ok': True, 'addresses': [_serialize_address(a) for a in addresses]})

    def post(self, request):
        raw = request.data if isinstance(request.data, dict) else {}
        form = AddressForm(_address_form_data(raw))
        if not form.is_valid():
            return agent_error('invalid_address', _form_error_message(form), status=400)
        address = form.save(commit=False)
        address.user = request.user
        address.save()
        return Response({'ok': True, 'address': _serialize_address(address)}, status=201)


class AgentAddressDetailAPI(AgentAPIView):
    def patch(self, request, address_id):
        address = Address.objects.filter(pk=address_id, user=request.user).first()
        if address is None:
            return agent_error('not_found', 'Address not found.', status=404)
        raw = request.data if isinstance(request.data, dict) else {}
        form = AddressForm(_address_form_data(raw, existing=address), instance=address)
        if not form.is_valid():
            return agent_error('invalid_address', _form_error_message(form), status=400)
        updated = form.save(commit=False)
        updated.user = request.user
        updated.save()
        return Response({'ok': True, 'address': _serialize_address(updated)})


class AgentProfileAPI(AgentAPIView):
    ALLOWED_FIELDS = {'first_name', 'last_name', 'phone'}
    BLOCKED_FIELDS = {'email', 'password', 'username', 'is_staff', 'is_superuser', 'is_active'}

    def get(self, request):
        return Response({'ok': True, 'profile': _serialize_profile(request.user)})

    def patch(self, request):
        raw = request.data if isinstance(request.data, dict) else {}
        blocked = sorted(k for k in raw if k in self.BLOCKED_FIELDS)
        if blocked:
            return agent_error(
                'field_not_allowed',
                f'These fields cannot be updated via the assistant: {", ".join(blocked)}.',
                status=400,
            )
        unknown = sorted(k for k in raw if k not in self.ALLOWED_FIELDS)
        if unknown:
            return agent_error(
                'invalid_field',
                f'Unsupported profile field(s): {", ".join(unknown)}. Allowed: first_name, last_name, phone.',
                status=400,
            )

        user = request.user
        update_fields = []

        if 'first_name' in raw:
            val = ' '.join(str(raw['first_name'] or '').split())
            if len(val) > 150:
                return agent_error('invalid_first_name', 'first_name must be 150 characters or fewer.', status=400)
            user.first_name = val
            update_fields.append('first_name')

        if 'last_name' in raw:
            val = ' '.join(str(raw['last_name'] or '').split())
            if len(val) > 150:
                return agent_error('invalid_last_name', 'last_name must be 150 characters or fewer.', status=400)
            user.last_name = val
            update_fields.append('last_name')

        if 'first_name' in raw or 'last_name' in raw:
            combined = ' '.join(p for p in [user.first_name, user.last_name] if p).strip()
            if combined:
                user.full_name = combined[:150]
                update_fields.append('full_name')

        if 'phone' in raw:
            phone = ' '.join(str(raw['phone'] or '').split())
            if phone:
                digits = re.sub(r'\D', '', phone)
                if not PHONE_RE.match(phone) or not (7 <= len(digits) <= 15):
                    return agent_error('invalid_phone', 'Enter a valid phone number (7 to 15 digits).', status=400)
            user.phone = phone or None
            update_fields.append('phone')
            UserProfile.objects.update_or_create(user=user, defaults={'phone': phone})

        if update_fields:
            user.save(update_fields=update_fields)

        return Response({'ok': True, 'profile': _serialize_profile(user)})


# --- 4. Checkout Preview ---

class AgentCheckoutPreviewAPI(AgentAPIView):
    def post(self, request):
        data = request.data if isinstance(request.data, dict) else {}
        payment_method = (data.get('payment_method') or Order.PAYMENT_COD).strip().lower()
        if payment_method not in {Order.PAYMENT_COD, Order.PAYMENT_ONLINE}:
            return agent_error('invalid_payment_method', 'payment_method must be "cod" or "online".', status=400)

        address_id = data.get('address_id')
        shipping_raw = data.get('shipping')
        if address_id is not None and shipping_raw is not None:
            return agent_error('invalid_address', 'Send either address_id or shipping, not both.', status=400)

        shipping_data = None
        if address_id is not None:
            if not _is_strict_int(address_id):
                return agent_error('invalid_address', 'address_id must be an integer.', status=400)
            addr = Address.objects.filter(pk=address_id, user=request.user).first()
            if addr is None:
                return agent_error('invalid_address', 'Selected address was not found.', status=404)
            shipping_data = shipping_payload_from_address(addr)
        elif shipping_raw is not None:
            try:
                shipping_data = _normalize_shipping_input(shipping_raw)
            except OrderValidationError as exc:
                return agent_error('invalid_address', str(exc), status=400)

        cart = _serialize_cart(request)
        warnings = []

        raw_cart_items = list(
            CartItem.objects.filter(user=request.user).select_related('product')
        )
        for ci in raw_cart_items:
            if not ci.product.available:
                warnings.append(f'{ci.product.name} is no longer available and is excluded.')
            elif ci.product.stock <= 0:
                warnings.append(f'{ci.product.name} is currently out of stock and is excluded.')
            elif ci.quantity > ci.product.stock:
                warnings.append(
                    f'Only {ci.product.stock} unit(s) of {ci.product.name} are available (cart has {ci.quantity}).'
                )

        try:
            validate_payment_method_limit(payment_method, Decimal(cart['final_amount']))
        except OrderValidationError as exc:
            warnings.append(str(exc))

        eta_payload = None
        if shipping_data is not None:
            eta = estimate_delivery_eta(
                pincode=shipping_data['shipping_pincode'],
                state=shipping_data['shipping_state'],
                total_items=max(1, cart['cart_count']),
                payment_method=payment_method,
            )
            eta_payload = {k: v for k, v in eta.items() if k != 'date_to'}

        return Response({
            'ok': True,
            'payment_method': payment_method,
            'cart': cart,
            'shipping': _serialize_shipping_dict(shipping_data) if shipping_data else None,
            'eta': eta_payload,
            'warnings': warnings,
        })


# --- 5. Orders ---

class AgentOrdersAPI(AgentAPIView):
    def get(self, request):
        status_filter = (request.GET.get('status') or 'all').strip().lower()
        raw_limit = (request.GET.get('limit') or '10').strip()
        try:
            limit = max(1, min(int(raw_limit), 50))
        except ValueError:
            limit = 10

        qs = (
            Order.objects.filter(user=request.user)
            .prefetch_related('items__product')
            .order_by('-created_at', '-id')
        )
        if status_filter == 'active':
            qs = qs.filter(status__in=[Order.STATUS_PENDING, Order.STATUS_CONFIRMED, Order.STATUS_SHIPPED])
        elif status_filter == 'delivered':
            qs = qs.filter(status__in=[Order.STATUS_DELIVERED, Order.STATUS_COMPLETED])
        elif status_filter == 'cancelled':
            qs = qs.filter(status=Order.STATUS_CANCELLED)
        elif status_filter != 'all':
            return agent_error(
                'invalid_status',
                'status must be one of: all, active, delivered, cancelled.',
                status=400,
            )

        orders = [_serialize_order(o) for o in qs[:limit]]
        return Response({'ok': True, 'count': len(orders), 'orders': orders})

    def post(self, request):
        idem_key = (request.META.get('HTTP_IDEMPOTENCY_KEY') or '').strip()
        if not idem_key:
            return agent_error(
                'missing_idempotency_key',
                'Idempotency-Key header (16 to 64 characters) is required.',
                status=400,
            )
        if not (16 <= len(idem_key) <= 64):
            return agent_error(
                'invalid_idempotency_key',
                'Idempotency-Key must be between 16 and 64 characters.',
                status=400,
            )

        data = request.data if isinstance(request.data, dict) else {}
        if any(
            str(k).lower().startswith(CARD_FIELD_PREFIX) or str(k).lower().startswith('cardholder')
            for k in data
        ):
            return agent_error(
                'card_data_not_allowed',
                'Card details are never accepted on /api/agent/orders/. Use Razorpay checkout for online payments.',
                status=400,
            )

        if data.get('confirmed') is not True:
            return agent_error(
                'confirmation_required',
                'confirmed must be true to place an order.',
                status=400,
            )

        payment_method = (data.get('payment_method') or '').strip().lower()
        if payment_method not in {Order.PAYMENT_COD, Order.PAYMENT_ONLINE}:
            return agent_error('invalid_payment_method', 'payment_method must be "cod" or "online".', status=400)
        if payment_method == Order.PAYMENT_ONLINE:
            return agent_error(
                'online_payment_requires_checkout',
                'Online payment cannot be finalized in chat without completing payment. Please complete payment securely on /checkout/.',
                status=409,
                checkout_url='/checkout/',
            )

        address_id = data.get('address_id')
        shipping_raw = data.get('shipping')
        if (address_id is None and shipping_raw is None) or (address_id is not None and shipping_raw is not None):
            return agent_error(
                'invalid_address',
                'Provide either address_id or shipping object, not both.',
                status=400,
            )

        save_address = bool(data.get('save_address', False))
        address_label = (data.get('address_label') or Address.LABEL_HOME).strip().lower()
        order_notes = (data.get('order_notes') or '').strip()

        if address_id is not None:
            if not _is_strict_int(address_id):
                return agent_error('invalid_address', 'address_id must be an integer.', status=400)
            addr = Address.objects.filter(pk=address_id, user=request.user).first()
            if addr is None:
                return agent_error('invalid_address', 'Selected address was not found.', status=404)
            shipping_data = shipping_payload_from_address(addr)
            save_address = False
            address_label = addr.label
        else:
            try:
                shipping_data = _normalize_shipping_input(shipping_raw)
            except OrderValidationError as exc:
                return agent_error('invalid_address', str(exc), status=400)

        req_hash = _request_hash({
            'payment_method': payment_method,
            'shipping': _serialize_shipping_dict(shipping_data),
            'save_address': save_address,
            'address_label': address_label,
            'order_notes': order_notes,
            'confirmed': True,
        })

        cutoff = timezone.now() - timedelta(hours=IDEMPOTENCY_TTL_HOURS)
        try:
            with transaction.atomic():
                # Prune expired keys for this user first
                AgentIdempotencyKey.objects.filter(user=request.user, created_at__lt=cutoff).delete()

                existing_key = (
                    AgentIdempotencyKey.objects.select_for_update()
                    .filter(user=request.user, key=idem_key)
                    .first()
                )
                if existing_key is not None:
                    if existing_key.request_hash != req_hash:
                        return agent_error(
                            'idempotency_conflict',
                            'This Idempotency-Key was already used with a different request body.',
                            status=409,
                        )
                    replayed_body = dict(existing_key.response_json)
                    replayed_body['replayed'] = True
                    return Response(replayed_body, status=200)

                cart_items = list(
                    CartItem.objects.select_for_update()
                    .filter(user=request.user)
                    .order_by('id')
                )
                if not cart_items:
                    return agent_error('cart_empty', 'Your cart is empty.', status=400)

                product_ids = [ci.product_id for ci in cart_items]
                locked_products = {
                    p.pk: p
                    for p in Product.objects.select_for_update().filter(pk__in=product_ids)
                }

                affected = []
                total_amount = Decimal('0.00')
                for ci in cart_items:
                    product = locked_products.get(ci.product_id)
                    if product is None or not product.available:
                        affected.append({
                            'product_id': ci.product_id,
                            'name': product.name if product else 'Product',
                            'requested': ci.quantity,
                            'available': 0,
                            'reason': 'unavailable',
                        })
                    elif product.stock < ci.quantity:
                        affected.append({
                            'product_id': product.id,
                            'name': product.name,
                            'requested': ci.quantity,
                            'available': product.stock,
                            'reason': 'insufficient_stock',
                        })
                    else:
                        total_amount += product.price * ci.quantity

                if affected:
                    return agent_error(
                        'stock_changed',
                        'One or more items changed availability or stock. No order was created.',
                        status=409,
                        items=affected,
                    )

                try:
                    validate_payment_method_limit(payment_method, total_amount)
                except OrderValidationError as exc:
                    return agent_error('order_limit_exceeded', str(exc), status=400)

                order = create_cod_order_from_cart(
                    user=request.user,
                    shipping_data=shipping_data,
                    order_notes=order_notes,
                    save_address=save_address,
                    address_label=address_label,
                    payment_method=payment_method,
                )
                order = Order.objects.prefetch_related('items__product').get(pk=order.pk)
                response_payload = {'ok': True, 'order': _serialize_order(order)}
                AgentIdempotencyKey.objects.create(
                    user=request.user,
                    key=idem_key,
                    request_hash=req_hash,
                    response_json=response_payload,
                    order=order,
                )
        except IntegrityError:
            existing_key = AgentIdempotencyKey.objects.filter(user=request.user, key=idem_key).first()
            if existing_key is not None and existing_key.request_hash == req_hash:
                replayed_body = dict(existing_key.response_json)
                replayed_body['replayed'] = True
                return Response(replayed_body, status=200)
            return agent_error(
                'idempotency_conflict',
                'This Idempotency-Key was already used with a different request body.',
                status=409,
            )
        except OrderValidationError as exc:
            return agent_error('order_validation_failed', str(exc), status=400)

        return Response(response_payload, status=201)


class AgentOrderDetailAPI(AgentAPIView):
    def get(self, request, order_id):
        order = (
            Order.objects.filter(pk=order_id, user=request.user)
            .prefetch_related('items__product')
            .first()
        )
        if order is None:
            return agent_error('not_found', 'Order not found.', status=404)
        return Response({'ok': True, 'order': _serialize_order(order, include_tracking=True)})


class AgentOrderCancelAPI(AgentAPIView):
    def post(self, request, order_id):
        data = request.data if isinstance(request.data, dict) else {}
        if data.get('confirmed') is not True:
            return agent_error(
                'confirmation_required',
                'confirmed must be true to cancel an order.',
                status=400,
            )

        order = (
            Order.objects.filter(pk=order_id, user=request.user)
            .prefetch_related('items__product')
            .first()
        )
        if order is None:
            return agent_error('not_found', 'Order not found.', status=404)

        if not order.can_cancel:
            return agent_error(
                'order_not_cancellable',
                'Only pending or confirmed orders can be cancelled.',
                status=409,
                current_status=order.status,
            )

        try:
            cancelled = cancel_customer_order(order)
            reason = ' '.join(str(data.get('reason') or '').split())[:200]
            if reason:
                note_line = f'Cancelled via assistant: {reason}'
                cancelled.order_notes = (
                    f'{cancelled.order_notes}\n{note_line}' if cancelled.order_notes else note_line
                )
                cancelled.save(update_fields=['order_notes', 'updated_at'])
        except OrderValidationError as exc:
            return agent_error('order_not_cancellable', str(exc), status=409, current_status=order.status)

        cancelled = Order.objects.prefetch_related('items__product').get(pk=cancelled.pk)
        return Response({'ok': True, 'order': _serialize_order(cancelled)})
