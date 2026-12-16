from django.db import models

# Create your models here.
class WebsiteSettings(models.Model):
    site_name = models.CharField(max_length=100, default='Verve Store')
    logo_url = models.URLField(null=True, blank=True)

    header_enabled = models.BooleanField(default=True)
    footer_enabled = models.BooleanField(default=True)

    footer_description = models.TextField(blank=True)
    copyright_text = models.CharField(
        max_length=255,
        default="© 2026 Verve Store. All rights reserved."
    )

    updated_at = models.DateTimeField(auto_now=True)
    
    class Meta:
        verbose_name = "Website Settings"
        verbose_name_plural = "Website Settings" 

    def save(self, *args, **kwargs):
        self.pk = 1
        super().save(*args, **kwargs)
        
    def delete(self, *args, **kwargs):
        pass
    
    def __str__(self):
        return self.site_name 
    
    
    
class NavigationItem(models.Model):
    title = models.CharField(max_length=100)
    url = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order"]
        verbose_name = "Header Menu Item"

    def __str__(self):
        return self.title


class FooterColumn(models.Model):
    title = models.CharField(max_length=100)
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order"]
        verbose_name = "Footer Column"

    def __str__(self):
        return self.title


class FooterLink(models.Model):
    column = models.ForeignKey(
        FooterColumn,
        on_delete=models.CASCADE,
        related_name="links"
    )

    title = models.CharField(max_length=100)
    url = models.CharField(max_length=255)
    order = models.PositiveIntegerField(default=0)
    is_active = models.BooleanField(default=True)

    class Meta:
        ordering = ["order"]

    def __str__(self):
        return self.title

    