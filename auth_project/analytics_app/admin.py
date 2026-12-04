from django.contrib import admin
from .models import Expense


@admin.register(Expense)
class ExpenseAdmin(admin.ModelAdmin):
    list_display = ('id', 'title', 'category', 'amount', 'incurred_on')
    list_filter = ('category', 'incurred_on')
    search_fields = ('title', 'notes')
