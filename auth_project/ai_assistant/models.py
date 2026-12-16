from django.conf import settings
from django.db import models


class Conversation(models.Model):
    """Persistent chat conversation isolated per authenticated user or guest session."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        null=True,
        blank=True,
        related_name='ai_conversations',
    )
    session_key = models.CharField(max_length=64, blank=True, default='', db_index=True)
    title = models.CharField(max_length=120, blank=True, default='Shopping Chat')
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-updated_at', '-id']

    def __str__(self):
        owner = self.user.email if self.user_id else f'guest:{self.session_key[:8]}'
        return f'{owner} - {self.title}'


class ChatMessage(models.Model):
    """Single message persisted within a Conversation."""

    ROLE_USER = 'user'
    ROLE_ASSISTANT = 'assistant'
    ROLE_CHOICES = [
        (ROLE_USER, 'User'),
        (ROLE_ASSISTANT, 'Assistant'),
    ]

    ACTION_PENDING = 'pending'
    ACTION_APPLIED = 'applied'
    ACTION_CANCELLED = 'cancelled'

    conversation = models.ForeignKey(
        Conversation,
        on_delete=models.CASCADE,
        related_name='messages',
    )
    role = models.CharField(max_length=16, choices=ROLE_CHOICES)
    content = models.TextField()
    products_json = models.JSONField(default=list, blank=True)
    pending_action_json = models.JSONField(null=True, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['created_at', 'id']

    def __str__(self):
        return f'[{self.role}] {self.content[:50]}'


class AgentIdempotencyKey(models.Model):
    """Store idempotent POST /api/agent/orders/ results per user for 24 hours."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='agent_idempotency_keys',
    )
    key = models.CharField(max_length=64)
    request_hash = models.CharField(max_length=64)
    response_json = models.JSONField()
    order = models.ForeignKey(
        'products_app.Order',
        on_delete=models.SET_NULL,
        null=True,
        blank=True,
        related_name='agent_idempotency_keys',
    )
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(fields=['user', 'key'], name='uniq_agent_idem_user_key'),
        ]
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.user_id}:{self.key[:16]}'


class AgentAuditLog(models.Model):
    """Immutable audit record for every staff write executed via /api/agent/admin/*."""

    actor = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.SET_NULL,
        null=True,
        related_name='agent_audit_logs',
    )
    action = models.CharField(max_length=64, db_index=True)
    object_id = models.CharField(max_length=64, blank=True, default='')
    before_json = models.JSONField(null=True, blank=True)
    after_json = models.JSONField(null=True, blank=True)
    reason = models.CharField(max_length=255, blank=True, default='')
    created_at = models.DateTimeField(auto_now_add=True, db_index=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def __str__(self):
        return f'{self.action} #{self.object_id} by {self.actor_id}'
