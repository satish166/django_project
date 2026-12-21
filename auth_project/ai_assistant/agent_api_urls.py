from django.urls import path

from . import agent_admin_api_views as admin_views
from . import agent_api_views as views

urlpatterns = [
    path('token/', views.agent_token_view, name='agent-token'),
    path('history/', views.agent_history_view, name='agent-history'),
    path('me/', views.AgentMeAPI.as_view(), name='agent-me'),
    path('cart/', views.AgentCartAPI.as_view(), name='agent-cart'),
    path('cart/items/', views.AgentCartItemsAPI.as_view(), name='agent-cart-items'),
    path('cart/items/<int:item_id>/', views.AgentCartItemDetailAPI.as_view(), name='agent-cart-item-detail'),
    path('addresses/', views.AgentAddressesAPI.as_view(), name='agent-addresses'),
    path('addresses/<int:address_id>/', views.AgentAddressDetailAPI.as_view(), name='agent-address-detail'),
    path('profile/', views.AgentProfileAPI.as_view(), name='agent-profile'),
    path('checkout/preview/', views.AgentCheckoutPreviewAPI.as_view(), name='agent-checkout-preview'),
    path('orders/', views.AgentOrdersAPI.as_view(), name='agent-orders'),
    path('orders/<int:order_id>/', views.AgentOrderDetailAPI.as_view(), name='agent-order-detail'),
    path('orders/<int:order_id>/cancel/', views.AgentOrderCancelAPI.as_view(), name='agent-order-cancel'),
    # Phase 5: Staff-only admin endpoints
    path('admin/orders/', admin_views.AdminOrdersListAPI.as_view(), name='agent-admin-orders'),
    path('admin/orders/<int:order_id>/', admin_views.AdminOrderDetailAPI.as_view(), name='agent-admin-order-detail'),
    path('admin/orders/<int:order_id>/status/', admin_views.AdminOrderStatusAPI.as_view(), name='agent-admin-order-status'),
    path('admin/products/', admin_views.AdminProductsListAPI.as_view(), name='agent-admin-products'),
    path('admin/products/<int:product_id>/stock/', admin_views.AdminProductStockAPI.as_view(), name='agent-admin-product-stock'),
    path('admin/products/<int:product_id>/price/', admin_views.AdminProductPriceAPI.as_view(), name='agent-admin-product-price'),
    path('admin/reports/low-stock/', admin_views.AdminLowStockReportAPI.as_view(), name='agent-admin-low-stock'),
    path('admin/reports/cod-risk/', admin_views.AdminCodRiskReportAPI.as_view(), name='agent-admin-cod-risk'),
    path('admin/trending/refresh/', admin_views.AdminTrendingRefreshAPI.as_view(), name='agent-admin-trending-refresh'),
    # Delivery-day Twilio voice calls + webhooks + auto lifecycle & delivery code verification
    path('admin/orders/due-today/', admin_views.AdminOrdersDueTodayAPI.as_view(), name='agent-admin-orders-due-today'),
    path('admin/orders/<int:order_id>/delivery-call/', admin_views.AdminTriggerDeliveryCallAPI.as_view(), name='agent-admin-delivery-call'),
    path('admin/orders/<int:order_id>/verify-delivery/', admin_views.AdminVerifyDeliveryAPI.as_view(), name='agent-admin-verify-delivery'),
    path('cron/advance-orders/', admin_views.cron_advance_orders_view, name='agent-cron-advance-orders'),
    path('twilio/voice/<int:order_id>/', admin_views.twilio_delivery_voice_webhook, name='agent-twilio-voice'),
    path('twilio/dtmf/<int:order_id>/', admin_views.twilio_delivery_dtmf_webhook, name='agent-twilio-dtmf'),
]
