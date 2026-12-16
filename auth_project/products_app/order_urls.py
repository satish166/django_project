from django.urls import path

from . import order_views

urlpatterns = [
    path('checkout/', order_views.checkout_view, name='checkout'),
    path('delivery-eta/', order_views.delivery_eta_view, name='delivery-eta'),
    path('orders/', order_views.orders_list_view, name='orders'),
    path('orders/<int:order_id>/', order_views.order_detail_view, name='order-detail'),
    path('orders/<int:order_id>/edit/', order_views.edit_order_view, name='edit-order'),
    path('orders/<int:order_id>/cancel/', order_views.cancel_order_view, name='cancel-order'),
]
