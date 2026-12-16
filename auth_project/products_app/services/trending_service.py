"""Scheduled snapshot service for Trending Products controlled via TrendingSettings."""

from datetime import timedelta

from django.db import transaction
from django.db.models import Sum
from django.utils import timezone

from products_app.models import Order, OrderItem, TrendingProduct, TrendingSettings


def get_trending_settings():
    """Return the singleton TrendingSettings row."""
    return TrendingSettings.get_solo()


def _order_items_for_scope(status_scope):
    qs = OrderItem.objects.filter(product__available=True)
    if status_scope == TrendingSettings.SCOPE_COMPLETED_ONLY:
        return qs.filter(order__status=Order.STATUS_COMPLETED)
    if status_scope == TrendingSettings.SCOPE_ALL_NON_CANCELLED:
        return qs.exclude(order__status=Order.STATUS_CANCELLED)
    return qs.filter(order__status__in=[Order.STATUS_COMPLETED, Order.STATUS_DELIVERED])


@transaction.atomic
def refresh_trending_products(force=False, now=None):
    """Recompute TrendingProduct snapshot rows when due (or immediately if force=True)."""
    current_time = now or timezone.now()
    TrendingSettings.get_solo()
    settings_obj = TrendingSettings.objects.select_for_update().get(pk=1)

    if not force:
        if not settings_obj.is_enabled:
            return {
                'status': 'disabled',
                'count': TrendingProduct.objects.count(),
                'refreshed_at': settings_obj.last_refreshed_at,
                'next_refresh_at': settings_obj.next_refresh_at,
            }
        if not settings_obj.is_due(current_time):
            return {
                'status': 'skipped',
                'count': TrendingProduct.objects.count(),
                'refreshed_at': settings_obj.last_refreshed_at,
                'next_refresh_at': settings_obj.next_refresh_at,
            }

    limit = max(1, int(settings_obj.max_products or 4))
    rows = list(
        _order_items_for_scope(settings_obj.status_scope)
        .values('product')
        .annotate(total_sold=Sum('quantity'))
        .order_by('-total_sold', 'product')[:limit]
    )

    TrendingProduct.objects.all().delete()
    snapshots = [
        TrendingProduct(
            product_id=row['product'],
            rank=index,
            total_sold=row['total_sold'] or 0,
            refreshed_at=current_time,
        )
        for index, row in enumerate(rows, start=1)
    ]
    if snapshots:
        TrendingProduct.objects.bulk_create(snapshots)

    settings_obj.last_refreshed_at = current_time
    settings_obj.next_refresh_at = current_time + timedelta(
        minutes=max(1, int(settings_obj.refresh_interval_minutes or 1))
    )
    settings_obj.save()

    return {
        'status': 'refreshed',
        'count': len(snapshots),
        'refreshed_at': settings_obj.last_refreshed_at,
        'next_refresh_at': settings_obj.next_refresh_at,
    }


def get_trending_products(limit=None):
    """Return cached TrendingProduct snapshot items as Product objects with total_sold attached."""
    settings_obj = TrendingSettings.get_solo()
    effective_limit = (
        max(1, int(limit))
        if limit is not None
        else max(1, int(settings_obj.max_products or 4))
    )
    snapshots = list(
        TrendingProduct.objects
        .select_related('product__category')
        .filter(product__available=True)
        .order_by('rank', 'id')[:effective_limit]
    )
    products = []
    for snap in snapshots:
        product = snap.product
        product.total_sold = snap.total_sold
        product.trending_rank = snap.rank
        products.append(product)
    return products
