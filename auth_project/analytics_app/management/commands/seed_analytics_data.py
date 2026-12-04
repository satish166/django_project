from datetime import date, datetime, time, timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management.base import BaseCommand
from django.db import transaction
from django.utils import timezone

from analytics_app.models import Expense
from products_app.models import Category, Order, OrderItem, Product

SEED_ORDER_PREFIX = 'ORD-SEED-'
SEED_EXPENSE_PREFIX = '[Seed] '

DEMO_CUSTOMERS = [
    ('demo_ananya', 'Ananya Sharma', 'ananya.demo@verve.local'),
    ('demo_rohan', 'Rohan Verma', 'rohan.demo@verve.local'),
    ('demo_priya', 'Priya Nair', 'priya.demo@verve.local'),
    ('demo_kabir', 'Kabir Mehta', 'kabir.demo@verve.local'),
    ('demo_meera', 'Meera Iyer', 'meera.demo@verve.local'),
    ('demo_arjun', 'Arjun Kapoor', 'arjun.demo@verve.local'),
    ('demo_nisha', 'Nisha Patel', 'nisha.demo@verve.local'),
]

BASE_PRODUCTS = [
    {
        'name': 'Ceramic Coffee Mug',
        'category_name': 'Home & Living',
        'category_slug': 'home-living',
        'price': Decimal('499.00'),
        'cost_price': Decimal('210.00'),
        'stock': 25,
        'description': 'Matte stoneware mug crafted for everyday warmth.',
    },
    {
        'name': 'Wooden Desk Organizer',
        'category_name': 'Home & Living',
        'category_slug': 'home-living',
        'price': Decimal('799.00'),
        'cost_price': Decimal('390.00'),
        'stock': 10,
        'description': 'Handcrafted walnut organizer for pens, notes, and cables.',
    },
    {
        'name': 'Wireless Headphones',
        'category_name': 'Electronics',
        'category_slug': 'electronics',
        'price': Decimal('1999.00'),
        'cost_price': Decimal('1080.00'),
        'stock': 20,
        'description': 'Crisp wireless audio with cushioned comfort and USB-C fast charging.',
    },
    {
        'name': 'Laptop Stand',
        'category_name': 'Workspace',
        'category_slug': 'workspace',
        'price': Decimal('999.00'),
        'cost_price': Decimal('510.00'),
        'stock': 16,
        'description': 'Ergonomic aluminum stand for clean desk posture.',
    },
    {
        'name': 'Leather Wallet',
        'category_name': 'Accessories',
        'category_slug': 'accessories',
        'price': Decimal('599.00'),
        'cost_price': Decimal('290.00'),
        'stock': 43,
        'description': 'Slim stitched full-grain leather cardholder wallet.',
    },
    {
        'name': 'Mechanical Keyboard',
        'category_name': 'Electronics',
        'category_slug': 'electronics',
        'price': Decimal('2499.00'),
        'cost_price': Decimal('1420.00'),
        'stock': 14,
        'description': 'Compact wireless mechanical keyboard with tactile switches.',
    },
    {
        'name': 'Wool Desk Mat',
        'category_name': 'Workspace',
        'category_slug': 'workspace',
        'price': Decimal('649.00'),
        'cost_price': Decimal('310.00'),
        'stock': 22,
        'description': 'Minimal felt desk mat for quiet keyboard and mouse glide.',
    },
    {
        'name': 'Insulated Travel Flask',
        'category_name': 'Accessories',
        'category_slug': 'accessories',
        'price': Decimal('899.00'),
        'cost_price': Decimal('460.00'),
        'stock': 18,
        'description': 'Double-wall stainless flask keeping beverages hot or cold.',
    },
]


def _shift_months(base_date, months_back):
    """Return a date shifted backward by months_back months, clamped to day 28."""
    total_months = (base_date.year * 12 + (base_date.month - 1)) - months_back
    year, zero_month = divmod(total_months, 12)
    month = zero_month + 1
    day = min(base_date.day, 28)
    return date(year, month, day)


def _aware_dt(target_date, hour=14, minute=30):
    naive = datetime.combine(target_date, time(hour=hour, minute=minute))
    return timezone.make_aware(naive, timezone.get_current_timezone())


class Command(BaseCommand):
    help = 'Seed realistic orders, product cost prices, customers, and expenses for analytics.'

    def add_arguments(self, parser):
        parser.add_argument(
            '--reset',
            action='store_true',
            help='Delete previously seeded ORD-SEED-* orders and [Seed] expenses before reseeding.',
        )

    @transaction.atomic
    def handle(self, *args, **options):
        if options['reset']:
            Order.objects.filter(order_number__startswith=SEED_ORDER_PREFIX).delete()
            Expense.objects.filter(title__startswith=SEED_EXPENSE_PREFIX).delete()

        self._ensure_products()
        customers = self._ensure_customers()
        products = {p.name: p for p in Product.objects.select_related('category').all()}

        today = timezone.localdate()
        orders_created = self._seed_orders(today, customers, products)
        expenses_created = self._seed_expenses(today)

        self.stdout.write(
            self.style.SUCCESS(
                f'Analytics seed ready: {orders_created} new order(s), '
                f'{expenses_created} new expense(s), '
                f'{Order.objects.count()} total orders in DB.'
            )
        )

    def _ensure_products(self):
        for item in BASE_PRODUCTS:
            category, _ = Category.objects.get_or_create(
                slug=item['category_slug'],
                defaults={'name': item['category_name']},
            )
            product, created = Product.objects.get_or_create(
                name=item['name'],
                defaults={
                    'category': category,
                    'price': item['price'],
                    'cost_price': item['cost_price'],
                    'stock': item['stock'],
                    'description': item['description'],
                    'available': True,
                },
            )
            if not created and product.cost_price == Decimal('0.00'):
                product.cost_price = item['cost_price']
                product.save(update_fields=['cost_price'])

    def _ensure_customers(self):
        User = get_user_model()
        customers = {}
        for username, full_name, email in DEMO_CUSTOMERS:
            user, created = User.objects.get_or_create(
                username=username,
                defaults={
                    'email': email,
                    'full_name': full_name,
                    'is_active': True,
                },
            )
            if created:
                user.set_unusable_password()
                user.save(update_fields=['password'])
            customers[username] = user
        return customers

    def _seed_orders(self, today, customers, products):
        # (suffix, months_back, day_offset, customer_key, status, [(product_name, qty), ...])
        order_specs = [
            # Two years ago (for multi-year comparison)
            ('001', 24, -4, 'demo_ananya', Order.STATUS_COMPLETED, [('Ceramic Coffee Mug', 2), ('Leather Wallet', 1)]),
            ('002', 23, 3, 'demo_rohan', Order.STATUS_COMPLETED, [('Laptop Stand', 1), ('Wool Desk Mat', 1)]),
            ('003', 21, -2, 'demo_priya', Order.STATUS_COMPLETED, [('Wireless Headphones', 1)]),
            # Last year across quarters
            ('004', 18, 2, 'demo_ananya', Order.STATUS_COMPLETED, [('Mechanical Keyboard', 1), ('Wool Desk Mat', 1)]),
            ('005', 16, -3, 'demo_rohan', Order.STATUS_COMPLETED, [('Wireless Headphones', 2)]),
            ('006', 15, 4, 'demo_kabir', Order.STATUS_COMPLETED, [('Laptop Stand', 2), ('Ceramic Coffee Mug', 3)]),
            ('007', 14, -1, 'demo_priya', Order.STATUS_COMPLETED, [('Wooden Desk Organizer', 2), ('Leather Wallet', 1)]),
            ('008', 13, 5, 'demo_meera', Order.STATUS_COMPLETED, [('Mechanical Keyboard', 1), ('Laptop Stand', 1)]),
            # Last 12 months (monthly & daily trends)
            ('009', 11, -3, 'demo_ananya', Order.STATUS_COMPLETED, [('Wireless Headphones', 1), ('Ceramic Coffee Mug', 2)]),
            ('010', 10, 2, 'demo_rohan', Order.STATUS_COMPLETED, [('Mechanical Keyboard', 2)]),
            ('011', 9, -4, 'demo_kabir', Order.STATUS_COMPLETED, [('Laptop Stand', 2), ('Wooden Desk Organizer', 1)]),
            ('012', 8, 1, 'demo_priya', Order.STATUS_COMPLETED, [('Leather Wallet', 3), ('Ceramic Coffee Mug', 2)]),
            ('013', 7, -2, 'demo_meera', Order.STATUS_COMPLETED, [('Wireless Headphones', 2), ('Wool Desk Mat', 2)]),
            ('014', 6, 3, 'demo_ananya', Order.STATUS_COMPLETED, [('Mechanical Keyboard', 1), ('Laptop Stand', 2)]),
            ('015', 5, -5, 'demo_rohan', Order.STATUS_COMPLETED, [('Ceramic Coffee Mug', 4), ('Wooden Desk Organizer', 1)]),
            ('016', 5, 4, 'demo_kabir', Order.STATUS_CANCELLED, [('Wireless Headphones', 1)]),
            ('017', 4, -2, 'demo_priya', Order.STATUS_COMPLETED, [('Wireless Headphones', 2), ('Leather Wallet', 1)]),
            ('018', 4, 5, 'demo_ananya', Order.STATUS_COMPLETED, [('Laptop Stand', 3)]),
            ('019', 3, -3, 'demo_rohan', Order.STATUS_COMPLETED, [('Mechanical Keyboard', 2), ('Wool Desk Mat', 2)]),
            ('020', 3, 2, 'demo_meera', Order.STATUS_COMPLETED, [('Ceramic Coffee Mug', 3), ('Insulated Travel Flask', 1)]),
            ('021', 2, -4, 'demo_kabir', Order.STATUS_COMPLETED, [('Wireless Headphones', 3)]),
            ('022', 2, 3, 'demo_ananya', Order.STATUS_COMPLETED, [('Wooden Desk Organizer', 2), ('Laptop Stand', 1)]),
            ('023', 1, -6, 'demo_priya', Order.STATUS_COMPLETED, [('Mechanical Keyboard', 2), ('Leather Wallet', 2)]),
            ('024', 1, 1, 'demo_rohan', Order.STATUS_COMPLETED, [('Wireless Headphones', 2), ('Ceramic Coffee Mug', 2)]),
            # Current month & recent days (including 1-time/new customers)
            ('025', 0, -18, 'demo_arjun', Order.STATUS_COMPLETED, [('Laptop Stand', 1), ('Wool Desk Mat', 1)]),
            ('026', 0, -14, 'demo_ananya', Order.STATUS_COMPLETED, [('Wireless Headphones', 2), ('Mechanical Keyboard', 1)]),
            ('027', 0, -10, 'demo_nisha', Order.STATUS_COMPLETED, [('Ceramic Coffee Mug', 2)]),
            ('028', 0, -7, 'demo_kabir', Order.STATUS_COMPLETED, [('Mechanical Keyboard', 1), ('Laptop Stand', 2)]),
            ('029', 0, -5, 'demo_meera', Order.STATUS_PENDING, [('Wireless Headphones', 1)]),
            ('030', 0, -3, 'demo_rohan', Order.STATUS_COMPLETED, [('Wireless Headphones', 1), ('Leather Wallet', 2)]),
            ('031', 0, -1, 'demo_priya', Order.STATUS_COMPLETED, [('Ceramic Coffee Mug', 3), ('Laptop Stand', 1)]),
            ('032', 0, 0, 'demo_ananya', Order.STATUS_COMPLETED, [('Mechanical Keyboard', 1), ('Insulated Travel Flask', 1)]),
        ]

        created_count = 0
        for suffix, months_back, day_offset, customer_key, status, line_items in order_specs:
            order_number = f'{SEED_ORDER_PREFIX}{suffix}'
            if Order.objects.filter(order_number=order_number).exists():
                continue

            if months_back == 0:
                order_date = today + timedelta(days=day_offset)
            else:
                base_date = _shift_months(today, months_back)
                order_date = base_date + timedelta(days=day_offset)

            order = Order.objects.create(
                user=customers[customer_key],
                order_number=order_number,
                status=status,
                created_at=_aware_dt(order_date, hour=11 + (int(suffix) % 8), minute=(int(suffix) * 7) % 60),
            )
            for product_name, qty in line_items:
                product = products[product_name]
                OrderItem.objects.create(
                    order=order,
                    product=product,
                    quantity=qty,
                    unit_price=product.price,
                    unit_cost=product.cost_price,
                )
            order.recalculate_total(save=True)
            created_count += 1

        return created_count

    def _seed_expenses(self, today):
        monthly_templates = [
            (Expense.CATEGORY_MARKETING, 'Meta & Search Ad Spend', Decimal('1250.00')),
            (Expense.CATEGORY_SHIPPING, 'Courier & Fulfillment', Decimal('680.00')),
            (Expense.CATEGORY_PACKAGING, 'Boxes & Protective Sleeves', Decimal('320.00')),
            (Expense.CATEGORY_SOFTWARE, 'Cloud & Store Hosting', Decimal('450.00')),
        ]
        # Seed expenses for the last 12 months plus 2 prior-year checkpoints
        month_offsets = list(range(0, 12)) + [15, 22]

        created_count = 0
        for months_back in month_offsets:
            target_date = _shift_months(today, months_back).replace(day=5)
            for category, label, base_amount in monthly_templates:
                title = f'{SEED_EXPENSE_PREFIX}{label} ({target_date.strftime("%b %Y")})'
                if Expense.objects.filter(title=title, incurred_on=target_date).exists():
                    continue
                # Slight natural month-to-month variation
                variation = Decimal((months_back % 4) * 75)
                Expense.objects.create(
                    title=title,
                    category=category,
                    amount=base_amount + variation,
                    incurred_on=target_date,
                    notes='Seeded operating expense for analytics reporting.',
                )
                created_count += 1

        return created_count
