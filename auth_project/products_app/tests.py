from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.urls import reverse

from .models import CartItem, Category, Order, OrderItem, Product
from .services import create_or_update_product, get_or_create_category, import_local_products
from .views import PLP_PAGE_SIZE


class ProductListingPageTests(TestCase):
    def setUp(self):
        self.electronics = Category.objects.create(name='Electronics', slug='electronics')
        self.apparel = Category.objects.create(name='Apparel', slug='apparel')
        self.empty_cat = Category.objects.create(name='Accessories', slug='accessories')

        self.p_under_500 = Product.objects.create(
            category=self.apparel,
            name='Cotton Tee',
            price=Decimal('499.99'),
            description='Soft everyday t-shirt',
            stock=10,
            available=True,
        )
        self.p_500 = Product.objects.create(
            category=self.apparel,
            name='Casual Shirt',
            price=Decimal('500.00'),
            description='Regular fit shirt',
            stock=0,
            available=True,
        )
        self.p_1000 = Product.objects.create(
            category=self.electronics,
            name='Desk Lamp',
            price=Decimal('1000.00'),
            description='LED workspace lamp',
            stock=4,
            available=True,
        )
        self.p_hidden = Product.objects.create(
            category=self.electronics,
            name='Hidden Prototype',
            price=Decimal('250.00'),
            description='Not published yet',
            stock=5,
            available=False,
        )

    def test_hero_and_sidebar_counts_exclude_unavailable_products(self):
        response = self.client.get(reverse('shop'))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['categories_count'], 3)
        self.assertEqual(response.context['total_products_count'], 3)

        categories_by_slug = {c.slug: c for c in response.context['categories']}
        self.assertEqual(categories_by_slug['electronics'].active_product_count, 1)
        self.assertEqual(categories_by_slug['apparel'].active_product_count, 2)
        self.assertEqual(categories_by_slug['accessories'].active_product_count, 0)

        self.assertNotContains(response, 'Hidden Prototype')
        self.assertNotContains(response, '₹Under ₹500')
        self.assertContains(response, 'Under ₹500')
        self.assertContains(response, '₹500 – ₹999')

    def test_price_presets_do_not_overlap(self):
        res_under = self.client.get(reverse('shop'), {'max_price': '499.99'})
        self.assertEqual(
            list(res_under.context['products']),
            [self.p_under_500],
        )
        self.assertEqual(res_under.context['active_price_preset'], 'under_500')

        res_mid = self.client.get(reverse('shop'), {'min_price': '500', 'max_price': '999.99'})
        self.assertEqual(
            list(res_mid.context['products']),
            [self.p_500],
        )
        self.assertEqual(res_mid.context['active_price_preset'], '500_999')

        res_high = self.client.get(reverse('shop'), {'min_price': '1000'})
        self.assertEqual(
            list(res_high.context['products']),
            [self.p_1000],
        )
        self.assertEqual(res_high.context['active_price_preset'], '1000_plus')

    def test_availability_and_search_filtering(self):
        res_in_stock = self.client.get(reverse('shop'), {'availability': 'in_stock'})
        self.assertEqual(
            list(res_in_stock.context['products']),
            [self.p_under_500, self.p_1000],
        )

        res_out_stock = self.client.get(reverse('shop'), {'availability': 'out_of_stock'})
        self.assertEqual(
            list(res_out_stock.context['products']),
            [self.p_500],
        )

        res_search = self.client.get(reverse('shop'), {'q': 'workspace'})
        self.assertEqual(
            list(res_search.context['products']),
            [self.p_1000],
        )

    def test_empty_state_rendered_when_no_matches(self):
        response = self.client.get(reverse('shop'), {'q': 'does-not-exist'})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.context['filtered_products_count'], 0)
        self.assertContains(response, 'id="empty-state"')
        self.assertContains(response, 'No matching products found')
        self.assertContains(response, 'id="reset-filters-btn"')
        self.assertContains(response, 'id="product-grid" class="product-grid" hidden')
        self.assertContains(response, 'id="pagination-nav" class="pagination-nav" aria-label="Product catalog pagination"\n        hidden')

    def test_server_side_pagination_sorting_and_ajax_partial(self):
        for i in range(PLP_PAGE_SIZE):
            Product.objects.create(
                category=self.electronics,
                name=f'Gadget {i:02d}',
                price=Decimal(str(100 + i)),
                description='Bulk test item',
                stock=3,
                available=True,
            )

        res_page_1 = self.client.get(reverse('shop'), {'sort': 'price_desc'})
        self.assertEqual(len(res_page_1.context['products']), PLP_PAGE_SIZE)
        self.assertEqual(res_page_1.context['products'][0], self.p_1000)

        res_page_2 = self.client.get(reverse('shop'), {'sort': 'price_desc', 'page': 2})
        self.assertEqual(len(res_page_2.context['products']), 3)
        self.assertEqual(res_page_2.context['page_obj'].number, 2)

        ajax_res = self.client.get(
            reverse('shop'),
            {'category': 'electronics', 'page': 1},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(ajax_res.status_code, 200)
        self.assertContains(ajax_res, 'id="catalog-results"')
        self.assertNotContains(ajax_res, '<!DOCTYPE html>')

        cat_res = self.client.get(reverse('shop'), {'category': 'apparel'})
        self.assertEqual(cat_res.status_code, 200)
        self.assertEqual(cat_res.context['filtered_products_count'], 2)


class LocalCatalogServicesTests(TestCase):
    def test_get_or_create_category_matches_slug_and_case(self):
        cat1, created1 = get_or_create_category('Home & Living')
        self.assertTrue(created1)
        self.assertEqual(cat1.slug, 'home-living')

        cat2, created2 = get_or_create_category('home & living')
        self.assertFalse(created2)
        self.assertEqual(cat1.id, cat2.id)

    def test_create_or_update_product_and_import_local_products(self):
        created = create_or_update_product(
            name='Studio Lamp',
            category_name='Workspace',
            price='1299.50',
            description='Warm LED task lamp',
            stock=0,
        )
        self.assertEqual(created.category.slug, 'workspace')
        self.assertEqual(created.price, Decimal('1299.50'))
        self.assertTrue(created.available)
        self.assertEqual(created.stock, 0)

        imported = import_local_products([
            {
                'name': 'Studio Lamp',
                'category': 'Workspace',
                'price': '1199.00',
                'description': 'Updated description',
                'stock': 8,
            },
            {
                'name': 'Canvas Tote',
                'category': 'Accessories',
                'price': '399.00',
                'description': 'Everyday carry tote',
                'stock': 15,
            },
        ])
        self.assertEqual(len(imported), 2)
        created.refresh_from_db()
        self.assertEqual(created.price, Decimal('1199.00'))
        self.assertEqual(created.stock, 8)

    def test_invalid_product_inputs_raise_value_error(self):
        with self.assertRaises(ValueError):
            create_or_update_product(
                name='   ',
                category_name='Workspace',
                price='100',
                description='Invalid',
            )
        with self.assertRaises(ValueError):
            create_or_update_product(
                name='Negative Price',
                category_name='Workspace',
                price='-5',
                description='Invalid',
            )


class HeaderCartAndPdpTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name='Gadgets', slug='gadgets')
        self.other_cat = Category.objects.create(name='Desk Gear', slug='desk-gear')

        self.product = Product.objects.create(
            category=self.category,
            name='Mechanical Keyboard',
            price=Decimal('2499.00'),
            description='Tactile wireless keyboard',
            stock=3,
            available=True,
        )

    def test_navbar_categories_dropdown_uses_database_categories(self):
        home_url = reverse('home')
        for route in (
            home_url,
            reverse('shop'),
            reverse('dashboard'),
            reverse('product-detail-page', args=[self.product.id]),
            reverse('cart'),
        ):
            with self.subTest(route=route):
                response = self.client.get(route)
                self.assertEqual(response.status_code, 200)
                self.assertContains(response, 'data-category="gadgets"')
                self.assertContains(response, 'data-category="desk-gear"')
                self.assertNotContains(response, 'data-category="workspace"')
                if route in (home_url, reverse('shop')):
                    self.assertNotContains(response, 'Workspace')

    def test_pdp_view_and_plp_view_details_link(self):
        plp_res = self.client.get(reverse('shop'))
        pdp_url = reverse('product-detail-page', args=[self.product.id])
        self.assertContains(plp_res, f'href="{pdp_url}" class="btn-view-details"')

        pdp_res = self.client.get(pdp_url)
        self.assertEqual(pdp_res.status_code, 200)
        self.assertContains(pdp_res, 'Mechanical Keyboard')
        self.assertContains(pdp_res, 'Gadgets')
        self.assertContains(pdp_res, 'Tactile wireless keyboard')
        self.assertContains(pdp_res, '₹2499.00')
        self.assertContains(pdp_res, reverse('add-to-cart', args=[self.product.id]))
        self.assertContains(pdp_res, 'Related Products')
        self.assertContains(pdp_res, 'Laptop Stand')

        unavailable = Product.objects.create(
            category=self.category,
            name='Archived Item',
            price=Decimal('199.00'),
            description='Hidden product',
            stock=5,
            available=False,
        )
        self.assertEqual(
            self.client.get(reverse('product-detail-page', args=[unavailable.id])).status_code,
            404,
        )

    def test_guest_and_authenticated_cart_lifecycle(self):
        # Empty cart initially
        empty_res = self.client.get(reverse('cart'))
        self.assertEqual(empty_res.status_code, 200)
        self.assertContains(empty_res, 'Your shopping cart is empty')

        # Guest adds product via AJAX
        add_ajax = self.client.post(
            reverse('add-to-cart', args=[self.product.id]),
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(add_ajax.status_code, 200)
        payload = add_ajax.json()
        self.assertEqual(payload['cart_count'], 1)
        self.assertEqual(payload['cart_subtotal'], '2499.00')
        self.assertIn('Mechanical Keyboard', payload['mini_cart_html'])
        self.assertEqual(self.client.get(reverse('home')).context['cart_count'], 1)
        self.assertEqual(
            self.client.get(reverse('product-detail-page', args=[self.product.id])).context['cart_count'],
            1,
        )

        # Guest cart page shows item and supports increment & decrement
        cart_res = self.client.get(reverse('cart'))
        self.assertContains(cart_res, 'Mechanical Keyboard')
        self.assertContains(cart_res, '₹2499.00')

        inc_res = self.client.post(
            reverse('update-cart-item', args=[self.product.id]),
            {'action': 'increment'},
        )
        self.assertEqual(inc_res.status_code, 302)
        self.assertEqual(self.client.get(reverse('cart')).context['cart_count'], 2)

        # Logging in merges guest session cart into DB CartItem
        User = get_user_model()
        user = User.objects.create_user(
            username='buyer@example.com',
            email='buyer@example.com',
            password='StrongPassword123!',
            is_active=True,
        )
        self.client.force_login(user)

        merged_item = CartItem.objects.get(user=user, product=self.product)
        self.assertEqual(merged_item.quantity, 2)

        # Increment up to stock=3, then clamp on over-stock increment
        self.client.post(
            reverse('update-cart-item', args=[merged_item.id]),
            {'action': 'increment'},
        )
        merged_item.refresh_from_db()
        self.assertEqual(merged_item.quantity, 3)

        over_res = self.client.post(
            reverse('update-cart-item', args=[merged_item.id]),
            {'action': 'increment'},
            HTTP_X_REQUESTED_WITH='XMLHttpRequest',
        )
        self.assertEqual(over_res.status_code, 400)
        self.assertIn('Only 3 unit(s)', over_res.json()['error'])

        # Remove item and clear cart
        self.client.post(reverse('remove-from-cart', args=[merged_item.id]))
        self.assertFalse(CartItem.objects.filter(user=user).exists())

        self.client.post(reverse('add-to-cart', args=[self.product.id]))
        self.assertTrue(CartItem.objects.filter(user=user).exists())
        self.client.post(reverse('clear-cart'))
        self.assertFalse(CartItem.objects.filter(user=user).exists())
        self.assertContains(self.client.get(reverse('cart')), 'Your shopping cart is empty')


class HomeDashboardRoutingTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name='Workspace', slug='workspace')
        self.product = Product.objects.create(
            category=self.category,
            name='Aluminum Stand',
            price=Decimal('1200.00'),
            cost_price=Decimal('700.00'),
            description='Adjustable desk stand',
            stock=8,
            available=True,
        )

    def test_guest_home_shows_guest_dashboard_and_links_to_shop_plp(self):
        res = self.client.get(reverse('home'))
        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Guest Store Dashboard')
        self.assertContains(res, 'Shopping as Guest')
        self.assertContains(res, f'href="{reverse("shop")}"')
        self.assertNotContains(res, 'id="catalog-filters"')
        self.assertNotContains(res, 'Store Analytics Snapshot')

        shop_res = self.client.get(reverse('shop'))
        self.assertEqual(shop_res.status_code, 200)
        self.assertContains(shop_res, 'id="catalog-filters"')
        self.assertContains(shop_res, 'Aluminum Stand')

    def test_authenticated_customer_and_staff_home_dashboards(self):
        User = get_user_model()
        customer = User.objects.create_user(
            username='cust@example.com',
            email='cust@example.com',
            full_name='Riya Sen',
            password='StrongPassword123!',
            is_active=True,
        )
        order = Order.objects.create(
            user=customer,
            order_number='ORD-HOME-1',
            status=Order.STATUS_COMPLETED,
        )
        OrderItem.objects.create(
            order=order,
            product=self.product,
            quantity=2,
            unit_price=self.product.price,
            unit_cost=self.product.cost_price,
        )
        order.recalculate_total()

        self.client.force_login(customer)
        cust_res = self.client.get(reverse('home'))
        self.assertEqual(cust_res.status_code, 200)
        self.assertContains(cust_res, 'Welcome back, Riya Sen')
        self.assertContains(cust_res, 'ORD-HOME-1')
        self.assertContains(cust_res, '₹2400.00')
        self.assertNotContains(cust_res, 'Store Analytics Snapshot')

        dash_res = self.client.get(reverse('dashboard'))
        self.assertEqual(dash_res.status_code, 200)
        self.assertContains(dash_res, 'Welcome back, Riya Sen')

        staff = User.objects.create_user(
            username='admin@example.com',
            email='admin@example.com',
            full_name='Store Admin',
            password='StrongPassword123!',
            is_active=True,
            is_staff=True,
        )
        self.client.force_login(staff)
        staff_res = self.client.get(reverse('home'))
        self.assertEqual(staff_res.status_code, 200)
        self.assertContains(staff_res, 'Store Analytics Snapshot')
        self.assertContains(staff_res, reverse('analytics:sales-overview'))

    def test_database_url_parser_and_whitenoise_settings(self):
        from django.conf import settings as django_settings
        from auth_project.settings import _database_from_url

        parsed = _database_from_url(
            'postgresql://neondb_owner:p%40ss@ep-test.aws.neon.tech:5432/neondb?sslmode=require'
        )
        self.assertEqual(parsed['ENGINE'], 'django.db.backends.postgresql')
        self.assertEqual(parsed['NAME'], 'neondb')
        self.assertEqual(parsed['USER'], 'neondb_owner')
        self.assertEqual(parsed['PASSWORD'], 'p@ss')
        self.assertEqual(parsed['HOST'], 'ep-test.aws.neon.tech')
        self.assertEqual(parsed['PORT'], '5432')
        self.assertEqual(parsed['OPTIONS'], {'sslmode': 'require'})
        self.assertIn('whitenoise.middleware.WhiteNoiseMiddleware', django_settings.MIDDLEWARE)
