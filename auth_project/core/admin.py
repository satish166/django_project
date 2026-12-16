from django.contrib import admin

# Register your models here.
from .models import WebsiteSettings, NavigationItem, FooterColumn, FooterLink


@admin.register(WebsiteSettings)
class WebsiteSettingsAdmin(admin.ModelAdmin):
    list_display = ("site_name", "header_enabled", "footer_enabled", "updated_at")
    
    def has_add_permission(self, request):
        return not WebsiteSettings.objects.exists()
    
    def has_delete_permission(self, request, obj=None):
        return False
    

@admin.register(NavigationItem)
class NavigationItemAdmin(admin.ModelAdmin):
    list_display = ("title", "url", "order", "is_active")
    list_editable = ("order", "is_active")
    list_filter = ("is_active", )
    search_fields = ("title", )
    
    
class FooterLinkInline(admin.TabularInline):
    model = FooterLink
    extra = 1


@admin.register(FooterColumn)
class FooterColumnAdmin(admin.ModelAdmin):
    list_display = ("title", "order", "is_active")
    list_editable = ("order", "is_active")
    inlines = [FooterLinkInline]


@admin.register(FooterLink)
class FooterLinkAdmin(admin.ModelAdmin):
    list_display = ("title", "column", "url", "order", "is_active")
    list_filter = ("column", "is_active")
    list_editable = ("order", "is_active")
    search_fields = ("title", "url")