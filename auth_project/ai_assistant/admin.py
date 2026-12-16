from django.contrib import admin

from .models import AgentAuditLog, ChatMessage, Conversation


class ChatMessageInline(admin.TabularInline):
    model = ChatMessage
    extra = 0
    readonly_fields = ('role', 'content', 'created_at')
    fields = ('role', 'content', 'created_at')
    can_delete = False


@admin.register(Conversation)
class ConversationAdmin(admin.ModelAdmin):
    list_display = ('id', 'user', 'session_key', 'title', 'updated_at')
    search_fields = ('user__email', 'user__username', 'title', 'session_key')
    inlines = [ChatMessageInline]


@admin.register(AgentAuditLog)
class AgentAuditLogAdmin(admin.ModelAdmin):
    list_display = ('id', 'action', 'object_id', 'actor', 'reason', 'created_at')
    list_filter = ('action',)
    readonly_fields = ('actor', 'action', 'object_id', 'before_json', 'after_json', 'reason', 'created_at')
    search_fields = ('action', 'object_id', 'reason')

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False
