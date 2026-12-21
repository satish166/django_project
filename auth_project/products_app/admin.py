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
    list_display_links = ('id', 'order_number')
    list_editable = ('status',)
    list_filter = (
        'status',
        'payment_method',
        'is_flagged_high_risk',
        'delivery_outcome',
        'created_at',
    )
    search_fields = ('order_number', 'user__username', 'user__email', 'shipping_name', 'shipping_phone')
    inlines = [OrderItemInline]
    actions = (
        'mark_confirmed_action',
        'mark_shipped_action',
        'mark_delivered_action',
        'mark_completed_action',
        'send_delivery_email_action',
        'trigger_twilio_delivery_call_action',
    )

    def save_model(self, request, obj, form, change):
        if obj.status in {Order.STATUS_DELIVERED, Order.STATUS_COMPLETED} and not obj.delivered_at:
            obj.delivered_at = timezone.now()
        super().save_model(request, obj, form, change)

    def _bulk_update_status(self, request, queryset, new_status, label):
        now = timezone.now()
        eligible = queryset.exclude(status=Order.STATUS_CANCELLED).exclude(status=new_status)
        skipped = queryset.filter(status=Order.STATUS_CANCELLED).count()
        updated = 0
        for order in eligible:
            order.status = new_status
            update_fields = ['status', 'updated_at']
            if new_status in {Order.STATUS_DELIVERED, Order.STATUS_COMPLETED} and not order.delivered_at:
                order.delivered_at = now
                update_fields.append('delivered_at')
            order.save(update_fields=update_fields)
            try:
                from products_app.services.order_lifecycle import send_order_lifecycle_email
                send_order_lifecycle_email(order, new_status)
            except Exception:
                pass
            updated += 1
        if updated:
            self.message_user(
                request,
                f'{updated} order(s) marked as {label}.',
                level=messages.SUCCESS,
            )
        if skipped:
            self.message_user(
                request,
                f'{skipped} cancelled order(s) skipped (reopen individually if needed).',
                level=messages.WARNING,
            )

    @admin.action(description='Mark selected orders as Confirmed')
    def mark_confirmed_action(self, request, queryset):
        self._bulk_update_status(request, queryset, Order.STATUS_CONFIRMED, 'Confirmed')

    @admin.action(description='Mark selected orders as Shipped')
    def mark_shipped_action(self, request, queryset):
        self._bulk_update_status(request, queryset, Order.STATUS_SHIPPED, 'Shipped')

    @admin.action(description='Mark selected orders as Delivered')
    def mark_delivered_action(self, request, queryset):
        self._bulk_update_status(request, queryset, Order.STATUS_DELIVERED, 'Delivered')

    @admin.action(description='Mark selected orders as Completed')
    def mark_completed_action(self, request, queryset):
        self._bulk_update_status(request, queryset, Order.STATUS_COMPLETED, 'Completed')

    @admin.action(description='Send Delivery / Status Notification Email')
    def send_delivery_email_action(self, request, queryset):
        from ai_assistant.models import AgentAuditLog
        from products_app.services.order_lifecycle import send_order_lifecycle_email

        sent = 0
        for order in queryset.select_related('user')[:25]:
            recipient = (getattr(order.user, 'email', '') or '').strip() if order.user_id else ''
            if not recipient:
                self.message_user(
                    request,
                    f'Order {order.order_number}: customer email not found.',
                    level=messages.WARNING,
                )
                continue
            try:
                if send_order_lifecycle_email(order, order.status):
                    AgentAuditLog.objects.create(
                        actor=request.user,
                        action='delivery_email_sent',
                        object_id=str(order.id),
                        before_json={'status': order.status},
                        after_json={'to': recipient, 'event': order.status},
                    )
                    sent += 1
            except Exception as exc:
                self.message_user(
                    request,
                    f'Order {order.order_number}: email failed ({exc})',
                    level=messages.ERROR,
                )
        if sent:
            self.message_user(
                request,
                f'Sent {sent} order notification email(s).',
                level=messages.SUCCESS,
            )

    @admin.action(description='Place Twilio Delivery Confirmation Call')
    def trigger_twilio_delivery_call_action(self, request, queryset):
        from ai_assistant.models import AgentAuditLog
        from ai_assistant.twilio_voice import (
            TwilioCallError,
            build_signed_public_url,
            normalize_phone_e164,
            trigger_twilio_call,
        )

        called = 0
        for order in queryset.exclude(
            status__in=[Order.STATUS_DELIVERED, Order.STATUS_COMPLETED, Order.STATUS_CANCELLED]
        )[:5]:
            to_number = normalize_phone_e164(order.shipping_phone)
            if not to_number:
                self.message_user(
                    request,
                    f'Order {order.order_number}: invalid phone number.',
                    level=messages.WARNING,
                )
                continue
            twiml_url = build_signed_public_url(request, reverse('agent-twilio-voice', args=[order.id]))
            try:
                call_data = trigger_twilio_call(to_number, twiml_url)
                AgentAuditLog.objects.create(
                    actor=request.user,
                    action='delivery_call_triggered',
                    object_id=str(order.id),
                    before_json={'status': order.status},
                    after_json={'call_sid': call_data.get('sid', ''), 'to': to_number},
                )
                called += 1
            except RuntimeError as exc:
                self.message_user(request, str(exc), level=messages.ERROR)
                return
            except TwilioCallError as exc:
                self.message_user(request, f'Order {order.order_number}: {exc}', level=messages.ERROR)
        if called:
            self.message_user(
                request,
                f'Placed {called} Twilio delivery confirmation call(s).',
                level=messages.SUCCESS,
            )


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