import base64
from decimal import Decimal, InvalidOperation
from io import BytesIO
import logging
from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, Sum, Case, When, IntegerField
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from rest_framework import generics, permissions
from .models import Category, Order, Product, OrderItem
from .serializers import CategorySerializer, ProductSerializer
from .services import (
    add_product_to_cart,
    clear_cart_entries,
    clear_wishlist_entries,
    generate_rules,
    get_cart_summary,
    get_frequent_itemsets,
    get_recommended_products_for_products,
    get_store_categories,
    get_store_header_context,
    get_transactions,
    get_wishlist_summary,
    remove_cart_entry,
    toggle_wishlist_entry,
    update_cart_entry,
)

from PIL import Image, UnidentifiedImageError

logger = logging.getLogger(__name__)



PLP_PAGE_SIZE = 12


class IsAdminUserOrReadOnly(permissions.BasePermission):
    """Allow public read-only access while restricting writes to active staff/admin users."""

    def has_permission(self, request, view):
        if request.method in permissions.SAFE_METHODS:
            return True
        return bool(
            request.user
            and request.user.is_authenticated
            and request.user.is_active
            and request.user.is_staff
        )


# Get all products and create product (writes require admin)
class ProductListAPI(generics.ListCreateAPIView):
    queryset = Product.objects.select_related('category').all()
    serializer_class = ProductSerializer
    permission_classes = [IsAdminUserOrReadOnly]


# Get single product, update and delete (writes require admin)
class ProductDetailAPI(generics.RetrieveUpdateDestroyAPIView):
    queryset = Product.objects.select_related('category').all()
    serializer_class = ProductSerializer
    permission_classes = [IsAdminUserOrReadOnly]


# Get all categories and create category (writes require admin)
class CategoryListCreateAPI(generics.ListCreateAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer
    permission_classes = [IsAdminUserOrReadOnly]


def _parse_non_negative_decimal(raw_value):
    """Parse a non-negative Decimal from a query string, returning None if invalid."""
    if raw_value is None:
        return None
    cleaned = raw_value.strip()
    if not cleaned:
        return None
    try:
        value = Decimal(cleaned)
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0:
        return None
    return value


def _detect_price_preset(min_price, max_price):
    """Map numeric price bounds to a non-overlapping preset identifier."""
    if min_price is None and max_price is None:
        return 'any'
    if (min_price is None or min_price == Decimal('0')) and max_price == Decimal('499.99'):
        return 'under_500'
    if min_price == Decimal('500') and max_price == Decimal('999.99'):
        return '500_999'
    if min_price == Decimal('1000') and max_price is None:
        return '1000_plus'
    return 'custom'


def _get_trending_products(limit=None):
    """Return trending products from the cron-refreshed TrendingProduct snapshot table."""
    from products_app.services.trending_service import get_trending_products

    return get_trending_products(limit=limit)


def get_plp_context(request=None):
    """Return filtered, sorted, and paginated catalog context."""

    params = request.GET if request is not None else {}

    # Step 1: Get AI image search results from session
    if request is not None and params.get('clear_image_search') == '1':
        request.session.pop('image_search_results', None)
        request.session.pop('image_search_preview', None)
        request.session.pop('image_search_filename', None)

    image_search_results = (
        request.session.get('image_search_results', [])
        if request is not None
        else []
    )
    image_search_preview = (
        request.session.get('image_search_preview', '')
        if request is not None
        else ''
    )
    image_search_filename = (
        request.session.get('image_search_filename', '')
        if request is not None
        else ''
    )

    selected_category = params.get('category', 'all').strip() or 'all'

    availability = params.get('availability', 'all').strip() or 'all'
    if availability not in {'all', 'in_stock', 'out_of_stock'}:
        availability = 'all'

    sort_by = params.get('sort', 'default').strip() or 'default'
    if sort_by not in {'default', 'price_asc', 'price_desc', 'newest'}:
        sort_by = 'default'

    search_query = params.get('q', '').strip()
    if request is not None and hasattr(request, 'session'):
        if params.get('clear_recent_searches') == '1':
            request.session.pop('recent_searches', None)
        elif search_query:
            existing_recent = [
                str(term)
                for term in request.session.get('recent_searches', [])
                if str(term).strip().lower() != search_query.lower()
            ]
            request.session['recent_searches'] = [search_query, *existing_recent][:5]

    min_price = _parse_non_negative_decimal(params.get('min_price'))
    max_price = _parse_non_negative_decimal(params.get('max_price'))

    # Step 2: Get available products
    base_products = Product.objects.filter(
        available=True
    ).select_related('category')

    total_products_count = base_products.count()

    # Step 3: Apply AI image search ranking
    if image_search_results:
        product_ids = [
            item['product_id']
            for item in image_search_results
        ]

        ranking_order = Case(
            *[
                When(pk=product_id, then=position)
                for position, product_id in enumerate(product_ids)
            ],
            output_field=IntegerField()
        )

        filtered_products = base_products.filter(
            id__in=product_ids
        ).order_by(ranking_order)

    else:
        filtered_products = base_products

    # Step 4: Category filter
    if selected_category != 'all':
        filtered_products = filtered_products.filter(
            category__slug=selected_category
        )

    # Step 5: Search filter (products, categories, numeric ID)
    clean_search = search_query.lstrip('#').strip()
    if search_query:
        product_q = (
            Q(name__icontains=search_query)
            | Q(description__icontains=search_query)
            | Q(category__name__icontains=search_query)
            | Q(category__slug__icontains=search_query)
        )
        if clean_search.isdigit():
            product_q |= Q(id=int(clean_search))
        filtered_products = filtered_products.filter(product_q)

    matching_categories = []
    matching_orders = []
    if clean_search:
        matching_categories = list(
            Category.objects.filter(
                Q(name__icontains=clean_search) | Q(slug__icontains=clean_search)
            ).order_by('name')[:8]
        )
        if request is not None and request.user.is_authenticated:
            order_qs = Order.objects.prefetch_related('items__product').order_by('-created_at')
            if not request.user.is_staff:
                order_qs = order_qs.filter(user=request.user)
            order_q = (
                Q(order_number__icontains=clean_search)
                | Q(status__icontains=clean_search)
                | Q(items__product__name__icontains=clean_search)
            )
            if clean_search.isdigit():
                order_q |= Q(id=int(clean_search))
            if request.user.is_staff:
                order_q |= (
                    Q(shipping_name__icontains=clean_search)
                    | Q(shipping_phone__icontains=clean_search)
                    | Q(shipping_city__icontains=clean_search)
                )
            matching_orders = list(order_qs.filter(order_q).distinct()[:8])

    # Step 6: Price filters
    if min_price is not None:
        filtered_products = filtered_products.filter(
            price__gte=min_price
        )

    if max_price is not None:
        filtered_products = filtered_products.filter(
            price__lte=max_price
        )

    # Step 7: Availability filter
    if availability == 'in_stock':
        filtered_products = filtered_products.filter(stock__gt=0)

    elif availability == 'out_of_stock':
        filtered_products = filtered_products.filter(stock=0)

    # Step 8: Sorting
    sort_mapping = {
        'default': ('id',),
        'price_asc': ('price', 'id'),
        'price_desc': ('-price', 'id'),
        'newest': ('-id',),
    }

    # Default sorting preserves AI ranking during image search
    if sort_by != 'default':
        filtered_products = filtered_products.order_by(
            *sort_mapping[sort_by]
        )
    elif not image_search_results:
        filtered_products = filtered_products.order_by(
            *sort_mapping['default']
        )

    # Step 9: Pagination
    paginator = Paginator(filtered_products, PLP_PAGE_SIZE)

    page_obj = paginator.get_page(
        params.get('page', 1)
    )

    if image_search_results:
        similarity_map = {
            item['product_id']: max(0, min(100, round(float(item['similarity']) * 100)))
            for item in image_search_results
            if 'product_id' in item and 'similarity' in item
        }
        for product in page_obj.object_list:
            product.similarity_pct = similarity_map.get(product.id)

    page_range = paginator.get_elided_page_range(
        page_obj.number,
        on_each_side=1,
        on_ends=1
    )

    # Step 10: Categories
    categories = get_store_categories()

    # Step 11: Preserve filter query parameters
    query_params = {}

    if selected_category != 'all':
        query_params['category'] = selected_category

    if search_query:
        query_params['q'] = search_query

    if min_price is not None:
        query_params['min_price'] = str(min_price)

    if max_price is not None:
        query_params['max_price'] = str(max_price)

    if availability != 'all':
        query_params['availability'] = availability

    if sort_by != 'default':
        query_params['sort'] = sort_by

    # Step 12: Return context
    return {
        'products': page_obj.object_list,
        'page_obj': page_obj,
        'page_range': page_range,
        'paginator': paginator,
        'categories': categories,
        'categories_count': categories.count(),
        'total_products_count': total_products_count,
        'filtered_products_count': paginator.count,
        'trending_products': _get_trending_products(),
        'selected_category': selected_category,
        'search_query': search_query,
        'min_price_value': '' if min_price is None else str(min_price),
        'max_price_value': '' if max_price is None else str(max_price),
        'availability': availability,
        'sort_by': sort_by,
        'active_price_preset': _detect_price_preset(
            min_price,
            max_price
        ),
        'has_active_filters': bool(query_params or image_search_results),
        'base_query': urlencode(query_params),
        'image_search_results': image_search_results,
        'image_search_preview': image_search_preview,
        'image_search_filename': image_search_filename,
        'is_image_search': bool(image_search_results),
        'matching_categories': matching_categories,
        'matching_orders': matching_orders,
    }


def render_plp_response(request, template_name='products/product_list.html'):
    """Render the catalog partial for AJAX requests or the full PLP template."""
    context = get_plp_context(request)
    if request.headers.get('x-requested-with') == 'XMLHttpRequest':
        return render(request, 'products/partials/catalog_results.html', context)
    context.update(get_store_header_context(request, header_categories=context['categories']))
    return render(request, template_name, context)


def get_home_dashboard_context(request):
    """Build Home Dashboard context tailored for authenticated vs guest visitors."""
    categories = get_store_categories()
    context = get_store_header_context(request, header_categories=categories)

    active_products = Product.objects.filter(available=True).select_related('category')
    featured_products = active_products.order_by('-stock', 'id')[:4]

    context.update({
        'categories': categories,
        'categories_count': categories.count(),
        'total_products_count': active_products.count(),
        'featured_products': featured_products,
        'trending_products': _get_trending_products(),
        'user_orders_count': 0,
        'user_completed_orders_count': 0,
        'user_total_spent': Decimal('0.00'),
        'user_recent_orders': [],
    })

    user = getattr(request, 'user', None)
    if user is not None and user.is_authenticated:
        user_orders = Order.objects.filter(user=user).annotate(
            items_count=Sum('items__quantity')
        )
        completed_user_orders = user_orders.filter(status=Order.STATUS_COMPLETED)
        total_spent = (
            completed_user_orders.aggregate(total=Sum('total_amount'))['total']
            or Decimal('0.00')
        )
        context.update({
            'user_orders_count': user_orders.count(),
            'user_completed_orders_count': completed_user_orders.count(),
            'user_total_spent': total_spent,
            'user_recent_orders': list(user_orders.order_by('-created_at', '-id')[:5]),
        })

    return context
    
    
        

def home_dashboard_view(request, template_name='products/home_dashboard.html'):
    """Render the initial role-aware Home Dashboard before navigating to the Shop PLP."""
    context = get_home_dashboard_context(request)
    return render(request, template_name, context)


# Product Listing Page
def product_list_view(request):
    return render_plp_response(request, 'products/product_list.html')


shop_view = product_list_view


def _is_ajax(request):
    return request.headers.get('x-requested-with') == 'XMLHttpRequest'


def _safe_redirect_target(request, fallback='home'):
    candidate = request.POST.get('next') or request.META.get('HTTP_REFERER')
    if candidate and url_has_allowed_host_and_scheme(
        candidate,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return candidate
    return fallback


def _cart_json_response(request, message, status=200, ok=True):
    summary = get_cart_summary(request)
    mini_cart_html = render_to_string(
        'products/partials/mini_cart.html',
        summary,
        request=request,
    )
    payload = {
        'message': message,
        'cart_count': summary['cart_count'],
        'cart_subtotal': f"{summary['cart_subtotal']:.2f}",
        'mini_cart_html': mini_cart_html,
    }
    if not ok:
        payload['error'] = message
    return JsonResponse(payload, status=status)


def _get_apriori_recommended_products(product_names, limit=4):
    """Return Apriori-recommended Products for the given seed product names."""
    if not product_names:
        return []
    transactions = get_transactions()
    frequent_itemsets = get_frequent_itemsets(transactions, min_support=0.06)
    rules = generate_rules(frequent_itemsets, min_confidence=0.25, min_lift=1.0)
    return get_recommended_products_for_products(product_names, rules, limit=limit)


# Product Detail Page
def product_detail_view(request, pk=None):
    product = get_object_or_404(
        Product.objects.select_related('category'),
        pk=pk,
        available=True,
    )

    context = get_store_header_context(request)
    context['product'] = product
    context['recommended_products'] = _get_apriori_recommended_products([product.name], limit=4)
    return render(request, 'products/product_detail.html', context)


# Shopping Cart Page
def cart_view(request):
    from .constants import COD_MAX_ORDER_AMOUNT, ONLINE_MAX_ORDER_AMOUNT

    context = get_store_header_context(request)
    cart_product_names = [entry['product'].name for entry in context['cart_items']]
    context['recommended_products'] = _get_apriori_recommended_products(
        cart_product_names,
        limit=4,
    )
    context['cod_max_amount'] = COD_MAX_ORDER_AMOUNT
    context['online_max_amount'] = ONLINE_MAX_ORDER_AMOUNT
    return render(request, 'products/cart.html', context)


def add_to_cart(request, product_id=None, pk=None):
    target_id = product_id if product_id is not None else pk
    if request.method != 'POST':
        return redirect('product-detail-page', pk=target_id)

    ok, msg, status_code = add_product_to_cart(
        request,
        target_id,
        quantity=request.POST.get('quantity', 1),
    )
    if _is_ajax(request):
        return _cart_json_response(request, msg, status=status_code, ok=ok)

    if ok:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return redirect(_safe_redirect_target(request, fallback='cart'))


@require_POST
def update_cart_item(request, item_id):
    ok, msg, status_code = update_cart_entry(
        request,
        item_id,
        action=request.POST.get('action', ''),
        raw_quantity=request.POST.get('quantity'),
    )
    if _is_ajax(request):
        return _cart_json_response(request, msg, status=status_code, ok=ok)

    if ok:
        messages.success(request, msg)
    else:
        messages.error(request, msg)
    return redirect('cart')


@require_POST
def remove_from_cart(request, item_id):
    msg = remove_cart_entry(request, item_id)
    if _is_ajax(request):
        return _cart_json_response(request, msg, status=200, ok=True)

    messages.success(request, msg)
    return redirect(_safe_redirect_target(request, fallback='cart'))


@require_POST
def clear_cart(request):
    msg = clear_cart_entries(request)
    if _is_ajax(request):
        return _cart_json_response(request, msg, status=200, ok=True)

    messages.success(request, msg)
    return redirect('cart')


def _wishlist_json_response(request, message, product_id=None, added=False, status=200):
    summary = get_wishlist_summary(request)
    return JsonResponse(
        {
            'message': message,
            'product_id': product_id,
            'added': added,
            'wishlist_count': summary['wishlist_count'],
            'wishlist_product_ids': sorted(summary['wishlist_product_ids']),
        },
        status=status,
    )


def wishlist_view(request):
    context = get_store_header_context(request)
    return render(request, 'products/wishlist.html', context)


@require_POST
def toggle_wishlist(request, product_id):
    added, msg, status_code = toggle_wishlist_entry(request, product_id)
    if _is_ajax(request):
        return _wishlist_json_response(
            request,
            msg,
            product_id=product_id,
            added=added,
            status=status_code,
        )

    messages.success(request, msg)
    return redirect(_safe_redirect_target(request, fallback='wishlist'))


@require_POST
def clear_wishlist(request):
    msg = clear_wishlist_entries(request)
    if _is_ajax(request):
        return _wishlist_json_response(request, msg, product_id=None, added=False, status=200)

    messages.success(request, msg)
    return redirect('wishlist')




@require_POST
def image_search_view(request):

    uploaded_image = request.FILES.get('image')

    # Step 1: Check image uploaded
    if not uploaded_image:
        messages.error(request, "Please upload an image.")
        return redirect('shop')

    # Step 2: Validate image
    try:
        image = Image.open(uploaded_image)
        image.verify()

        # Reopen image after verify
        uploaded_image.seek(0)
        image = Image.open(uploaded_image).convert("RGB")

    except (UnidentifiedImageError, OSError):
        messages.error(request, "Please upload a valid image.")
        return redirect('shop')

    # Step 3: AI image search (CLIP locally, lightweight pure-Pillow fallback on serverless)
    try:
        try:
            from .services.image_search import search_products_by_image

            results = search_products_by_image(image)
        except ImportError:
            from .services.image_search_fallback import (
                search_products_by_image_lightweight,
            )

            logger.info("Using lightweight pure-Pillow visual search fallback.")
            results = search_products_by_image_lightweight(image)

        if not results:
            messages.error(request, "No visually matching products with images were found right now.")
            return redirect('shop')

        # Build compact JPEG preview thumbnail so user sees which photo was searched
        preview_img = image.copy()
        preview_img.thumbnail((180, 180))
        thumb_buf = BytesIO()
        preview_img.save(thumb_buf, format="JPEG", quality=82)
        preview_b64 = base64.b64encode(thumb_buf.getvalue()).decode("ascii")

        # Step 4: Save results & preview in session
        request.session['image_search_results'] = results
        request.session['image_search_preview'] = f"data:image/jpeg;base64,{preview_b64}"
        request.session['image_search_filename'] = uploaded_image.name

    except Exception:
        logger.exception("Image search failed.")
        messages.error(request, "Image search failed. Please try again.")
        return redirect('shop')

    # Step 5: Redirect to shop
    return redirect('shop')