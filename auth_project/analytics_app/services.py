from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.db.models import Count, DecimalField, ExpressionWrapper, F, Sum
from django.db.models.functions import Coalesce, TruncMonth
from django.utils import timezone

from products_app.models import Order, OrderItem
from .models import Expense

MONEY_FIELD = DecimalField(max_digits=14, decimal_places=2)
LINE_REVENUE_EXPR = ExpressionWrapper(F('unit_price') * F('quantity'), output_field=MONEY_FIELD)
LINE_COST_EXPR = ExpressionWrapper(F('unit_cost') * F('quantity'), output_field=MONEY_FIELD)

DATE_RANGE_OPTIONS = [
    ('all', 'All Time'),
    ('30d', 'Last 30 Days'),
    ('90d', 'Last 90 Days'),
    ('12m', 'Last 12 Months'),
    ('ytd', 'This Year'),
]


def _month_start_months_ago(base_date, months_back):
    """Return the first day of the month that was months_back months before base_date."""
    total_months = (base_date.year * 12 + (base_date.month - 1)) - months_back
    year, zero_month = divmod(total_months, 12)
    return date(year, zero_month + 1, 1)


def resolve_date_range(raw_range):
    """Normalize a query-string range key into (start_date, label, clean_key)."""
    key = (raw_range or 'all').strip().lower()
    today = timezone.localdate()

    if key == '30d':
        return today - timedelta(days=29), 'Last 30 Days', '30d'
    if key == '90d':
        return today - timedelta(days=89), 'Last 90 Days', '90d'
    if key == '12m':
        return _month_start_months_ago(today, 11), 'Last 12 Months', '12m'
    if key == 'ytd':
        return date(today.year, 1, 1), 'This Year', 'ytd'
    return None, 'All Time', 'all'


def _percentage(numerator, denominator):
    """Return numerator / denominator * 100 rounded to 1 decimal place, or 0.0."""
    if not denominator:
        return Decimal('0.0')
    return ((Decimal(numerator) / Decimal(denominator)) * Decimal('100')).quantize(Decimal('0.1'))


def get_sales_overview_context(range_key='all'):
    """Aggregate KPIs, trend series, status mix, and recent orders for Page 1."""
    start_date, range_label, active_range = resolve_date_range(range_key)

    orders_qs = Order.objects.select_related('user')
    expenses_qs = Expense.objects.all()
    if start_date is not None:
        start_dt = timezone.make_aware(
            datetime.combine(start_date, time.min),
            timezone.get_current_timezone(),
        )
        orders_qs = orders_qs.filter(created_at__gte=start_dt)
        expenses_qs = expenses_qs.filter(incurred_on__gte=start_date)

    completed_orders = orders_qs.filter(status=Order.STATUS_COMPLETED)
    completed_items = OrderItem.objects.filter(order__in=completed_orders)

    item_totals = completed_items.aggregate(
        total_units=Coalesce(Sum('quantity'), 0),
        total_revenue=Coalesce(Sum(LINE_REVENUE_EXPR), Decimal('0.00')),
        total_cogs=Coalesce(Sum(LINE_COST_EXPR), Decimal('0.00')),
    )

    total_units_sold = item_totals['total_units']
    total_revenue = item_totals['total_revenue']
    total_cogs = item_totals['total_cogs']
    gross_profit = total_revenue - total_cogs
    operating_expenses = expenses_qs.aggregate(
        total=Coalesce(Sum('amount'), Decimal('0.00')),
    )['total']
    net_profit = gross_profit - operating_expenses

    total_orders = completed_orders.count()
    all_orders_count = orders_qs.count()
    total_customers = completed_orders.values('user_id').distinct().count()

    avg_order_value = (
        (total_revenue / total_orders).quantize(Decimal('0.01'))
        if total_orders > 0
        else Decimal('0.00')
    )
    gross_margin_pct = _percentage(gross_profit, total_revenue)
    net_margin_pct = _percentage(net_profit, total_revenue)

    # Order status distribution across all orders in the selected window
    status_counts_raw = dict(
        orders_qs.values_list('status').annotate(count=Count('id'))
    )
    status_breakdown = [
        {
            'key': Order.STATUS_COMPLETED,
            'label': 'Completed',
            'count': status_counts_raw.get(Order.STATUS_COMPLETED, 0),
            'pct': _percentage(status_counts_raw.get(Order.STATUS_COMPLETED, 0), all_orders_count),
        },
        {
            'key': Order.STATUS_PENDING,
            'label': 'Pending',
            'count': status_counts_raw.get(Order.STATUS_PENDING, 0),
            'pct': _percentage(status_counts_raw.get(Order.STATUS_PENDING, 0), all_orders_count),
        },
        {
            'key': Order.STATUS_CANCELLED,
            'label': 'Cancelled',
            'count': status_counts_raw.get(Order.STATUS_CANCELLED, 0),
            'pct': _percentage(status_counts_raw.get(Order.STATUS_CANCELLED, 0), all_orders_count),
        },
    ]

    # Monthly Revenue & Gross Profit trend
    monthly_rows = (
        completed_items.annotate(month=TruncMonth('order__created_at'))
        .values('month')
        .annotate(
            revenue=Coalesce(Sum(LINE_REVENUE_EXPR), Decimal('0.00')),
            cogs=Coalesce(Sum(LINE_COST_EXPR), Decimal('0.00')),
            orders=Count('order_id', distinct=True),
            units=Coalesce(Sum('quantity'), 0),
        )
        .order_by('month')
    )

    trend_labels = []
    trend_revenue = []
    trend_profit = []
    for row in monthly_rows:
        month_dt = row['month']
        if month_dt is None:
            continue
        trend_labels.append(month_dt.strftime('%b %Y'))
        rev = row['revenue']
        prof = rev - row['cogs']
        trend_revenue.append(float(rev))
        trend_profit.append(float(prof))

    recent_orders = (
        orders_qs.annotate(items_count=Coalesce(Sum('items__quantity'), 0))
        .order_by('-created_at', '-id')[:6]
    )

    chart_payload = {
        'trend': {
            'labels': trend_labels,
            'revenue': trend_revenue,
            'profit': trend_profit,
        },
        'status': {
            'labels': [item['label'] for item in status_breakdown],
            'counts': [item['count'] for item in status_breakdown],
        },
    }

    return {
        'active_page': 'overview',
        'active_range': active_range,
        'range_label': range_label,
        'date_range_options': DATE_RANGE_OPTIONS,
        'total_units_sold': total_units_sold,
        'total_revenue': total_revenue,
        'total_cogs': total_cogs,
        'gross_profit': gross_profit,
        'operating_expenses': operating_expenses,
        'net_profit': net_profit,
        'gross_margin_pct': gross_margin_pct,
        'net_margin_pct': net_margin_pct,
        'total_orders': total_orders,
        'all_orders_count': all_orders_count,
        'total_customers': total_customers,
        'avg_order_value': avg_order_value,
        'status_breakdown': status_breakdown,
        'recent_orders': recent_orders,
        'chart_payload': chart_payload,
        'has_chart_data': bool(trend_labels),
    }
