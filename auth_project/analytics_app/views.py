from django.shortcuts import render

from .services import get_sales_overview_context


def sales_overview_view(request):
    """Page 1: Render the Sales Overview Dashboard with KPIs and trends."""
    context = get_sales_overview_context(request.GET.get('range', 'all'))
    return render(request, 'analytics/sales_overview.html', context)
