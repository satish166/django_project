from django.urls import path
from .views import (
    ProductListAPI,
    ProductDetailAPI,
    CategoryListCreateAPI,
    shop_view,
    add_to_cart
)


urlpatterns = [
    path('products/', ProductListAPI.as_view(), name='product-list'),
    path('products/<int:pk>/', ProductDetailAPI.as_view(), name='product-detail'),
    path('categories/', CategoryListCreateAPI.as_view(), name='category-list'),
    
    path('shop/', shop_view, name='shop'),
    path(
    'cart/add/<int:product_id>/',
    add_to_cart,
    name='add-to-cart'
    ),

]