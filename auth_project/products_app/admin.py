from django.contrib import admin, messages
from django.http import HttpResponse
from django.shortcuts import get_object_or_404, redirect
from django.template.response import TemplateResponse
from django.urls import path, reverse
from django.utils import timezone
from django.utils.html import format_html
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
        'verify_delivery_link',
        'created_at',
    )
    readonly_fields = ('verify_delivery_link',)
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
    )

    @admin.display(description='Delivery Code')
    def verify_delivery_link(self, obj):
        if obj.status != Order.STATUS_SHIPPED:
            return '-'
        url = reverse('admin:products_app_order_verify_delivery', args=[obj.pk])
        return format_html(
            '<a class="button" href="{}" style="background:#2563eb;color:#fff;padding:4px 10px;border-radius:4px;text-decoration:none;font-weight:600;">Verify Code</a>',
            url,
        )

    def get_urls(self):
        custom_urls = [
            path(
                '<int:order_id>/verify-delivery/',
                self.admin_site.admin_view(self.verify_delivery_view),
                name='products_app_order_verify_delivery',
            ),
        ]
        return custom_urls + super().get_urls()

    def verify_delivery_view(self, request, order_id):
        from ai_assistant.models import AgentAuditLog
        from products_app.services.order_lifecycle import (
            DeliveryVerificationError,
            complete_delivery_with_code,
        )

        order = get_object_or_404(Order, pk=order_id)
        error_msg = ''
        if request.method == 'POST':
            raw_code = (request.POST.get('delivery_code') or '').strip()
            prev_status = order.status
            try:
                updated_order = complete_delivery_with_code(
                    order.id,
                    raw_code,
                    actor_label=getattr(request.user, 'email', '') or request.user.username,
                )
                AgentAuditLog.objects.create(
                    actor=request.user,
                    action='verify_delivery_code',
                    object_id=str(updated_order.id),
                    before_json={'status': prev_status},
                    after_json={
                        'status': updated_order.status,
                        'delivered_at': updated_order.delivered_at.isoformat() if updated_order.delivered_at else None,
                    },
                    reason='Verified via Django Admin delivery code form',
                )
                self.message_user(
                    request,
                    f'Order #{updated_order.order_number} delivery verified and marked Delivered!',
                    level=messages.SUCCESS,
                )
                return redirect(reverse('admin:products_app_order_change', args=[updated_order.id]))
            except DeliveryVerificationError as exc:
                error_msg = exc.message

        context = {
            **self.admin_site.each_context(request),
            'title': f'Verify Delivery Code — Order #{order.order_number}',
            'order': order,
            'error_msg': error_msg,
            'opts': self.model._meta,
        }
        if not error_msg and order.status != Order.STATUS_SHIPPED:
            error_msg = f'Order #{order.order_number} must be in Shipped (Out for Delivery) state to verify code (current: {order.get_status_display()}).'

        from django.middleware.csrf import get_token
        csrf_token = get_token(request)
        back_url = reverse('admin:products_app_order_change', args=[order.id])
        error_html = (
            f'<p style="background:#fee2e2;color:#991b1b;padding:10px 14px;border-radius:6px;border:1px solid #fecaca;">{error_msg}</p>'
            if error_msg
            else ''
        )
        form_html = (
            f'<form method="post" style="margin-top:16px;max-width:420px;background:#fff;padding:20px;border:1px solid #e2e8f0;border-radius:8px;">'
            f'<input type="hidden" name="csrfmiddlewaretoken" value="{csrf_token}">'
            f'<label for="delivery_code" style="display:block;font-weight:600;margin-bottom:8px;">Enter Customer 4-Digit Delivery Code</label>'
            f'<input id="delivery_code" name="delivery_code" type="text" inputmode="numeric" maxlength="4" pattern="\\d{{4}}" required '
            f'placeholder="e.g. 4829" style="width:100%;font-size:20px;letter-spacing:6px;padding:10px 12px;border:1px solid #cbd5e1;border-radius:6px;box-sizing:border-box;">'
            f'<div style="margin-top:14px;display:flex;gap:10px;">'
            f'<button type="submit" class="default" style="background:#16a34a;color:#fff;border:none;padding:10px 18px;border-radius:6px;font-weight:600;cursor:pointer;">Verify &amp; Mark Delivered</button>'
            f'<a href="{back_url}" style="padding:10px 16px;border:1px solid #cbd5e1;border-radius:6px;text-decoration:none;color:#334155;">Back to Order</a>'
            f'</div></form>'
            if order.status == Order.STATUS_SHIPPED
            else f'<p><a href="{back_url}" class="button">Back to Order</a></p>'
        )
        body = (
            f'<div style="padding:20px;font-family:system-ui,sans-serif;">'
            f'<h1>Verify Delivery Code — Order #{order.order_number}</h1>'
            f'<p>Customer: <strong>{order.shipping_name}</strong> ({order.shipping_phone}) · Status: <strong>{order.get_status_display()}</strong></p>'
            f'{error_html}{form_html}</div>'
        )
        return TemplateResponse(request, 'admin/base_site.html', {**context, 'content': body}) if False else HttpResponse(
            f'<!doctype html><html><head><title>Verify Delivery Code</title></head><body style="background:#f8fafc;margin:0;">{body}</body></html>'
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
                    if order.status == Order.STATUS_SHIPPED:
                        try:
                            from products_app.services.order_lifecycle import send_out_for_delivery_sms
                            send_out_for_delivery_sms(order)
                        except Exception:
                            pass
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