"""
URL configuration for auth_project project.

The `urlpatterns` list routes URLs to views. For more information please see:
    https://docs.djangoproject.com/en/6.1/topics/http/urls/
Examples:
Function views
    1. Add an import:  from my_app import views
    2. Add a URL to urlpatterns:  path('', views.home, name='home')
Class-based views
    1. Add an import:  from other_app.views import Home
    2. Add a URL to urlpatterns:  path('', Home.as_view(), name='home')
Including another URLconf
    1. Import the include() function: from django.urls import include, path
    2. Add a URL to urlpatterns:  path('blog/', include('blog.urls'))
"""
from django.contrib import admin
from django.urls import include, path
from products_app.views import (
    add_to_cart,
    cart_view,
    clear_cart,
    home_dashboard_view,
    product_detail_view,
    product_list_view,
    remove_from_cart,
    update_cart_item,
)

urlpatterns = [
    path('admin/', admin.site.urls),
    path('auth/' , include('auth_app.urls')),
    path('api/', include('products_app.urls')),
    path('analytics/', include('analytics_app.urls')),
    path('', home_dashboard_view, name='home'),
    path('shop/', product_list_view, name='shop'),
    path('products/', product_list_view, name='product_list'),
    # path('products/detail/', product_detail_view, name='product-detail-static'),
    path('products/<int:pk>/', product_detail_view, name='product-detail-page'),
    path('cart/', cart_view, name='cart'),
    path('cart/add/<int:product_id>/', add_to_cart, name='add-to-cart'),
    path('cart/update/<int:item_id>/', update_cart_item, name='update-cart-item'),
    path('cart/remove/<int:item_id>/', remove_from_cart, name='remove-from-cart'),
    path('cart/clear/', clear_cart, name='clear-cart'),
]
