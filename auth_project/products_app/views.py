from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.http import JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.template.loader import render_to_string
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.http import require_POST
from rest_framework import generics
from .models import Category, Order, Product
from .serializers import CategorySerializer, ProductSerializer
from .services import (
    add_product_to_cart,
    clear_cart_entries,
    get_cart_summary,
    get_store_categories,
    get_store_header_context,
    remove_cart_entry,
    update_cart_entry,
)


PLP_PAGE_SIZE = 12


# Get all products and create product
class ProductListAPI(generics.ListCreateAPIView):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer


# Get single product, update and delete
class ProductDetailAPI(generics.RetrieveUpdateDestroyAPIView):
    queryset = Product.objects.all()
    serializer_class = ProductSerializer


# Get all categories and create category
class CategoryListCreateAPI(generics.ListCreateAPIView):
    queryset = Category.objects.all()
    serializer_class = CategorySerializer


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


def get_plp_context(request=None):
    """Return filtered, sorted, and paginated catalog context for the Product Listing Page."""
    params = request.GET if request is not None else {}

    selected_category = params.get('category', 'all').strip() or 'all'
    availability = params.get('availability', 'all').strip() or 'all'
    if availability not in {'all', 'in_stock', 'out_of_stock'}:
        availability = 'all'

    sort_by = params.get('sort', 'default').strip() or 'default'
    if sort_by not in {'default', 'price_asc', 'price_desc', 'newest'}:
        sort_by = 'default'

    search_query = params.get('q', '').strip()
    min_price = _parse_non_negative_decimal(params.get('min_price'))
    max_price = _parse_non_negative_decimal(params.get('max_price'))

    base_products = Product.objects.filter(available=True).select_related('category')
    total_products_count = base_products.count()

    filtered_products = base_products

    if selected_category != 'all':
        filtered_products = filtered_products.filter(category__slug=selected_category)

    if search_query:
        filtered_products = filtered_products.filter(
            Q(name__icontains=search_query)
            | Q(description__icontains=search_query)
            | Q(category__name__icontains=search_query)
        )

    if min_price is not None:
        filtered_products = filtered_products.filter(price__gte=min_price)
    if max_price is not None:
        filtered_products = filtered_products.filter(price__lte=max_price)

    if availability == 'in_stock':
        filtered_products = filtered_products.filter(stock__gt=0)
    elif availability == 'out_of_stock':
        filtered_products = filtered_products.filter(stock=0)

    sort_mapping = {
        'default': ('id',),
        'price_asc': ('price', 'id'),
        'price_desc': ('-price', 'id'),
        'newest': ('-id',),
    }
    filtered_products = filtered_products.order_by(*sort_mapping[sort_by])

    paginator = Paginator(filtered_products, PLP_PAGE_SIZE)
    page_obj = paginator.get_page(params.get('page', 1))
    page_range = paginator.get_elided_page_range(page_obj.number, on_each_side=1, on_ends=1)

    categories = get_store_categories()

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

    return {
        'products': page_obj.object_list,
        'page_obj': page_obj,
        'page_range': page_range,
        'paginator': paginator,
        'categories': categories,
        'categories_count': categories.count(),
        'total_products_count': total_products_count,
        'filtered_products_count': paginator.count,
        'selected_category': selected_category,
        'search_query': search_query,
        'min_price_value': '' if min_price is None else str(min_price),
        'max_price_value': '' if max_price is None else str(max_price),
        'availability': availability,
        'sort_by': sort_by,
        'active_price_preset': _detect_price_preset(min_price, max_price),
        'has_active_filters': bool(query_params),
        'base_query': urlencode(query_params),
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
        'user_orders_count': 0,
        'user_completed_orders_count': 0,
        'user_total_spent': Decimal('0.00'),
        'user_recent_orders': [],
        'store_analytics': None,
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

        if user.is_staff:
            from analytics_app.services import get_sales_overview_context
            context['store_analytics'] = get_sales_overview_context('all')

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


# Product Detail Page
def product_detail_view(request, pk=None):
    product = get_object_or_404(
        Product.objects.select_related('category'),
        pk=pk,
        available=True,
    )

    context = get_store_header_context(request)
    context['product'] = product
    return render(request, 'products/product_detail.html', context)

# Shopping Cart Page
def cart_view(request):
    return render(request, 'products/cart.html', get_store_header_context(request))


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
