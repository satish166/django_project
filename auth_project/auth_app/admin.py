from django.contrib import admin
from .models import Address, EmailOTP, User, UserProfile

admin.site.register(User)
admin.site.register(UserProfile)
admin.site.register(EmailOTP)


@admin.register(Address)
class AddressAdmin(admin.ModelAdmin):
    list_display = ('full_name', 'user', 'label', 'city', 'state', 'pincode', 'is_default')
    list_filter = ('label', 'is_default', 'state')
    search_fields = ('full_name', 'phone', 'address_line1', 'city', 'pincode', 'user__email')


