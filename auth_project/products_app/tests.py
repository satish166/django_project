from decimal import Decimal
from io import BytesIO
from unittest.mock import patch

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import TestCase
from django.urls import reverse
from PIL import Image

from .models import CartItem, Category, Order, OrderItem, Product, WishlistItem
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
        self.assertContains(pdp_res, 'No related products found.')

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

    def test_pdp_apriori_recommendations(self):
        User = get_user_model()
        buyer = User.objects.create_user(
            username='apriori_buyer',
            email='apriori@example.com',
            password='StrongPassword123!',
            is_active=True,
        )
        desk_mat = Product.objects.create(
            category=self.other_cat,
            name='Wool Desk Mat',
            price=Decimal('649.00'),
            description='Felt desk mat',
            stock=12,
            available=True,
        )
        mug = Product.objects.create(
            category=self.other_cat,
            name='Ceramic Mug',
            price=Decimal('499.00'),
            description='Stoneware mug',
            stock=10,
            available=True,
        )

        # Create completed orders so Keyboard + Wool Desk Mat have lift > 1.0
        for idx, items in enumerate(
            [
                (self.product, desk_mat),
                (self.product, desk_mat),
                (mug,),
                (mug,),
                (mug,),
            ],
            start=1,
        ):
            order = Order.objects.create(
                user=buyer,
                order_number=f'ORD-APR-{idx}',
                status=Order.STATUS_COMPLETED,
            )
            for prod in items:
                OrderItem.objects.create(
                    order=order,
                    product=prod,
                    quantity=1,
                    unit_price=prod.price,
                )
            order.recalculate_total()

        pdp_res = self.client.get(reverse('product-detail-page', args=[self.product.id]))
        self.assertEqual(pdp_res.status_code, 200)
        self.assertEqual(list(pdp_res.context['recommended_products']), [desk_mat])
        self.assertContains(pdp_res, 'Wool Desk Mat')
        self.assertContains(
            pdp_res,
            reverse('product-detail-page', args=[desk_mat.id]),
        )
        related_html = pdp_res.content.decode('utf-8').split('id="related-heading"', 1)[1]
        self.assertNotIn('Ceramic Mug', related_html)

        # Cart with Mechanical Keyboard recommends Wool Desk Mat
        self.client.post(reverse('add-to-cart', args=[self.product.id]))
        cart_res = self.client.get(reverse('cart'))
        self.assertEqual(cart_res.status_code, 200)
        self.assertContains(cart_res, 'Related Products')
        self.assertEqual(list(cart_res.context['recommended_products']), [desk_mat])

        # Once Wool Desk Mat is also in the cart, it should not be recommended again
        self.client.post(reverse('add-to-cart', args=[desk_mat.id]))
        cart_res_both = self.client.get(reverse('cart'))
        self.assertEqual(cart_res_both.status_code, 200)
        self.assertEqual(list(cart_res_both.context['recommended_products']), [])
        self.assertContains(cart_res_both, 'No related products found.')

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
        from products_app.services.trending_service import refresh_trending_products

        refresh_trending_products(force=True)

        self.client.force_login(customer)
        cust_res = self.client.get(reverse('home'))
        self.assertEqual(cust_res.status_code, 200)
        self.assertContains(cust_res, 'Welcome back, Riya Sen')
        self.assertContains(cust_res, 'ORD-HOME-1')
        self.assertContains(cust_res, '₹2400.00')
        self.assertNotContains(cust_res, 'Store Analytics Snapshot')
        self.assertEqual(len(cust_res.context['trending_products']), 1)
        self.assertEqual(cust_res.context['trending_products'][0], self.product)
        self.assertEqual(cust_res.context['trending_products'][0].total_sold, 2)
        self.assertContains(cust_res, 'Trending Products')
        self.assertContains(cust_res, 'Sold: <strong>2</strong> units')

        shop_trending_res = self.client.get(reverse('shop'))
        self.assertEqual(shop_trending_res.status_code, 200)
        self.assertEqual(shop_trending_res.context['trending_products'][0].total_sold, 2)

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
        self.assertNotContains(staff_res, 'Store Analytics Snapshot')
        self.assertNotContains(staff_res, 'Data Analytics')
        self.assertNotContains(staff_res, '/analytics/')
        self.assertContains(staff_res, 'footer-top-grid')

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


class WishlistAndImagePreviewTests(TestCase):
    def setUp(self):
        self.category = Category.objects.create(name='Desk Setup', slug='desk-setup')
        self.first_product = Product.objects.create(
            category=self.category,
            name='USB-C Dock',
            price=Decimal('1799.00'),
            description='Multi-port aluminum hub',
            stock=6,
            available=True,
        )
        self.second_product = Product.objects.create(
            category=self.category,
            name='Keycap Puller',
            price=Decimal('299.00'),
            description='Braided stainless steel keycap tool',
            stock=15,
            available=True,
        )

    def test_wishlist_guest_ajax_login_merge_and_clear(self):
        # Empty wishlist page
        empty_res = self.client.get(reverse('wishlist'))
        self.assertEqual(empty_res.status_code, 200)
        self.assertContains(empty_res, 'Your wishlist is empty')

        # Guest toggles item via AJAX
        toggle_url = reverse('toggle-wishlist', args=[self.first_product.id])
        add_res = self.client.post(toggle_url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(add_res.status_code, 200)
        payload = add_res.json()
        self.assertTrue(payload['added'])
        self.assertEqual(payload['wishlist_count'], 1)
        self.assertEqual(payload['wishlist_product_ids'], [self.first_product.id])

        # Badge & heart active state persist across Shop and PDP
        shop_res = self.client.get(reverse('shop'))
        self.assertContains(shop_res, 'wishlist-count-badge')
        self.assertIn(self.first_product.id, shop_res.context['wishlist_product_ids'])

        pdp_res = self.client.get(reverse('product-detail-page', args=[self.first_product.id]))
        self.assertContains(pdp_res, 'Wishlisted')

        wishlist_res = self.client.get(reverse('wishlist'))
        self.assertContains(wishlist_res, 'USB-C Dock')
        self.assertContains(wishlist_res, 'Add to Cart')
        self.assertNotContains(wishlist_res, 'Related Products')
        self.assertNotContains(wishlist_res, 'Recommended')

        # Logging in merges guest session wishlist into DB WishlistItem
        User = get_user_model()
        user = User.objects.create_user(
            username='wish_user',
            email='wish@example.com',
            password='StrongPassword123!',
            is_active=True,
        )
        self.client.force_login(user)
        self.assertTrue(WishlistItem.objects.filter(user=user, product=self.first_product).exists())

        # Authenticated toggle removes existing DB WishlistItem
        remove_res = self.client.post(toggle_url, HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertEqual(remove_res.status_code, 200)
        self.assertFalse(remove_res.json()['added'])
        self.assertEqual(remove_res.json()['wishlist_count'], 0)
        self.assertFalse(WishlistItem.objects.filter(user=user, product=self.first_product).exists())

        # Add both & clear via POST
        self.client.post(reverse('toggle-wishlist', args=[self.first_product.id]))
        self.client.post(reverse('toggle-wishlist', args=[self.second_product.id]))
        self.assertEqual(WishlistItem.objects.filter(user=user).count(), 2)
        clear_res = self.client.post(reverse('clear-wishlist'))
        self.assertEqual(clear_res.status_code, 302)
        self.assertEqual(WishlistItem.objects.filter(user=user).count(), 0)

    def test_image_search_stores_and_clears_uploaded_preview_banner(self):
        img_buf = BytesIO()
        Image.new('RGB', (100, 100), color=(30, 120, 210)).save(img_buf, format='PNG')
        upload = SimpleUploadedFile('desk_photo.png', img_buf.getvalue(), content_type='image/png')

        fake_matches = [
            {'product_id': self.second_product.id, 'product_name': self.second_product.name, 'similarity': 0.91},
            {'product_id': self.first_product.id, 'product_name': self.first_product.name, 'similarity': 0.78},
        ]
        with patch('products_app.services.image_search.search_products_by_image', return_value=fake_matches):
            post_res = self.client.post(reverse('image-search'), {'image': upload})

        self.assertEqual(post_res.status_code, 302)
        self.assertEqual(post_res['Location'], reverse('shop'))

        shop_res = self.client.get(reverse('shop'))
        self.assertEqual(shop_res.status_code, 200)
        self.assertTrue(shop_res.context['image_search_preview'].startswith('data:image/jpeg;base64,'))
        self.assertEqual(shop_res.context['image_search_filename'], 'desk_photo.png')
        self.assertContains(shop_res, 'Visual Search Results')
        self.assertContains(shop_res, 'desk_photo.png')
        self.assertContains(shop_res, 'data:image/jpeg;base64,')
        self.assertEqual(list(shop_res.context['products']), [self.second_product, self.first_product])

        clear_res = self.client.get(reverse('shop'), {'clear_image_search': '1'})
        self.assertFalse(clear_res.context['is_image_search'])
        self.assertEqual(clear_res.context['image_search_preview'], '')


class CheckoutAndOrderManagementTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username='codbuyer@example.com',
            email='codbuyer@example.com',
            password='StrongPassword123!',
            full_name='Riya Mehta',
            phone='9876543210',
            is_active=True,
        )
        self.other_user = User.objects.create_user(
            username='stranger@example.com',
            email='stranger@example.com',
            password='StrongPassword123!',
            is_active=True,
        )
        self.category = Category.objects.create(name='Electronics', slug='electronics')
        self.keyboard = Product.objects.create(
            category=self.category,
            name='Wireless Keyboard',
            price=Decimal('1500.00'),
            cost_price=Decimal('900.00'),
            description='Compact wireless keyboard',
            stock=6,
            available=True,
        )
        self.mouse = Product.objects.create(
            category=self.category,
            name='Ergonomic Mouse',
            price=Decimal('800.00'),
            cost_price=Decimal('450.00'),
            description='Precision wireless mouse',
            stock=4,
            available=True,
        )

    def test_guest_checkout_and_orders_redirect_to_login(self):
        checkout_url = reverse('checkout')
        orders_url = reverse('orders')
        self.assertRedirects(
            self.client.get(checkout_url),
            f"{reverse('login')}?next={checkout_url}",
            fetch_redirect_response=False,
        )
        self.assertRedirects(
            self.client.get(orders_url),
            f"{reverse('login')}?next={orders_url}",
            fetch_redirect_response=False,
        )

    def test_cod_checkout_creates_db_order_saves_address_decrements_stock_and_clears_cart(self):
        from auth_app.models import Address

        self.client.force_login(self.user)
        CartItem.objects.create(user=self.user, product=self.keyboard, quantity=2)
        CartItem.objects.create(user=self.user, product=self.mouse, quantity=1)

        checkout_page = self.client.get(reverse('checkout'))
        self.assertEqual(checkout_page.status_code, 200)
        self.assertContains(checkout_page, 'Cash on Delivery (COD)')
        self.assertContains(checkout_page, '3800.00')
        self.assertContains(checkout_page, reverse('pincode_lookup'))
        self.assertContains(checkout_page, 'data-pincode-input')
        self.assertContains(checkout_page, 'cart-page checkout-page')
        self.assertNotContains(checkout_page, 'data-pincode-btn')

        res = self.client.post(
            reverse('checkout'),
            {
                'selected_address': 'new',
                'payment_method': Order.PAYMENT_COD,
                'shipping_name': 'Riya Mehta',
                'shipping_phone': '9876543210',
                'shipping_address_line1': 'Plot 18 Sector 66',
                'shipping_address_line2': 'Near IT Hub',
                'shipping_city': 'Mohali',
                'shipping_state': 'Punjab',
                'shipping_pincode': '160062',
                'save_address': 'on',
                'address_label': 'work',
                'order_notes': 'Call upon arrival',
            },
        )
        order = Order.objects.get(user=self.user)
        self.assertRedirects(res, reverse('order-detail', args=[order.pk]))

        self.assertEqual(order.status, Order.STATUS_PENDING)
        self.assertEqual(order.payment_method, Order.PAYMENT_COD)
        self.assertEqual(order.total_amount, Decimal('3800.00'))
        self.assertEqual(order.shipping_city, 'Mohali')
        self.assertEqual(order.order_notes, 'Call upon arrival')
        self.assertEqual(order.items.count(), 2)

        self.keyboard.refresh_from_db()
        self.mouse.refresh_from_db()
        self.assertEqual(self.keyboard.stock, 4)
        self.assertEqual(self.mouse.stock, 3)
        self.assertFalse(CartItem.objects.filter(user=self.user).exists())
        self.assertTrue(
            Address.objects.filter(user=self.user, label='work', pincode='160062').exists()
        )

    def test_orders_tab_tracking_edit_and_cancel_lifecycle(self):
        from auth_app.models import Address

        saved_addr = Address.objects.create(
            user=self.user,
            label='home',
            full_name='Riya Home',
            phone='9876543210',
            address_line1='101 Lake View',
            city='Chandigarh',
            state='Chandigarh',
            pincode='160017',
            is_default=True,
        )
        self.client.force_login(self.user)
        CartItem.objects.create(user=self.user, product=self.keyboard, quantity=2)

        self.client.post(
            reverse('checkout'),
            {
                'selected_address': str(saved_addr.pk),
                'payment_method': Order.PAYMENT_COD,
            },
        )
        order = Order.objects.get(user=self.user)
        order_item = order.items.get(product=self.keyboard)

        # Orders tab and order tracking view
        orders_res = self.client.get(reverse('orders'))
        self.assertEqual(orders_res.status_code, 200)
        self.assertContains(orders_res, order.order_number)
        self.assertContains(orders_res, f'href="{reverse("orders")}"')

        detail_res = self.client.get(reverse('order-detail', args=[order.pk]))
        self.assertEqual(detail_res.status_code, 200)
        self.assertContains(detail_res, 'Live Order Tracking')
        self.assertContains(detail_res, 'Order Placed')
        self.assertContains(detail_res, reverse('pincode_lookup'))

        # Edit pending order: change shipping address + quantity (2 -> 3)
        edit_res = self.client.post(
            reverse('edit-order', args=[order.pk]),
            {
                'shipping_name': 'Riya Office Desk',
                'shipping_phone': '9811223344',
                'shipping_address_line1': 'Tower B Suite 9',
                'shipping_address_line2': 'Floor 4',
                'shipping_city': 'Mohali',
                'shipping_state': 'Punjab',
                'shipping_pincode': '160055',
                'order_notes': 'Updated note',
                f'qty_{order_item.pk}': '3',
            },
            follow=True,
        )
        self.assertRedirects(edit_res, reverse('order-detail', args=[order.pk]))
        order.refresh_from_db()
        self.keyboard.refresh_from_db()
        self.assertEqual(order.shipping_name, 'Riya Office Desk')
        self.assertEqual(order.shipping_city, 'Mohali')
        self.assertEqual(order.total_amount, Decimal('4500.00'))
        self.assertEqual(self.keyboard.stock, 3)

        # Cancel order restores all stock cleanly
        cancel_res = self.client.post(
            reverse('cancel-order', args=[order.pk]),
            follow=True,
        )
        self.assertRedirects(cancel_res, reverse('order-detail', args=[order.pk]))
        order.refresh_from_db()
        self.keyboard.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_CANCELLED)
        self.assertEqual(self.keyboard.stock, 6)

        # Cancelled order rejects edits cleanly and is isolated from other users
        rejected_edit = self.client.post(
            reverse('edit-order', args=[order.pk]),
            {
                'shipping_name': 'Blocked Edit',
                'shipping_phone': '9811223344',
                'shipping_address_line1': 'Street 1',
                'shipping_city': 'Mohali',
                'shipping_state': 'Punjab',
                'shipping_pincode': '160055',
            },
            follow=True,
        )
        self.assertContains(rejected_edit, 'can no longer be edited')

        self.client.force_login(self.other_user)
        self.assertEqual(self.client.get(reverse('order-detail', args=[order.pk])).status_code, 404)
        self.assertEqual(self.client.post(reverse('cancel-order', args=[order.pk])).status_code, 404)


class PaymentMethodOrderLimitTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username='limitbuyer@example.com',
            email='limitbuyer@example.com',
            password='StrongPassword123!',
            full_name='Limit Tester',
            phone='9876543210',
            is_active=True,
        )
        self.category = Category.objects.create(name='Tech', slug='tech')
        self.shipping_payload = {
            'selected_address': 'new',
            'shipping_name': 'Limit Tester',
            'shipping_phone': '9876543210',
            'shipping_address_line1': '12 Test Residency',
            'shipping_address_line2': 'Phase 5',
            'shipping_city': 'Mohali',
            'shipping_state': 'Punjab',
            'shipping_pincode': '160055',
        }
        self.client.force_login(self.user)

    def _set_cart_with_amount(self, amount_str, stock=5):
        CartItem.objects.filter(user=self.user).delete()
        product = Product.objects.create(
            category=self.category,
            name=f'Item {amount_str}',
            price=Decimal(amount_str),
            cost_price=Decimal('100.00'),
            description='Limit test product',
            stock=stock,
            available=True,
        )
        CartItem.objects.create(user=self.user, product=product, quantity=1)
        return product

    def test_cod_order_limits_allowed_and_blocked(self):
        from products_app.constants import COD_MAX_ORDER_AMOUNT

        if COD_MAX_ORDER_AMOUNT is None:
            p_large = self._set_cart_with_amount('25000.00', stock=3)
            res_large = self.client.post(
                reverse('checkout'),
                {**self.shipping_payload, 'payment_method': Order.PAYMENT_COD},
            )
            order_large = Order.objects.get(user=self.user, total_amount=Decimal('25000.00'))
            self.assertRedirects(res_large, reverse('order-detail', args=[order_large.pk]))
            p_large.refresh_from_db()
            self.assertEqual(p_large.stock, 2)
            return

        below_limit = COD_MAX_ORDER_AMOUNT - Decimal('1000.00')
        exact_limit = COD_MAX_ORDER_AMOUNT
        over_limit = COD_MAX_ORDER_AMOUNT + Decimal('1.00')
        expected_msg = (
            f'COD is available only for orders up to ₹{COD_MAX_ORDER_AMOUNT:,.0f}. '
            'Please choose online payment for higher order amounts.'
        )

        # Below COD limit -> Allowed
        p_below = self._set_cart_with_amount(f'{below_limit:.2f}', stock=3)
        res_below = self.client.post(
            reverse('checkout'),
            {**self.shipping_payload, 'payment_method': Order.PAYMENT_COD},
        )
        order_below = Order.objects.get(user=self.user, total_amount=below_limit)
        self.assertRedirects(res_below, reverse('order-detail', args=[order_below.pk]))
        self.assertEqual(order_below.payment_method, Order.PAYMENT_COD)
        p_below.refresh_from_db()
        self.assertEqual(p_below.stock, 2)

        # Exact COD boundary -> Allowed
        p_exact = self._set_cart_with_amount(f'{exact_limit:.2f}', stock=3)
        res_exact = self.client.post(
            reverse('checkout'),
            {**self.shipping_payload, 'payment_method': Order.PAYMENT_COD},
        )
        order_exact = Order.objects.get(user=self.user, total_amount=exact_limit)
        self.assertRedirects(res_exact, reverse('order-detail', args=[order_exact.pk]))
        p_exact.refresh_from_db()
        self.assertEqual(p_exact.stock, 2)

        # Over COD limit by ₹1 -> Blocked, stock & cart unchanged, exact error message
        p_over = self._set_cart_with_amount(f'{over_limit:.2f}', stock=4)
        res_blocked = self.client.post(
            reverse('checkout'),
            {**self.shipping_payload, 'payment_method': Order.PAYMENT_COD},
        )
        self.assertEqual(res_blocked.status_code, 200)
        self.assertContains(res_blocked, expected_msg)
        self.assertFalse(Order.objects.filter(total_amount=over_limit).exists())
        p_over.refresh_from_db()
        self.assertEqual(p_over.stock, 4)
        self.assertEqual(CartItem.objects.filter(user=self.user, product=p_over).count(), 1)

    def test_online_order_limits_allowed_and_blocked(self):
        from products_app.constants import ONLINE_MAX_ORDER_AMOUNT

        valid_credit_card = {
            'card_type': 'credit',
            'cardholder_name': 'Limit Tester',
            'card_number': '4242 4242 4242 4242',
            'card_expiry': '12/28',
            'card_cvv': '123',
        }

        if ONLINE_MAX_ORDER_AMOUNT is None:
            p_large = self._set_cart_with_amount('65000.00', stock=3)
            res_large = self.client.post(
                reverse('checkout'),
                {**self.shipping_payload, 'payment_method': Order.PAYMENT_ONLINE, **valid_credit_card},
            )
            order_large = Order.objects.get(user=self.user, total_amount=Decimal('65000.00'))
            self.assertRedirects(res_large, reverse('order-detail', args=[order_large.pk]))
            self.assertEqual(order_large.payment_method, Order.PAYMENT_ONLINE)
            p_large.refresh_from_db()
            self.assertEqual(p_large.stock, 2)
            return

        below_limit = Decimal('20000.00') if ONLINE_MAX_ORDER_AMOUNT > Decimal('20000.00') else ONLINE_MAX_ORDER_AMOUNT - Decimal('1000.00')
        exact_limit = ONLINE_MAX_ORDER_AMOUNT
        over_limit = ONLINE_MAX_ORDER_AMOUNT + Decimal('1.00')
        expected_msg = f'Online payment is available only for orders up to ₹{ONLINE_MAX_ORDER_AMOUNT:,.0f}.'

        # Below online limit -> Allowed
        p_20k = self._set_cart_with_amount(f'{below_limit:.2f}', stock=3)
        res_20k = self.client.post(
            reverse('checkout'),
            {**self.shipping_payload, 'payment_method': Order.PAYMENT_ONLINE, **valid_credit_card},
        )
        order_20k = Order.objects.get(user=self.user, total_amount=below_limit)
        self.assertRedirects(res_20k, reverse('order-detail', args=[order_20k.pk]))
        self.assertEqual(order_20k.payment_method, Order.PAYMENT_ONLINE)
        self.assertIn('Credit Card (Visa •••• 4242)', order_20k.order_notes)
        p_20k.refresh_from_db()
        self.assertEqual(p_20k.stock, 2)

        # Exact online boundary -> Allowed
        p_50k = self._set_cart_with_amount(f'{exact_limit:.2f}', stock=3)
        res_50k = self.client.post(
            reverse('checkout'),
            {**self.shipping_payload, 'payment_method': Order.PAYMENT_ONLINE, **valid_credit_card},
        )
        order_50k = Order.objects.get(user=self.user, total_amount=exact_limit)
        self.assertRedirects(res_50k, reverse('order-detail', args=[order_50k.pk]))
        p_50k.refresh_from_db()
        self.assertEqual(p_50k.stock, 2)

        # Over online limit -> Blocked, stock & cart unchanged
        p_50001 = self._set_cart_with_amount(f'{over_limit:.2f}', stock=5)
        res_blocked = self.client.post(
            reverse('checkout'),
            {**self.shipping_payload, 'payment_method': Order.PAYMENT_ONLINE, **valid_credit_card},
        )
        self.assertEqual(res_blocked.status_code, 200)
        self.assertContains(res_blocked, expected_msg)
        self.assertFalse(Order.objects.filter(total_amount=over_limit).exists())
        p_50001.refresh_from_db()
        self.assertEqual(p_50001.stock, 5)
        self.assertEqual(CartItem.objects.filter(user=self.user, product=p_50001).count(), 1)

    def test_online_card_validation_and_never_stores_sensitive_data(self):
        product = self._set_cart_with_amount('5000.00', stock=3)

        # Invalid card number (fails Luhn)
        bad_num = self.client.post(
            reverse('checkout'),
            {
                **self.shipping_payload,
                'payment_method': Order.PAYMENT_ONLINE,
                'card_type': 'debit',
                'cardholder_name': 'Limit Tester',
                'card_number': '1234 5678 1234 5678',
                'card_expiry': '12/28',
                'card_cvv': '739',
            },
        )
        self.assertEqual(bad_num.status_code, 200)
        self.assertContains(bad_num, 'valid Credit or Debit card number')
        self.assertNotContains(bad_num, '1234 5678 1234 5678')
        self.assertNotContains(bad_num, '739')
        product.refresh_from_db()
        self.assertEqual(product.stock, 3)

        # Expired card
        bad_exp = self.client.post(
            reverse('checkout'),
            {
                **self.shipping_payload,
                'payment_method': Order.PAYMENT_ONLINE,
                'card_type': 'debit',
                'cardholder_name': 'Limit Tester',
                'card_number': '5555 5555 5555 4444',
                'card_expiry': '01/20',
                'card_cvv': '739',
            },
        )
        self.assertContains(bad_exp, 'card has expired')

        # Valid Debit Card stores ONLY masked brand & last 4 digits
        ok_res = self.client.post(
            reverse('checkout'),
            {
                **self.shipping_payload,
                'payment_method': Order.PAYMENT_ONLINE,
                'card_type': 'debit',
                'cardholder_name': 'Limit Tester',
                'card_number': '5555 5555 5555 4444',
                'card_expiry': '12/28',
                'card_cvv': '739',
            },
        )
        order = Order.objects.get(user=self.user)
        self.assertRedirects(ok_res, reverse('order-detail', args=[order.pk]))
        self.assertIn('Debit Card (Mastercard •••• 4444)', order.order_notes)
        self.assertNotIn('5555555555554444', order.order_notes)
        self.assertNotIn('5555 5555 5555 4444', order.order_notes)
        self.assertNotIn('739', order.order_notes)
        product.refresh_from_db()
        self.assertEqual(product.stock, 2)

    def test_backend_cannot_be_bypassed_and_returns_json_error(self):
        from products_app.constants import COD_MAX_ORDER_AMOUNT

        test_cod_limit = COD_MAX_ORDER_AMOUNT if COD_MAX_ORDER_AMOUNT is not None else Decimal('15000')
        over_limit = test_cod_limit + Decimal('1.00')
        below_limit = test_cod_limit - Decimal('1000.00')
        limit_fragment = f'COD is available only for orders up to ₹{test_cod_limit:,.0f}.'

        # Tampered POST total_amount/amount ignored + JSON 400 error + stock untouched
        product = self._set_cart_with_amount(f'{over_limit:.2f}', stock=3)
        patched_limits = {'cod': test_cod_limit, 'online': Decimal('50000')}
        with patch('products_app.services.order_services.PAYMENT_METHOD_MAX_LIMITS', patched_limits):
            res_ajax = self.client.post(
                reverse('checkout'),
                {
                    **self.shipping_payload,
                    'payment_method': Order.PAYMENT_COD,
                    'total_amount': '100.00',
                    'amount': '100',
                },
                HTTP_X_REQUESTED_WITH='XMLHttpRequest',
            )
            self.assertEqual(res_ajax.status_code, 400)
            self.assertIn(limit_fragment, res_ajax.json()['error'])
            product.refresh_from_db()
            self.assertEqual(product.stock, 3)
            self.assertEqual(Order.objects.count(), 0)

            # Editing pending COD order above COD limit is also rejected and rolls back stock
            item_prod = self._set_cart_with_amount(f'{below_limit:.2f}', stock=4)
            self.client.post(
                reverse('checkout'),
                {**self.shipping_payload, 'payment_method': Order.PAYMENT_COD},
            )
            order = Order.objects.get(user=self.user)
            order_item = order.items.get(product=item_prod)
            edit_res = self.client.post(
                reverse('edit-order', args=[order.pk]),
                {
                    'shipping_name': 'Limit Tester',
                    'shipping_phone': '9876543210',
                    'shipping_address_line1': '12 Test Residency',
                    'shipping_city': 'Mohali',
                    'shipping_state': 'Punjab',
                    'shipping_pincode': '160055',
                    f'qty_{order_item.pk}': '2',
                },
                follow=True,
            )
            self.assertContains(edit_res, limit_fragment)
            order.refresh_from_db()
            item_prod.refresh_from_db()
            self.assertEqual(order.total_amount, below_limit)
            self.assertEqual(item_prod.stock, 3)


class FraudScoringIntegrationTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username='fraudcheck@example.com',
            email='fraudcheck@example.com',
            password='StrongPassword123!',
            full_name='Fraud Buyer',
            phone='9876543210',
            is_active=True,
        )
        self.category = Category.objects.create(name='Audio', slug='audio')
        self.product = Product.objects.create(
            category=self.category,
            name='Studio Headphones',
            price=Decimal('2500.00'),
            cost_price=Decimal('1200.00'),
            description='Wired studio monitor headphones',
            stock=10,
            available=True,
        )
        self.shipping = {
            'selected_address': 'new',
            'payment_method': Order.PAYMENT_COD,
            'shipping_name': 'Fraud Buyer',
            'shipping_phone': '9876543210',
            'shipping_address_line1': '44 Sector 17',
            'shipping_city': 'Chandigarh',
            'shipping_state': 'Chandigarh',
            'shipping_pincode': '160055',
        }
        self.client.force_login(self.user)

    def test_build_cod_order_features_counts_history_accurately(self):
        from products_app.services.fraud_service import build_cod_order_features

        Order.objects.create(
            user=self.user,
            order_number='HIST-DEL-1',
            status=Order.STATUS_DELIVERED,
            total_amount=Decimal('1200.00'),
        )
        Order.objects.create(
            user=self.user,
            order_number='HIST-FAIL-1',
            status=Order.STATUS_CANCELLED,
            delivery_outcome=Order.OUTCOME_DELIVERY_FAILURE,
            total_amount=Decimal('2200.00'),
        )
        Order.objects.create(
            user=self.user,
            order_number='HIST-CANC-1',
            status=Order.STATUS_CANCELLED,
            delivery_outcome=Order.OUTCOME_ORDINARY_CANCEL,
            total_amount=Decimal('900.00'),
        )

        features = build_cod_order_features(
            user=self.user,
            total_amount=Decimal('2500.00'),
            total_items=2,
            pincode='160055',
        )
        self.assertEqual(features['previous_orders'], 3)
        self.assertEqual(features['previous_delivered'], 1)
        self.assertEqual(features['previous_delivery_failures'], 1)
        self.assertEqual(features['previous_cancelled'], 1)
        self.assertEqual(features['customer_order_number'], 4)
        self.assertEqual(features['is_new_customer'], 0)
        self.assertEqual(features['pincode'], '160055')

    def test_cod_checkout_saves_risk_score_and_handles_model_error_safely(self):
        CartItem.objects.create(user=self.user, product=self.product, quantity=1)
        fake_prediction = {
            'failure_probability': 72.5,
            'success_probability': 27.5,
            'prediction': 'Delivery Failure',
            'threshold': 0.4,
        }
        with patch('fraud_ml.fraud_dl.predict.predict_delivery_failure', return_value=fake_prediction):
            res = self.client.post(reverse('checkout'), self.shipping, follow=True)

        order = Order.objects.get(user=self.user)
        self.assertEqual(order.cod_failure_probability, Decimal('72.50'))
        self.assertEqual(order.cod_risk_label, 'Delivery Failure')
        self.assertTrue(order.is_flagged_high_risk)
        self.assertContains(res, 'marked for quick verification')

        # Model failure must not break COD checkout
        CartItem.objects.create(user=self.user, product=self.product, quantity=1)
        with patch('fraud_ml.fraud_dl.predict.predict_delivery_failure', side_effect=RuntimeError('TF down')):
            safe_res = self.client.post(reverse('checkout'), self.shipping)

        self.assertEqual(Order.objects.filter(user=self.user).count(), 2)
        second_order = Order.objects.filter(user=self.user).exclude(pk=order.pk).get()
        self.assertRedirects(safe_res, reverse('order-detail', args=[second_order.pk]))
        self.assertIsNone(second_order.cod_failure_probability)
        self.assertFalse(second_order.is_flagged_high_risk)

    def test_real_predict_delivery_failure_str_and_int_pincode_match(self):
        from fraud_ml.fraud_dl.predict import predict_delivery_failure

        base = {
            'order_amount': 3500,
            'total_items': 2,
            'previous_orders': 1,
            'previous_delivered': 0,
            'previous_delivery_failures': 1,
            'previous_cancelled': 0,
            'customer_order_number': 2,
            'order_hour': 22,
            'order_day': 5,
            'is_new_customer': 0,
        }
        r_str = predict_delivery_failure({**base, 'pincode': '160055'})
        r_int = predict_delivery_failure({**base, 'pincode': 160055})
        self.assertEqual(r_str, r_int)
        self.assertIn(r_str['prediction'], {'Delivery Failure', 'Delivered'})


class DeliveryETATests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username='eta_buyer',
            email='eta_buyer@example.com',
            password='StrongPassword123!',
            first_name='ETA',
            last_name='Buyer',
        )
        self.category = Category.objects.create(name='Gadgets', slug='gadgets-eta')
        self.product = Product.objects.create(
            category=self.category,
            name='Smart Lamp',
            price=Decimal('1499.00'),
            cost_price=Decimal('700.00'),
            description='Desk LED lamp',
            stock=10,
            available=True,
        )
        self.shipping = {
            'selected_address': 'new',
            'payment_method': Order.PAYMENT_COD,
            'shipping_name': 'ETA Buyer',
            'shipping_phone': '9876543210',
            'shipping_address_line1': '12 Sector 22',
            'shipping_city': 'Chandigarh',
            'shipping_state': 'Chandigarh',
            'shipping_pincode': '160055',
        }
        self.client.force_login(self.user)

    def test_get_zone_tier_mapping(self):
        from products_app.services.delivery_service import get_zone_tier

        self.assertEqual(get_zone_tier('160055', 'Punjab'), 0)
        self.assertEqual(get_zone_tier('110001', 'Delhi'), 1)
        self.assertEqual(get_zone_tier('400001', 'Maharashtra'), 2)
        self.assertEqual(get_zone_tier('174306', 'Himachal Pradesh'), 3)

    def test_estimate_delivery_eta_fallback_on_model_error(self):
        from datetime import date
        from products_app.services.delivery_service import estimate_delivery_eta

        with patch('delivery_ml.predict.predict_delivery_eta', side_effect=RuntimeError('Model missing')):
            eta = estimate_delivery_eta(pincode='174306', state='Himachal Pradesh', total_items=2, payment_method='cod')

        self.assertEqual(eta['source'], 'fallback')
        self.assertEqual(eta['zone_tier'], 3)
        self.assertIsInstance(eta['date_to'], date)
        self.assertIn('Expected delivery:', eta['display_text'])

    def test_real_predict_delivery_eta_str_and_int_and_zone_order(self):
        from delivery_ml.predict import predict_delivery_eta

        base = {
            'state': 'Punjab',
            'zone_tier': 0,
            'order_hour': 11,
            'order_day': 2,
            'total_items': 1,
            'payment_method': 'cod',
            'is_festival_season': 0,
        }
        r_str = predict_delivery_eta({**base, 'pincode': '160055'})
        r_int = predict_delivery_eta({**base, 'pincode': 160055})
        self.assertEqual(r_str, r_int)

        r_remote = predict_delivery_eta({
            **base,
            'pincode': '174306',
            'state': 'Himachal Pradesh',
            'zone_tier': 3,
        })
        self.assertLessEqual(r_str['predicted_days'], r_remote['predicted_days'])

    def test_delivery_eta_endpoint_validation_and_json_response(self):
        bad_res = self.client.get(reverse('delivery-eta'), {'pincode': '123'})
        self.assertEqual(bad_res.status_code, 400)
        self.assertIn('error', bad_res.json())

        fake_eta = {
            'predicted_days': 2.4,
            'min_days': 2,
            'max_days': 3,
            'estimated_date_from': '2026-12-16',
            'estimated_date_to': '2026-12-17',
            'display_text': 'Expected delivery: 16 Dec - 17 Dec (2-3 days)',
        }
        with patch('delivery_ml.predict.predict_delivery_eta', return_value=fake_eta):
            ok_res = self.client.get(
                reverse('delivery-eta'),
                {'pincode': '160055', 'state': 'Chandigarh', 'total_items': '2', 'payment_method': 'cod'},
            )
        self.assertEqual(ok_res.status_code, 200)
        payload = ok_res.json()
        self.assertEqual(payload['source'], 'ml')
        self.assertEqual(payload['estimated_date_to'], '2026-12-17')
        self.assertEqual(payload['display_text'], fake_eta['display_text'])
        self.assertNotIn('date_to', payload)

    def test_checkout_and_edit_persist_and_render_eta(self):
        from datetime import date
        from django.utils import timezone

        CartItem.objects.create(user=self.user, product=self.product, quantity=1)
        fake_fraud = {
            'failure_probability': 18.0,
            'success_probability': 82.0,
            'prediction': 'Delivered',
            'threshold': 0.4,
        }
        checkout_eta = {
            'predicted_days': 2.2,
            'min_days': 2,
            'max_days': 3,
            'estimated_date_from': '2026-12-16',
            'estimated_date_to': '2026-12-17',
            'display_text': 'Expected delivery: 16 Dec - 17 Dec (2-3 days)',
        }
        with patch('fraud_ml.fraud_dl.predict.predict_delivery_failure', return_value=fake_fraud), \
             patch('delivery_ml.predict.predict_delivery_eta', return_value=checkout_eta):
            res = self.client.post(reverse('checkout'), self.shipping, follow=True)

        order = Order.objects.get(user=self.user)
        self.assertEqual(order.estimated_delivery_date, date(2026, 12, 17))
        self.assertContains(res, 'Expected delivery by 17 Dec 2026')

        list_res = self.client.get(reverse('orders'))
        self.assertContains(list_res, 'Expected by 17 Dec 2026')

        # Edit pending order PIN -> updates estimated_delivery_date
        updated_eta = {
            'predicted_days': 5.1,
            'min_days': 5,
            'max_days': 6,
            'estimated_date_from': '2026-12-21',
            'estimated_date_to': '2026-12-22',
            'display_text': 'Expected delivery: 21 Dec - 22 Dec (5-6 days)',
        }
        with patch('delivery_ml.predict.predict_delivery_eta', return_value=updated_eta):
            self.client.post(reverse('edit-order', args=[order.pk]), {
                'shipping_name': 'ETA Buyer',
                'shipping_phone': '9876543210',
                'shipping_address_line1': 'Hill Road 4',
                'shipping_city': 'Una',
                'shipping_state': 'Himachal Pradesh',
                'shipping_pincode': '174306',
                'order_notes': 'Call before delivery',
            })

        order.refresh_from_db()
        self.assertEqual(order.estimated_delivery_date, date(2026, 12, 22))

        # When delivered_at is set, orders UI shows actual delivered date instead of ETA
        order.status = Order.STATUS_DELIVERED
        order.delivered_at = timezone.now()
        order.save(update_fields=['status', 'delivered_at'])
        delivered_res = self.client.get(reverse('order-detail', args=[order.pk]))
        self.assertContains(delivered_res, 'Delivered on')


class TrendingCronTests(TestCase):
    def setUp(self):
        User = get_user_model()
        self.user = User.objects.create_user(
            username='trending_buyer',
            email='trending_buyer@example.com',
            password='StrongPassword123!',
            first_name='Trend',
            last_name='Buyer',
        )
        self.staff = User.objects.create_user(
            username='trending_staff',
            email='trending_staff@example.com',
            password='StrongPassword123!',
            is_staff=True,
            is_superuser=True,
        )
        self.cat = Category.objects.create(name='Desk', slug='desk-trend')
        self.p1 = Product.objects.create(
            category=self.cat,
            name='Alpha Lamp',
            price=Decimal('999.00'),
            stock=20,
            available=True,
        )
        self.p2 = Product.objects.create(
            category=self.cat,
            name='Beta Mug',
            price=Decimal('499.00'),
            stock=20,
            available=True,
        )

    def _create_order(self, order_number, status, product, qty):
        order = Order.objects.create(
            user=self.user,
            order_number=order_number,
            status=status,
            total_amount=product.price * qty,
        )
        OrderItem.objects.create(
            order=order,
            product=product,
            quantity=qty,
            unit_price=product.price,
            unit_cost=Decimal('100.00'),
        )
        return order

    def test_snapshot_timer_manual_refresh_and_scope_control(self):
        from datetime import timedelta
        from io import StringIO
        from django.core.management import call_command
        from django.utils import timezone
        from products_app.models import TrendingProduct, TrendingSettings
        from products_app.services.trending_service import (
            get_trending_products,
            refresh_trending_products,
        )

        settings_obj = TrendingSettings.get_solo()
        settings_obj.refresh_interval_minutes = 60
        settings_obj.max_products = 4
        settings_obj.status_scope = TrendingSettings.SCOPE_COMPLETED_AND_DELIVERED
        settings_obj.save()

        self._create_order('TR-COMP-1', Order.STATUS_COMPLETED, self.p1, 2)
        self._create_order('TR-DEL-1', Order.STATUS_DELIVERED, self.p2, 5)
        self._create_order('TR-PEND-1', Order.STATUS_PENDING, self.p1, 10)
        self._create_order('TR-CANC-1', Order.STATUS_CANCELLED, self.p1, 20)

        t0 = timezone.now()
        res = refresh_trending_products(force=False, now=t0)
        self.assertEqual(res['status'], 'refreshed')
        self.assertEqual(res['count'], 2)

        items = get_trending_products()
        self.assertEqual([p.pk for p in items], [self.p2.pk, self.p1.pk])
        self.assertEqual([p.total_sold for p in items], [5, 2])

        # New delivered order MUST NOT change trending immediately (snapshot, not real-time)
        self._create_order('TR-DEL-2', Order.STATUS_DELIVERED, self.p1, 8)
        items_before_due = get_trending_products()
        self.assertEqual([p.pk for p in items_before_due], [self.p2.pk, self.p1.pk])

        # Before 60 min expires -> skipped
        skipped = refresh_trending_products(force=False, now=t0 + timedelta(minutes=30))
        self.assertEqual(skipped['status'], 'skipped')

        # Management command without --force skips cleanly
        out = StringIO()
        call_command('update_trending_products', stdout=out)
        self.assertIn('Skipped', out.getvalue())

        # After 60 min expires -> refreshes with p1 now on top (2 + 8 = 10 > 5)
        refreshed = refresh_trending_products(force=False, now=t0 + timedelta(minutes=61))
        self.assertEqual(refreshed['status'], 'refreshed')
        items_after_due = get_trending_products()
        self.assertEqual([p.pk for p in items_after_due], [self.p1.pk, self.p2.pk])
        self.assertEqual([p.total_sold for p in items_after_due], [10, 5])

        # Changing interval recalculates next_refresh_at immediately
        settings_obj.refresh_from_db()
        settings_obj.refresh_interval_minutes = 15
        settings_obj.save()
        self.assertEqual(
            settings_obj.next_refresh_at,
            settings_obj.last_refreshed_at + timedelta(minutes=15),
        )

        # Disabled setting skips auto-refresh, but force=True still works
        settings_obj.is_enabled = False
        settings_obj.status_scope = TrendingSettings.SCOPE_COMPLETED_ONLY
        settings_obj.save()
        disabled = refresh_trending_products(force=False, now=t0 + timedelta(minutes=120))
        self.assertEqual(disabled['status'], 'disabled')

        forced = refresh_trending_products(force=True, now=t0 + timedelta(minutes=120))
        self.assertEqual(forced['status'], 'refreshed')
        self.assertEqual(TrendingProduct.objects.count(), 1)
        self.assertEqual(get_trending_products()[0].total_sold, 2)

    def test_admin_manual_refresh_endpoint_and_singleton_redirect(self):
        self._create_order('TR-ADM-1', Order.STATUS_DELIVERED, self.p2, 4)

        self.client.force_login(self.staff)
        list_res = self.client.get(reverse('admin:products_app_trendingsettings_changelist'))
        self.assertRedirects(
            list_res,
            reverse('admin:products_app_trendingsettings_change', args=[1]),
        )

        refresh_res = self.client.post(
            reverse('admin:products_app_trendingsettings_refresh_now'),
            follow=True,
        )
        self.assertEqual(refresh_res.status_code, 200)
        self.assertContains(refresh_res, 'Trending products refreshed manually (1 item(s))')
        self.assertContains(refresh_res, 'Refresh Trending Now')


class SeoAndMinifiedAssetsTests(TestCase):
    def setUp(self):
        self.cat = Category.objects.create(name='Desk Gear', slug='desk-gear')
        self.product = Product.objects.create(
            category=self.cat,
            name='Minimal Desk Clock',
            price=Decimal('1299.00'),
            cost_price=Decimal('600.00'),
            description='Silent matte aluminum desk clock with warm LED backlight.',
            stock=7,
            available=True,
        )
        self.hidden_product = Product.objects.create(
            category=self.cat,
            name='Archived Clock',
            price=Decimal('999.00'),
            description='Unavailable item',
            stock=0,
            available=False,
        )

    def test_robots_txt_and_sitemap_xml(self):
        robots_res = self.client.get(reverse('robots-txt'))
        self.assertEqual(robots_res.status_code, 200)
        self.assertIn('text/plain', robots_res['Content-Type'])
        self.assertContains(robots_res, 'Disallow: /admin/')
        self.assertContains(robots_res, 'Disallow: /checkout/')
        self.assertContains(robots_res, 'Sitemap:')
        self.assertContains(robots_res, '/sitemap.xml')

        sitemap_res = self.client.get(reverse('sitemap-xml'))
        self.assertEqual(sitemap_res.status_code, 200)
        self.assertIn('application/xml', sitemap_res['Content-Type'])
        self.assertContains(sitemap_res, reverse('shop'))
        self.assertContains(sitemap_res, '?category=desk-gear')
        self.assertContains(sitemap_res, reverse('product-detail-page', args=[self.product.pk]))
        self.assertNotContains(sitemap_res, reverse('product-detail-page', args=[self.hidden_product.pk]))

    def test_public_and_private_seo_tags_and_minified_css(self):
        home_res = self.client.get(reverse('home'))
        self.assertEqual(home_res.status_code, 200)
        self.assertContains(home_res, 'plp.min.css')
        self.assertContains(home_res, 'visual_search.min.css')
        self.assertContains(home_res, 'name="description"')
        self.assertContains(home_res, 'rel="canonical"')
        self.assertContains(home_res, 'application/ld+json')
        self.assertContains(home_res, '"@type": "WebSite"')
        self.assertEqual(home_res['X-Content-Type-Options'], 'nosniff')
        self.assertEqual(home_res['Referrer-Policy'], 'strict-origin-when-cross-origin')
        self.assertEqual(home_res['X-Frame-Options'], 'DENY')

        # Duplicate /products/ route canonicalizes to /shop/
        dup_res = self.client.get(reverse('product_list'))
        self.assertContains(dup_res, '/shop/"')
        self.assertContains(dup_res, 'id="main-content"')

        pdp_res = self.client.get(reverse('product-detail-page', args=[self.product.pk]))
        self.assertContains(pdp_res, '"@type": "Product"')
        self.assertContains(pdp_res, '"@type": "BreadcrumbList"')
        self.assertContains(pdp_res, 'Silent matte aluminum desk clock')
        self.assertContains(pdp_res, 'property="og:type" content="product"')
        self.assertContains(pdp_res, 'fetchpriority="high"')

        cart_res = self.client.get(reverse('cart'))
        self.assertContains(cart_res, 'content="noindex, nofollow"')

        login_res = self.client.get(reverse('login'))
        self.assertContains(login_res, 'auth.min.css')
        self.assertContains(login_res, 'content="noindex, nofollow"')
        self.assertContains(login_res, 'Login | Verve Store')
        self.assertNotContains(login_res, 'Auth App')


class ImageSearchFallbackTests(TestCase):
    def setUp(self):
        self.cat = Category.objects.create(name='Accessories', slug='acc-img')
        self.red_prod = Product.objects.create(
            category=self.cat,
            name='Red Ceramic Mug',
            price=Decimal('499.00'),
            description='Bright red mug',
            image='https://example.com/red.jpg',
            stock=5,
            available=True,
        )
        self.blue_prod = Product.objects.create(
            category=self.cat,
            name='Blue Travel Flask',
            price=Decimal('799.00'),
            description='Deep blue flask',
            image='https://example.com/blue.jpg',
            stock=5,
            available=True,
        )

    def _make_jpeg_bytes(self, color):
        buf = BytesIO()
        Image.new('RGB', (120, 120), color=color).save(buf, format='JPEG')
        return buf.getvalue()

    def test_visual_similarity_ranks_matching_image_first(self):
        from products_app.services.image_search_fallback import (
            compute_visual_similarity,
            extract_visual_features,
        )

        f_red = extract_visual_features(Image.new('RGB', (120, 120), color=(220, 20, 20)))
        f_red_similar = extract_visual_features(Image.new('RGB', (120, 120), color=(210, 35, 30)))
        f_blue = extract_visual_features(Image.new('RGB', (120, 120), color=(20, 40, 220)))

        self.assertAlmostEqual(compute_visual_similarity(f_red, f_red), 1.0, places=5)
        self.assertGreater(
            compute_visual_similarity(f_red, f_red_similar),
            compute_visual_similarity(f_red, f_blue),
        )

    def test_image_search_view_falls_back_cleanly_on_import_error(self):
        import builtins

        real_import = builtins.__import__

        def block_clip_import(name, *args, **kwargs):
            if name.endswith('services.image_search') or name == 'products_app.services.image_search':
                raise ImportError('torch not installed')
            return real_import(name, *args, **kwargs)

        fake_results = [
            {'product_id': self.red_prod.pk, 'product_name': self.red_prod.name, 'similarity': 0.91},
            {'product_id': self.blue_prod.pk, 'product_name': self.blue_prod.name, 'similarity': 0.42},
        ]
        upload = SimpleUploadedFile('red_mug.jpg', self._make_jpeg_bytes((220, 20, 20)), content_type='image/jpeg')

        with patch('builtins.__import__', side_effect=block_clip_import), \
             patch('products_app.services.image_search_fallback.search_products_by_image_lightweight', return_value=fake_results):
            res = self.client.post(reverse('image-search'), {'image': upload}, follow=True)

        self.assertEqual(res.status_code, 200)
        self.assertContains(res, 'Visual Search Results')
        self.assertContains(res, 'red_mug.jpg')
        self.assertContains(res, 'Red Ceramic Mug')







