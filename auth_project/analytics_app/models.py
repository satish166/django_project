from django.db import models
from django.utils import timezone


class Expense(models.Model):
    """Store operating expense record used for profit and margin analytics."""

    CATEGORY_MARKETING = 'marketing'
    CATEGORY_SHIPPING = 'shipping'
    CATEGORY_PACKAGING = 'packaging'
    CATEGORY_OPERATIONS = 'operations'
    CATEGORY_SOFTWARE = 'software'
    CATEGORY_OTHER = 'other'
    CATEGORY_CHOICES = [
        (CATEGORY_MARKETING, 'Marketing & Ads'),
        (CATEGORY_SHIPPING, 'Shipping & Logistics'),
        (CATEGORY_PACKAGING, 'Packaging & Supplies'),
        (CATEGORY_OPERATIONS, 'Operations & Rent'),
        (CATEGORY_SOFTWARE, 'Software & Tools'),
        (CATEGORY_OTHER, 'Other'),
    ]

    title = models.CharField(max_length=150)
    category = models.CharField(
        max_length=30,
        choices=CATEGORY_CHOICES,
        default=CATEGORY_OPERATIONS,
        db_index=True,
    )
    amount = models.DecimalField(max_digits=12, decimal_places=2)
    incurred_on = models.DateField(default=timezone.localdate, db_index=True)
    notes = models.TextField(blank=True)
    created_at = models.DateTimeField(auto_now_add=True)

    class Meta:
        ordering = ['-incurred_on', '-id']

    def __str__(self):
        return f"{self.title} (₹{self.amount})"
