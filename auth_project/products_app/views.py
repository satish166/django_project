from decimal import Decimal, InvalidOperation
from urllib.parse import urlencode

from django.contrib.auth.decorators import login_required
from django.core.paginator import Paginator
from django.db.models import Count, Q
from django.shortcuts import redirect, render
from rest_framework import generics
from .models import Product, Category
from .serializers import ProductSerializer, CategorySerializer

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

    categories = Category.objects.annotate(
        active_product_count=Count('products', filter=Q(products__available=True))
    ).order_by('id')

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
    return render(request, template_name, context)


# Product Listing Page
def product_list_view(request):
    return render_plp_response(request, 'products/product_list.html')


shop_view = product_list_view


# Static Product Detail Page (ready for user's dynamic implementation)
def product_detail_view(request, pk=None):
    return render(request, 'products/product_detail.html')


# Static Cart Page (ready for user's dynamic implementation)
def cart_view(request):
    return render(request, 'products/cart.html')


@login_required(login_url='login')
def add_to_cart(request, product_id=None, pk=None):
    return redirect(request.META.get('HTTP_REFERER') or 'home')
