from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from analytics_app.models import Expense
from products_app.models import Category, Order, OrderItem, Product


class AnalyticsFoundationTests(TestCase):
    def test_order_totals_and_item_profit_properties(self):
        User = get_user_model()
        user = User.objects.create_user(
            username='analytics_user',
            email='analytics@example.com',
            password='StrongPassword123!',
        )
        category = Category.objects.create(name='Tech', slug='tech')
        product = Product.objects.create(
            category=category,
            name='USB Hub',
            price=Decimal('1000.00'),
            cost_price=Decimal('600.00'),
            description='Aluminum USB-C hub',
            stock=10,
        )
        order = Order.objects.create(
            user=user,
            order_number='ORD-TEST-001',
            status=Order.STATUS_COMPLETED,
        )
        item = OrderItem.objects.create(
            order=order,
            product=product,
            quantity=2,
            unit_price=product.price,
            unit_cost=product.cost_price,
        )
        total = order.recalculate_total()

        self.assertEqual(total, Decimal('2000.00'))
        self.assertEqual(order.total_amount, Decimal('2000.00'))
        self.assertEqual(item.line_revenue, Decimal('2000.00'))
        self.assertEqual(item.line_cost, Decimal('1200.00'))
        self.assertEqual(item.line_profit, Decimal('800.00'))

    def test_expense_and_idempotent_seed_command(self):
        Expense.objects.create(
            title='Ad Campaign',
            category=Expense.CATEGORY_MARKETING,
            amount=Decimal('500.00'),
            incurred_on=timezone.localdate(),
        )
        self.assertEqual(Expense.objects.count(), 1)

        call_command('seed_analytics_data')
        first_orders = Order.objects.count()
        first_expenses = Expense.objects.count()
        first_products = Product.objects.count()

        self.assertGreater(first_orders, 20)
        self.assertGreater(first_expenses, 30)
        self.assertGreaterEqual(first_products, 8)

        # Re-running without --reset should not duplicate records
        call_command('seed_analytics_data')
        self.assertEqual(Order.objects.count(), first_orders)
        self.assertEqual(Expense.objects.count(), first_expenses)
        self.assertEqual(Product.objects.count(), first_products)


class SalesOverviewDashboardTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.alice = User.objects.create_user(
            username='alice',
            email='alice@example.com',
            full_name='Alice Verma',
            password='StrongPassword123!',
        )
        self.bob = User.objects.create_user(
            username='bob',
            email='bob@example.com',
            full_name='Bob Singh',
            password='StrongPassword123!',
        )
        self.category = Category.objects.create(name='Electronics', slug='electronics')
        self.product = Product.objects.create(
            category=self.category,
            name='Studio Headphones',
            price=Decimal('2000.00'),
            cost_price=Decimal('1100.00'),
            description='Wired studio monitor headphones',
            stock=15,
        )

    def test_empty_dashboard_renders_zero_metrics(self):
        res = self.client.get(reverse('analytics:sales-overview'))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.context['total_revenue'], Decimal('0.00'))
        self.assertEqual(res.context['total_units_sold'], 0)
        self.assertEqual(res.context['total_orders'], 0)
        self.assertEqual(res.context['avg_order_value'], Decimal('0.00'))
        self.assertContains(res, 'Sales Overview Dashboard')

    def test_dashboard_metrics_and_date_range_filtering(self):
        now = timezone.now()

        # Recent completed order (Alice): 2 x 2000 = 4000 rev, 2200 cost, 1800 gross profit
        o1 = Order.objects.create(
            user=self.alice,
            order_number='ORD-101',
            status=Order.STATUS_COMPLETED,
            created_at=now - timedelta(days=5),
        )
        OrderItem.objects.create(
            order=o1,
            product=self.product,
            quantity=2,
            unit_price=Decimal('2000.00'),
            unit_cost=Decimal('1100.00'),
        )
        o1.recalculate_total()

        # Old completed order (Bob, 60 days ago): 1 x 2000 = 2000 rev, 1100 cost, 900 gross profit
        o2 = Order.objects.create(
            user=self.bob,
            order_number='ORD-102',
            status=Order.STATUS_COMPLETED,
            created_at=now - timedelta(days=60),
        )
        OrderItem.objects.create(
            order=o2,
            product=self.product,
            quantity=1,
            unit_price=Decimal('2000.00'),
            unit_cost=Decimal('1100.00'),
        )
        o2.recalculate_total()

        # Pending & Cancelled orders should NOT count toward completed revenue/orders
        o_pending = Order.objects.create(
            user=self.bob,
            order_number='ORD-103',
            status=Order.STATUS_PENDING,
            created_at=now - timedelta(days=2),
        )
        OrderItem.objects.create(
            order=o_pending,
            product=self.product,
            quantity=5,
            unit_price=Decimal('2000.00'),
            unit_cost=Decimal('1100.00'),
        )
        o_pending.recalculate_total()

        Expense.objects.create(
            title='Ads',
            category=Expense.CATEGORY_MARKETING,
            amount=Decimal('500.00'),
            incurred_on=timezone.localdate() - timedelta(days=3),
        )

        # All Time check
        res_all = self.client.get(reverse('analytics:sales-overview'))
        self.assertEqual(res_all.status_code, 200)
        self.assertEqual(res_all.context['total_revenue'], Decimal('6000.00'))
        self.assertEqual(res_all.context['total_units_sold'], 3)
        self.assertEqual(res_all.context['gross_profit'], Decimal('2700.00'))
        self.assertEqual(res_all.context['operating_expenses'], Decimal('500.00'))
        self.assertEqual(res_all.context['net_profit'], Decimal('2200.00'))
        self.assertEqual(res_all.context['total_orders'], 2)
        self.assertEqual(res_all.context['all_orders_count'], 3)
        self.assertEqual(res_all.context['total_customers'], 2)
        self.assertEqual(res_all.context['avg_order_value'], Decimal('3000.00'))
        self.assertContains(res_all, 'ORD-101')
        self.assertContains(res_all, '₹6000.00')

        # Last 30 days should exclude o2 (60 days ago)
        res_30d = self.client.get(reverse('analytics:sales-overview'), {'range': '30d'})
        self.assertEqual(res_30d.status_code, 200)
        self.assertEqual(res_30d.context['active_range'], '30d')
        self.assertEqual(res_30d.context['total_revenue'], Decimal('4000.00'))
        self.assertEqual(res_30d.context['total_orders'], 1)
        self.assertEqual(res_30d.context['total_customers'], 1)
        self.assertEqual(res_30d.context['avg_order_value'], Decimal('4000.00'))

        # Invalid range safely falls back to 'all'
        res_invalid = self.client.get(reverse('analytics:sales-overview'), {'range': 'bogus'})
        self.assertEqual(res_invalid.context['active_range'], 'all')
