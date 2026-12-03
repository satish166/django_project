from django.db.models import Count, Q

from .models import Category


def store_header_context(request):
    """Provide DB categories for the store header navigation dropdown."""
    header_categories = Category.objects.annotate(
        active_product_count=Count('products', filter=Q(products__available=True))
    ).order_by('id')

    return {
        'header_categories': header_categories,
    }
