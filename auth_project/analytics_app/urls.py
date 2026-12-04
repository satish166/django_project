from django.urls import path

from .views import sales_overview_view

app_name = 'analytics'

urlpatterns = [
    path('', sales_overview_view, name='sales-overview'),
]
