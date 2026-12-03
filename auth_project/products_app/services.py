from decimal import Decimal
from django.utils.text import slugify

from .models import Category, Product


def get_or_create_category(name, slug=None):
    """Return a Category matched by slug or case-insensitive name, creating it if needed."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Category name cannot be empty.")

    resolved_slug = slugify(slug or clean_name)
    category = Category.objects.filter(slug=resolved_slug).first()
    if category is None:
        category = Category.objects.filter(name__iexact=clean_name).first()

    if category is not None:
        return category, False

    return Category.objects.create(name=clean_name, slug=resolved_slug), True


def create_or_update_product(
    *,
    name,
    category_name,
    price,
    description,
    stock=0,
    image=None,
    available=None,
):
    """Create or update a local catalog Product under the given category."""
    clean_name = name.strip()
    if not clean_name:
        raise ValueError("Product name cannot be empty.")

    parsed_price = Decimal(str(price))
    if parsed_price < 0:
        raise ValueError("Product price cannot be negative.")
    if stock < 0:
        raise ValueError("Product stock cannot be negative.")

    category, _ = get_or_create_category(category_name)
    is_available = True if available is None else bool(available)

    product, _ = Product.objects.update_or_create(
        name=clean_name,
        defaults={
            "category": category,
            "price": parsed_price,
            "description": description.strip(),
            "image": image,
            "stock": stock,
            "available": is_available,
        },
    )
    return product


def import_local_products(items):
    """Create or update multiple local Product records from an iterable of dicts."""
    imported = []
    for item in items:
        product = create_or_update_product(
            name=item["name"],
            category_name=item["category"],
            price=item["price"],
            description=item.get("description", ""),
            stock=item.get("stock", 0),
            image=item.get("image"),
            available=item.get("available"),
        )
        imported.append(product)
    return imported
