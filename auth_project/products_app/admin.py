from django.contrib import admin, messages
from django.shortcuts import redirect
from django.urls import path, reverse
from django.utils import timezone
from django.views.decorators.http import require_POST

from .models import (
    Category,
    Order,
    OrderItem,
    Product,
    TrendingProduct,
    TrendingSettings,
    WishlistItem,
)
from .services.trending_service import refresh_trending_products


@admin.register(Category)
class CategoryAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'slug')
    search_fields = ('name',)


@admin.register(Product)
class ProductAdmin(admin.ModelAdmin):
    list_display = ('id', 'name', 'category', 'price', 'cost_price', 'stock', 'available')
    list_filter = ('category', 'available')
    search_fields = ('name',)


class OrderItemInline(admin.TabularInline):
    model = OrderItem
    extra = 0


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'order_number',
        'user',
        'status',
        'payment_method',
        'total_amount',
        'estimated_delivery_date',
        'delivered_at',
        'cod_failure_probability',
        'cod_risk_label',
        'is_flagged_high_risk',
        'delivery_outcome',
        'shipping_city',
        'created_at',
    )
    list_filter = (
        'status',
        'payment_method',
        'is_flagged_high_risk',
        'delivery_outcome',
        'created_at',
    )
    search_fields = ('order_number', 'user__username', 'user__email', 'shipping_name', 'shipping_phone')
    inlines = [OrderItemInline]


@admin.register(OrderItem)
class OrderItemAdmin(admin.ModelAdmin):
    list_display = ('id', 'order', 'product', 'quantity', 'unit_price', 'unit_cost')
    search_fields = ('order__order_number', 'product__name')


@admin.register(WishlistItem)
class WishlistItemAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'product', 'added_at')
    search_fields = ('user__username', 'user__email', 'product__name')


@admin.register(TrendingSettings)
class TrendingSettingsAdmin(admin.ModelAdmin):
    list_display = (
        '__str__',
        'is_enabled',
        'refresh_interval_minutes',
        'max_products',
        'status_scope',
        'last_refreshed_at',
        'next_refresh_at',
    )
    readonly_fields = ('last_refreshed_at', 'next_refresh_at', 'updated_at')
    fields = (
        'is_enabled',
        'refresh_interval_minutes',
        'max_products',
        'status_scope',
        'last_refreshed_at',
        'next_refresh_at',
        'updated_at',
    )
    actions = ('refresh_now_action',)

    def has_add_permission(self, request):
        return not TrendingSettings.objects.exists()

    def has_delete_permission(self, request, obj=None):
        return False

    def get_urls(self):
        urls = super().get_urls()
        custom = [
            path(
                'refresh-now/',
                self.admin_site.admin_view(self.refresh_now_view),
                name='products_app_trendingsettings_refresh_now',
            ),
        ]
        return custom + urls

    @staticmethod
    @require_POST
    def refresh_now_view(request):
        result = refresh_trending_products(force=True)
        next_at = (
            timezone.localtime(result['next_refresh_at']).strftime('%d %b %Y, %H:%M:%S')
            if result['next_refresh_at']
            else 'N/A'
        )
        messages.success(
            request,
            f"Trending products refreshed manually ({result['count']} item(s)). Next auto refresh: {next_at}.",
        )
        obj = TrendingSettings.get_solo()
        return redirect(reverse('admin:products_app_trendingsettings_change', args=[obj.pk]))

    @admin.action(description='Refresh Trending Products Now (ignore timer)')
    def refresh_now_action(self, request, queryset):
        result = refresh_trending_products(force=True)
        self.message_user(
            request,
            f"Trending products refreshed manually ({result['count']} item(s)).",
            level=messages.SUCCESS,
        )

    def changelist_view(self, request, extra_context=None):
        obj = TrendingSettings.get_solo()
        if request.method == 'GET' and '_changelist_filters' not in request.GET:
            return redirect(reverse('admin:products_app_trendingsettings_change', args=[obj.pk]))
        return super().changelist_view(request, extra_context=extra_context)


@admin.register(TrendingProduct)
class TrendingProductAdmin(admin.ModelAdmin):
    list_display = ('rank', 'product', 'total_sold', 'refreshed_at')
    readonly_fields = ('rank', 'product', 'total_sold', 'refreshed_at')
    actions = ('refresh_snapshot_action',)

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    @admin.action(description='Refresh Trending Products Snapshot Now')
    def refresh_snapshot_action(self, request, queryset):
        result = refresh_trending_products(force=True)
        self.message_user(
            request,
            f"Trending snapshot refreshed ({result['count']} item(s)).",
            level=messages.SUCCESS,
        )