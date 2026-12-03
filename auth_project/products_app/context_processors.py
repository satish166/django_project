from django.db.models import Count, Q

from .models import Category
from .services import get_cart_summary


def store_header_context(request):
    """Provide DB categories and active cart summary for the store header navigation."""
    header_categories = Category.objects.annotate(
        active_product_count=Count('products', filter=Q(products__available=True))
    ).order_by('id')

    context = {
        'header_categories': header_categories,
    }
    context.update(get_cart_summary(request))
    return context
