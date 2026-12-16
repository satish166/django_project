from decimal import Decimal
from django.db import transaction
from django.db.models import Count, Q, Sum
from django.http import Http404
from django.shortcuts import get_object_or_404
from django.utils.text import slugify

from ..models import CartItem, Category, Order, OrderItem, Product, WishlistItem

SESSION_CART_KEY = 'guest_cart'
SESSION_WISHLIST_KEY = 'guest_wishlist'


def get_or_create_category(name, slug=None):
    """Return a Category matched by slug or case-insensitive name, creating it if needed."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Category name cannot be empty.")

    resolved_slug = slugify(slug or clean_name)
    category = Category.objects.filter(slug=resolved_slug).first()
    if category is None:
        category = Category.objects.filter(name__iexact=clean_name).first()

    if category is not None:
        return category, False

    return Category.objects.create(name=clean_name, slug=resolved_slug), True


def create_or_update_product(
    *,
    name,
    category_name,
    price,
    description,
    stock=0,
    image=None,
    available=None,
):
    """Create or update a local catalog Product under the given category."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Product name cannot be empty.")

    parsed_price = Decimal(str(price))
    if parsed_price < 0:
        raise ValueError("Product price cannot be negative.")
    if stock < 0:
        raise ValueError("Product stock cannot be negative.")

    category, _ = get_or_create_category(category_name)
    is_available = True if available is None else bool(available)

    product, _ = Product.objects.update_or_create(
        name=clean_name,
        defaults={
            "category": category,
            "price": parsed_price,
            "description": description.strip(),
            "image": image,
            "stock": stock,
            "available": is_available,
        },
    )
    return product


def import_local_products(items):
    """Create or update multiple local Product records from an iterable of dicts."""
    imported = []
    for item in items:
        product = create_or_update_product(
            name=item["name"],
            category_name=item["category"],
            price=item["price"],
            description=item.get("description", ""),
            stock=item.get("stock", 0),
            image=item.get("image"),
            available=item.get("available"),
        )
        imported.append(product)
    return imported


def _parse_positive_int(raw_value, default=1):
    """Parse a positive integer, returning default on invalid or non-positive input."""
    try:
        parsed = int(raw_value)
    except (TypeError, ValueError):
        return default
    return parsed if parsed > 0 else default


def _cart_entry(item_id, product, quantity):
    """Build a normalized cart row dictionary shared by DB and session carts."""
    line_total = product.price * quantity
    return {
        'item_id': item_id,
        'product': product,
        'quantity': quantity,
        'line_total': line_total,
        'is_low_stock': 0 < product.stock <= 5,
    }


def _get_session_cart_map(request):
    if request is None or not hasattr(request, 'session'):
        return {}
    raw = request.session.get(SESSION_CART_KEY)
    if not isinstance(raw, dict):
        return {}
    cleaned = {}
    for raw_pid, raw_qty in raw.items():
        try:
            pid = int(raw_pid)
            qty = int(raw_qty)
        except (TypeError, ValueError):
            continue
        if pid > 0 and qty > 0:
            cleaned[str(pid)] = qty
    return cleaned


def _save_session_cart_map(request, cart_map):
    if cart_map:
        request.session[SESSION_CART_KEY] = cart_map
    else:
        request.session.pop(SESSION_CART_KEY, None)
    request.session.modified = True


def get_cart_summary(request):
    """Return active cart items, item count, and subtotal for the user or guest session."""
    items = []
    user = getattr(request, 'user', None)

    if user is not None and user.is_authenticated:
        qs = (
            CartItem.objects.filter(user=user, product__available=True, product__stock__gt=0)
            .select_related('product', 'product__category')
            .order_by('-added_at', 'id')
        )
        for cart_item in qs:
            effective_qty = min(cart_item.quantity, cart_item.product.stock)
            if effective_qty > 0:
                items.append(_cart_entry(cart_item.id, cart_item.product, effective_qty))
    else:
        session_map = _get_session_cart_map(request)
        if session_map:
            product_ids = [int(pid) for pid in session_map]
            products_by_id = {
                p.id: p
                for p in Product.objects.filter(
                    id__in=product_ids,
                    available=True,
                    stock__gt=0,
                ).select_related('category')
            }
            for pid_str, qty in session_map.items():
                product = products_by_id.get(int(pid_str))
                if product is not None:
                    effective_qty = min(qty, product.stock)
                    if effective_qty > 0:
                        items.append(_cart_entry(product.id, product, effective_qty))

    total_qty = sum(entry['quantity'] for entry in items)
    subtotal = sum((entry['line_total'] for entry in items), Decimal('0.00'))
    return {
        'cart_items': items,
        'cart_count': total_qty,
        'cart_subtotal': subtotal,
    }


def get_store_categories():
    """Return all categories ordered by id with active available product counts."""
    return Category.objects.annotate(
        active_product_count=Count('products', filter=Q(products__available=True))
    ).order_by('id')


def get_store_header_context(request, header_categories=None):
    """Return DB categories, search suggestions, and active cart summary for the store header."""
    categories = header_categories if header_categories is not None else get_store_categories()
    context = {'header_categories': categories}
    context.update(get_cart_summary(request))
    context.update(get_wishlist_summary(request))

    popular_products = list(
        Product.objects.filter(available=True)
        .select_related('category')
        .order_by('-stock', 'id')[:3]
    )
    trending_searches = [
        row['product__name']
        for row in (
            OrderItem.objects
            .filter(order__status=Order.STATUS_COMPLETED, product__available=True)
            .values('product__name')
            .annotate(total_sold=Sum('quantity'))
            .order_by('-total_sold', 'product__id')[:4]
        )
    ]
    if not trending_searches:
        trending_searches = [p.name for p in popular_products]

    recent_searches = []
    if request is not None and hasattr(request, 'session'):
        raw_recent = request.session.get('recent_searches', [])
        if isinstance(raw_recent, list):
            recent_searches = [str(term) for term in raw_recent[:4] if str(term).strip()]

    context.update({
        'popular_products': popular_products,
        'trending_searches': trending_searches,
        'recent_searches': recent_searches,
    })
    return context


def merge_session_cart_into_user(request, user):
    """Merge any guest session cart items into the authenticated user's CartItem table."""
    if request is None or user is None or not user.is_authenticated:
        return
    session_map = _get_session_cart_map(request)
    if not session_map:
        return

    product_ids = [int(pid) for pid in session_map]
    products_by_id = {
        p.id: p
        for p in Product.objects.filter(id__in=product_ids, available=True, stock__gt=0)
    }

    with transaction.atomic():
        for pid_str, qty in session_map.items():
            product = products_by_id.get(int(pid_str))
            if product is None:
                continue
            existing = (
                CartItem.objects.select_for_update()
                .filter(user=user, product=product)
                .first()
            )
            current_qty = existing.quantity if existing else 0
            merged_qty = min(current_qty + qty, product.stock)
            if merged_qty <= 0:
                continue
            if existing is None:
                CartItem.objects.create(user=user, product=product, quantity=merged_qty)
            elif existing.quantity != merged_qty:
                existing.quantity = merged_qty
                existing.save(update_fields=['quantity'])

    _save_session_cart_map(request, {})


def add_product_to_cart(request, product_id, quantity=1):
    """Add quantity of product to the authenticated or guest cart. Returns (ok, message, status)."""
    product = get_object_or_404(Product, pk=product_id, available=True)
    clean_qty = _parse_positive_int(quantity, default=1)

    if product.stock <= 0:
        return False, f'{product.name} is currently out of stock.', 400

    if request.user.is_authenticated:
        with transaction.atomic():
            cart_item = (
                CartItem.objects.select_for_update()
                .filter(user=request.user, product=product)
                .first()
            )
            current_qty = cart_item.quantity if cart_item else 0
            if current_qty >= product.stock:
                return (
                    False,
                    f'Only {product.stock} unit(s) of {product.name} available in stock.',
                    400,
                )
            new_qty = min(current_qty + clean_qty, product.stock)
            if cart_item is None:
                CartItem.objects.create(user=request.user, product=product, quantity=new_qty)
            else:
                cart_item.quantity = new_qty
                cart_item.save(update_fields=['quantity'])
        return True, f'Added {product.name} to your cart.', 200

    session_map = _get_session_cart_map(request)
    key = str(product.id)
    current_qty = session_map.get(key, 0)
    if current_qty >= product.stock:
        return False, f'Only {product.stock} unit(s) of {product.name} available in stock.', 400

    session_map[key] = min(current_qty + clean_qty, product.stock)
    _save_session_cart_map(request, session_map)
    return True, f'Added {product.name} to your cart.', 200


def _resolve_target_quantity(current_qty, action='', raw_quantity=None):
    clean_action = (action or '').strip()
    if clean_action == 'increment':
        return current_qty + 1
    if clean_action == 'decrement':
        return current_qty - 1
    try:
        return int(raw_quantity)
    except (TypeError, ValueError):
        return current_qty


def update_cart_entry(request, item_id, action='', raw_quantity=None):
    """Update quantity or remove a cart item for either authenticated or guest carts."""
    if request.user.is_authenticated:
        cart_item = get_object_or_404(
            CartItem.objects.select_related('product'),
            pk=item_id,
            user=request.user,
        )
        product = cart_item.product
        new_qty = _resolve_target_quantity(cart_item.quantity, action, raw_quantity)

        if new_qty <= 0:
            cart_item.delete()
            return True, f'Removed {product.name} from your cart.', 200
        if not product.available or product.stock <= 0:
            cart_item.delete()
            return False, f'{product.name} is out of stock and was removed.', 400
        if new_qty > product.stock:
            cart_item.quantity = product.stock
            cart_item.save(update_fields=['quantity'])
            return False, f'Only {product.stock} unit(s) of {product.name} available.', 400

        cart_item.quantity = new_qty
        cart_item.save(update_fields=['quantity'])
        return True, f'Updated {product.name} quantity to {new_qty}.', 200

    session_map = _get_session_cart_map(request)
    key = str(item_id)
    if key not in session_map:
        raise Http404('Cart item not found.')

    product = get_object_or_404(Product, pk=item_id)
    new_qty = _resolve_target_quantity(session_map[key], action, raw_quantity)

    if new_qty <= 0:
        session_map.pop(key, None)
        _save_session_cart_map(request, session_map)
        return True, f'Removed {product.name} from your cart.', 200
    if not product.available or product.stock <= 0:
        session_map.pop(key, None)
        _save_session_cart_map(request, session_map)
        return False, f'{product.name} is out of stock and was removed.', 400
    if new_qty > product.stock:
        session_map[key] = product.stock
        _save_session_cart_map(request, session_map)
        return False, f'Only {product.stock} unit(s) of {product.name} available.', 400

    session_map[key] = new_qty
    _save_session_cart_map(request, session_map)
    return True, f'Updated {product.name} quantity to {new_qty}.', 200


def remove_cart_entry(request, item_id):
    """Remove a single item from either the authenticated or guest cart."""
    if request.user.is_authenticated:
        cart_item = get_object_or_404(
            CartItem.objects.select_related('product'),
            pk=item_id,
            user=request.user,
        )
        name = cart_item.product.name
        cart_item.delete()
        return f'Removed {name} from your cart.'

    session_map = _get_session_cart_map(request)
    key = str(item_id)
    if key not in session_map:
        raise Http404('Cart item not found.')
    product = Product.objects.filter(pk=item_id).first()
    name = product.name if product else 'item'
    session_map.pop(key, None)
    _save_session_cart_map(request, session_map)
    return f'Removed {name} from your cart.'


def clear_cart_entries(request):
    """Delete all cart entries for the active user or guest session."""
    if request.user.is_authenticated:
        CartItem.objects.filter(user=request.user).delete()
    else:
        _save_session_cart_map(request, {})
    return 'Cleared all items from your cart.'


def _get_session_wishlist_ids(request):
    if request is None or not hasattr(request, 'session'):
        return []
    raw = request.session.get(SESSION_WISHLIST_KEY)
    if not isinstance(raw, list):
        return []
    seen = set()
    cleaned = []
    for raw_pid in raw:
        try:
            pid = int(raw_pid)
        except (TypeError, ValueError):
            continue
        if pid > 0 and pid not in seen:
            seen.add(pid)
            cleaned.append(pid)
    return cleaned


def _save_session_wishlist_ids(request, product_ids):
    if request is None or not hasattr(request, 'session'):
        return
    if product_ids:
        request.session[SESSION_WISHLIST_KEY] = product_ids
    else:
        request.session.pop(SESSION_WISHLIST_KEY, None)
    request.session.modified = True


def get_wishlist_summary(request):
    """Return active saved wishlist products, IDs, and count for the user or guest session."""
    products = []
    user = getattr(request, 'user', None)

    if user is not None and user.is_authenticated:
        qs = (
            WishlistItem.objects.filter(user=user, product__available=True)
            .select_related('product', 'product__category')
            .order_by('-added_at', '-id')
        )
        products = [entry.product for entry in qs]
    else:
        session_ids = _get_session_wishlist_ids(request)
        if session_ids:
            products_by_id = {
                p.id: p
                for p in Product.objects.filter(
                    id__in=session_ids,
                    available=True,
                ).select_related('category')
            }
            products = [products_by_id[pid] for pid in session_ids if pid in products_by_id]

    return {
        'wishlist_items': products,
        'wishlist_product_ids': {p.id for p in products},
        'wishlist_count': len(products),
    }


def merge_session_wishlist_into_user(request, user):
    """Merge guest session wishlist items into the authenticated user's WishlistItem table."""
    if request is None or user is None or not user.is_authenticated:
        return
    session_ids = _get_session_wishlist_ids(request)
    if not session_ids:
        return

    products_by_id = {
        p.id: p
        for p in Product.objects.filter(id__in=session_ids, available=True)
    }
    with transaction.atomic():
        for pid in reversed(session_ids):
            product = products_by_id.get(pid)
            if product is not None:
                WishlistItem.objects.get_or_create(user=user, product=product)

    _save_session_wishlist_ids(request, [])


def toggle_wishlist_entry(request, product_id):
    """Add or remove a product from the user's or guest's wishlist and return (added, message, status)."""
    product = get_object_or_404(Product, pk=product_id, available=True)

    if request.user.is_authenticated:
        deleted_count, _ = WishlistItem.objects.filter(
            user=request.user,
            product=product,
        ).delete()
        if deleted_count:
            return False, f'Removed {product.name} from your wishlist.', 200
        WishlistItem.objects.create(user=request.user, product=product)
        return True, f'Saved {product.name} to your wishlist.', 200

    session_ids = _get_session_wishlist_ids(request)
    if product.id in session_ids:
        session_ids = [pid for pid in session_ids if pid != product.id]
        _save_session_wishlist_ids(request, session_ids)
        return False, f'Removed {product.name} from your wishlist.', 200

    session_ids = [product.id, *session_ids]
    _save_session_wishlist_ids(request, session_ids)
    return True, f'Saved {product.name} to your wishlist.', 200


def clear_wishlist_entries(request):
    """Remove all wishlist entries for the active user or guest session."""
    if request.user.is_authenticated:
        WishlistItem.objects.filter(user=request.user).delete()
    else:
        _save_session_wishlist_ids(request, [])
    return 'Cleared all items from your wishlist.'
