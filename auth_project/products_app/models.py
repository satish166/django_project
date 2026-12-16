from datetime import timedelta
from decimal import Decimal
from django.conf import settings
from django.core.validators import MinValueValidator
from django.db import models
from django.utils import timezone


class Category(models.Model):
    name = models.CharField(max_length=100)
    slug = models.SlugField(max_length=100)

    def __str__(self):
        return self.name


class Product(models.Model):
    category = models.ForeignKey(
        Category,
        on_delete=models.CASCADE,
        related_name='products',
    )
    name = models.CharField(max_length=100)
    price = models.DecimalField(max_digits=10, decimal_places=2)
    cost_price = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    description = models.TextField()
    image = models.URLField(blank=True, null=True)
    stock = models.PositiveIntegerField(default=0)
    available = models.BooleanField(default=True)

    def __str__(self):
        return self.name


# Cart Model
class CartItem(models.Model):
    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='cart_items',
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
    )
    quantity = models.PositiveIntegerField(default=1)
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'product')

    def __str__(self):
        return f"{self.user} - {self.product.name}"


class WishlistItem(models.Model):
    """Saved catalog Product bookmarked in an authenticated user's wishlist."""

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='wishlist_items',
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='wishlisted_by',
    )
    added_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('user', 'product')
        ordering = ['-added_at', '-id']

    def __str__(self):
        return f"{self.user} - {self.product.name} (Wishlist)"


class Order(models.Model):
    """Completed or in-progress customer order tracked for storefront and analytics."""

    STATUS_PENDING = 'pending'
    STATUS_CONFIRMED = 'confirmed'
    STATUS_SHIPPED = 'shipped'
    STATUS_DELIVERED = 'delivered'
    STATUS_COMPLETED = 'completed'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'Pending'),
        (STATUS_CONFIRMED, 'Confirmed'),
        (STATUS_SHIPPED, 'Shipped'),
        (STATUS_DELIVERED, 'Delivered'),
        (STATUS_COMPLETED, 'Completed'),
        (STATUS_CANCELLED, 'Cancelled'),
    ]

    PAYMENT_COD = 'cod'
    PAYMENT_ONLINE = 'online'
    PAYMENT_METHOD_CHOICES = [
        (PAYMENT_COD, 'Cash on Delivery'),
        (PAYMENT_ONLINE, 'Online Payment'),
    ]

    OUTCOME_UNKNOWN = ''
    OUTCOME_DELIVERED = 'delivered'
    OUTCOME_DELIVERY_FAILURE = 'delivery_failure'
    OUTCOME_ORDINARY_CANCEL = 'ordinary_cancel'
    DELIVERY_OUTCOME_CHOICES = [
        (OUTCOME_UNKNOWN, 'Not Recorded'),
        (OUTCOME_DELIVERED, 'Delivered Successfully'),
        (OUTCOME_DELIVERY_FAILURE, 'Delivery Failure (Refused / Unreachable)'),
        (OUTCOME_ORDINARY_CANCEL, 'Ordinary Cancellation'),
    ]

    user = models.ForeignKey(
        settings.AUTH_USER_MODEL,
        on_delete=models.CASCADE,
        related_name='orders',
    )
    order_number = models.CharField(max_length=32, unique=True)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_COMPLETED,
        db_index=True,
    )
    payment_method = models.CharField(
        max_length=20,
        choices=PAYMENT_METHOD_CHOICES,
        default=PAYMENT_COD,
        db_index=True,
    )
    shipping_name = models.CharField(max_length=150, blank=True, default='')
    shipping_phone = models.CharField(max_length=20, blank=True, default='')
    shipping_address_line1 = models.CharField(max_length=255, blank=True, default='')
    shipping_address_line2 = models.CharField(max_length=255, blank=True, default='')
    shipping_city = models.CharField(max_length=100, blank=True, default='')
    shipping_state = models.CharField(max_length=100, blank=True, default='')
    shipping_pincode = models.CharField(max_length=20, blank=True, default='')
    order_notes = models.TextField(blank=True, default='')
    estimated_delivery_date = models.DateField(null=True, blank=True)
    delivered_at = models.DateTimeField(null=True, blank=True) 
    cod_failure_probability = models.DecimalField(
        max_digits=5,
        decimal_places=2,
        null=True,
        blank=True,
        help_text='Predicted COD delivery failure probability percentage (0.00 - 100.00).',
    )
    cod_risk_label = models.CharField(
        max_length=32,
        blank=True,
        default='',
        help_text='Model risk prediction label for COD orders.',
    )
    is_flagged_high_risk = models.BooleanField(
        default=False,
        db_index=True,
        help_text='Flagged for manual verification before dispatching COD order.',
    )
    delivery_outcome = models.CharField(
        max_length=32,
        choices=DELIVERY_OUTCOME_CHOICES,
        blank=True,
        default=OUTCOME_UNKNOWN,
        db_index=True,
        help_text='Actual or synthetic delivery outcome for model feedback.',
    )
    total_amount = models.DecimalField(
        max_digits=12,
        decimal_places=2,
        default=Decimal('0.00'),
    )
    created_at = models.DateTimeField(default=timezone.now, db_index=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['-created_at', '-id']

    def recalculate_total(self, save=True):
        """Recompute total_amount from all attached OrderItem rows."""
        total = sum(
            (item.unit_price * item.quantity for item in self.items.all()),
            Decimal('0.00'),
        )
        self.total_amount = total
        if save:
            self.save(update_fields=['total_amount'])
        return total

    @property
    def can_edit(self):
        """Only pending orders can be edited by the customer."""
        return self.status == self.STATUS_PENDING

    @property
    def can_cancel(self):
        """Pending and confirmed orders can be cancelled before shipping."""
        return self.status in {self.STATUS_PENDING, self.STATUS_CONFIRMED}

    @property
    def is_cancelled(self):
        return self.status == self.STATUS_CANCELLED

    @property
    def formatted_shipping_address(self):
        parts = []
        if self.shipping_address_line1:
            parts.append(self.shipping_address_line1.strip())
        if self.shipping_address_line2:
            parts.append(self.shipping_address_line2.strip())
        city_state = ', '.join(
            part for part in [self.shipping_city.strip(), self.shipping_state.strip()] if part
        )
        if self.shipping_pincode:
            city_state = (
                f'{city_state} - {self.shipping_pincode.strip()}'
                if city_state
                else self.shipping_pincode.strip()
            )
        if city_state:
            parts.append(city_state)
        return ', '.join(part for part in parts if part)

    @property
    def tracking_steps(self):
        """Return sequential fulfillment steps and active state for order tracking UI."""
        stage_order = {
            self.STATUS_PENDING: 0,
            self.STATUS_CONFIRMED: 1,
            self.STATUS_SHIPPED: 2,
            self.STATUS_DELIVERED: 3,
            self.STATUS_COMPLETED: 3,
        }
        current_idx = stage_order.get(self.status, -1)
        stages = [
            ('pending', 'Order Placed', 'bi-receipt'),
            ('confirmed', 'Confirmed', 'bi-patch-check'),
            ('shipped', 'Shipped', 'bi-truck'),
            ('delivered', 'Delivered', 'bi-box2-heart'),
        ]
        return [
            {
                'key': key,
                'label': label,
                'icon': icon,
                'is_done': current_idx >= idx,
                'is_current': current_idx == idx,
            }
            for idx, (key, label, icon) in enumerate(stages)
        ]

    def __str__(self):
        return f"{self.order_number} ({self.status})"


class OrderItem(models.Model):
    """Line item inside an Order with unit selling price and unit cost snapshots."""

    order = models.ForeignKey(
        Order,
        on_delete=models.CASCADE,
        related_name='items',
    )
    product = models.ForeignKey(
        Product,
        on_delete=models.CASCADE,
        related_name='order_items',
    )
    quantity = models.PositiveIntegerField(default=1)
    unit_price = models.DecimalField(max_digits=10, decimal_places=2)
    unit_cost = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        default=Decimal('0.00'),
    )

    @property
    def line_revenue(self):
        return self.unit_price * self.quantity

    @property
    def line_cost(self):
        return self.unit_cost * self.quantity

    @property
    def line_profit(self):
        return (self.unit_price - self.unit_cost) * self.quantity

    def __str__(self):
        return f"{self.order.order_number} - {self.product.name} x {self.quantity}"


class TrendingSettings(models.Model):
    """Singleton admin configuration controlling scheduled trending product refreshes."""

    SCOPE_COMPLETED_AND_DELIVERED = 'completed_and_delivered'
    SCOPE_COMPLETED_ONLY = 'completed_only'
    SCOPE_ALL_NON_CANCELLED = 'all_non_cancelled'
    SCOPE_CHOICES = [
        (SCOPE_COMPLETED_AND_DELIVERED, 'Completed + Delivered'),
        (SCOPE_COMPLETED_ONLY, 'Completed Only'),
        (SCOPE_ALL_NON_CANCELLED, 'All Non-Cancelled Orders'),
    ]

    is_enabled = models.BooleanField(
        default=True,
        help_text='Enable automatic refresh when the cron job runs.',
    )
    refresh_interval_minutes = models.PositiveIntegerField(
        default=60,
        validators=[MinValueValidator(1)],
        help_text='Refresh interval in minutes (e.g. 15, 60 = 1 hr, 360 = 6 hrs, 1440 = 24 hrs).',
    )
    max_products = models.PositiveIntegerField(
        default=4,
        validators=[MinValueValidator(1)],
        help_text='Number of trending products displayed on Dashboard and Shop.',
    )
    status_scope = models.CharField(
        max_length=32,
        choices=SCOPE_CHOICES,
        default=SCOPE_COMPLETED_AND_DELIVERED,
        help_text='Which order statuses contribute to trending product sales counts.',
    )
    last_refreshed_at = models.DateTimeField(null=True, blank=True)
    next_refresh_at = models.DateTimeField(null=True, blank=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        verbose_name = 'Trending Settings'
        verbose_name_plural = 'Trending Settings'

    @classmethod
    def get_solo(cls):
        obj, _ = cls.objects.get_or_create(pk=1)
        return obj

    def is_due(self, now=None):
        if not self.is_enabled:
            return False
        current = now or timezone.now()
        return self.next_refresh_at is None or current >= self.next_refresh_at

    def save(self, *args, **kwargs):
        self.pk = 1
        if self.last_refreshed_at is not None:
            self.next_refresh_at = self.last_refreshed_at + timedelta(
                minutes=max(1, int(self.refresh_interval_minutes or 1))
            )
        super().save(*args, **kwargs)

    def __str__(self):
        state = 'Enabled' if self.is_enabled else 'Paused'
        return f"Trending Settings ({state}, every {self.refresh_interval_minutes} min)"


class TrendingProduct(models.Model):
    """Materialized snapshot of trending products refreshed by cron or manual Admin trigger."""

    product = models.OneToOneField(
        Product,
        on_delete=models.CASCADE,
        related_name='trending_snapshot',
    )
    rank = models.PositiveIntegerField(db_index=True)
    total_sold = models.PositiveIntegerField(default=0)
    refreshed_at = models.DateTimeField()

    class Meta:
        ordering = ['rank', 'id']
        verbose_name = 'Trending Product Snapshot'
        verbose_name_plural = 'Trending Products Snapshot'

    def __str__(self):
        return f"#{self.rank} {self.product.name} ({self.total_sold} sold)"