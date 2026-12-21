import base64
from decimal import Decimal
import hashlib
import hmac
import json
import time

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.test import Client, TestCase, override_settings
from django.urls import reverse

from ai_assistant.agent_auth import AGENT_JWT_AUDIENCE, issue_agent_jwt
from ai_assistant.models import AgentAuditLog, AgentIdempotencyKey
from auth_app.models import Address
from products_app.models import CartItem, Category, Order, Product

TEST_JWT_SECRET = 'test-only-dedicated-agent-jwt-secret-key-987654'


def _mint_custom_jwt(payload: dict, secret: str = TEST_JWT_SECRET) -> str:
    def b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b'=').decode('ascii')

    header_b64 = b64(json.dumps({'alg': 'HS256', 'typ': 'JWT'}, separators=(',', ':')).encode())
    payload_b64 = b64(json.dumps(payload, separators=(',', ':')).encode())
    sig = hmac.new(secret.encode(), f'{header_b64}.{payload_b64}'.encode(), hashlib.sha256).digest()
    return f'{header_b64}.{payload_b64}.{b64(sig)}'


@override_settings(AGENT_JWT_SECRET=TEST_JWT_SECRET)
class AgentAPITests(TestCase):
    def setUp(self):
        cache.clear()
        User = get_user_model()
        self.user_a = User.objects.create_user(
            username='asha',
            email='asha@example.com',
            password='password123',
            full_name='Asha K',
            first_name='Asha',
            last_name='K',
            phone='9876543210',
        )
        self.user_b = User.objects.create_user(
            username='rohan',
            email='rohan@example.com',
            password='password123',
            full_name='Rohan S',
        )
        self.admin = User.objects.create_user(
            username='staff_admin',
            email='admin@example.com',
            password='password123',
            is_staff=True,
        )
        self.category = Category.objects.create(name='Electronics', slug='electronics')
        self.headphones = Product.objects.create(
            category=self.category,
            name='Wireless Headphones',
            price=Decimal('1999.00'),
            cost_price=Decimal('900.00'),
            description='Comfortable audio.',
            image='https://example.com/hp.jpg',
            stock=5,
            available=True,
        )
        self.hidden_product = Product.objects.create(
            category=self.category,
            name='Hidden Item',
            price=Decimal('499.00'),
            cost_price=Decimal('100.00'),
            description='Not available.',
            stock=3,
            available=False,
        )
        self.zero_stock = Product.objects.create(
            category=self.category,
            name='Sold Out Earbuds',
            price=Decimal('999.00'),
            cost_price=Decimal('400.00'),
            description='Out of stock.',
            stock=0,
            available=True,
        )
        self.address_a = Address.objects.create(
            user=self.user_a,
            label=Address.LABEL_HOME,
            full_name='Asha K',
            phone='9876543210',
            address_line1='12 MG Road',
            address_line2='Sector 4',
            city='Chandigarh',
            state='Chandigarh',
            pincode='160017',
            is_default=True,
        )
        self.token_a, _ = issue_agent_jwt(self.user_a)
        self.token_b, _ = issue_agent_jwt(self.user_b)

    def _auth(self, token):
        return {'HTTP_AUTHORIZATION': f'Bearer {token}'}

    def _json_post(self, url, payload, token=None, extra_headers=None):
        headers = {}
        if token:
            headers.update(self._auth(token))
        if extra_headers:
            headers.update(extra_headers)
        return self.client.post(
            url,
            data=json.dumps(payload),
            content_type='application/json',
            **headers,
        )

    def _json_patch(self, url, payload, token=None):
        return self.client.patch(
            url,
            data=json.dumps(payload),
            content_type='application/json',
            **(self._auth(token) if token else {}),
        )

    # --- 0. Public /api/products/ & /api/categories/ security ---

    def test_products_and_categories_hide_cost_price_and_protect_writes(self):
        res = self.client.get(reverse('product-list'))
        self.assertEqual(res.status_code, 200)
        self.assertNotIn('cost_price', json.dumps(res.json()))

        detail = self.client.get(reverse('product-detail', args=[self.headphones.id]))
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn('cost_price', detail.json())

        # Anonymous write rejected
        create_anon = self.client.post(
            reverse('product-list'),
            data=json.dumps({
                'category': self.category.id,
                'name': 'Bad',
                'price': '100.00',
                'description': 'x',
                'stock': 1,
                'available': True,
            }),
            content_type='application/json',
        )
        self.assertIn(create_anon.status_code, {401, 403})

        # Non-staff customer write rejected
        self.client.force_login(self.user_a)
        create_cust = self.client.post(
            reverse('category-list'),
            data=json.dumps({'name': 'Hack', 'slug': 'hack'}),
            content_type='application/json',
        )
        self.assertEqual(create_cust.status_code, 403)
        del_cust = self.client.delete(reverse('product-detail', args=[self.headphones.id]))
        self.assertEqual(del_cust.status_code, 403)

        # Staff admin write allowed
        self.client.force_login(self.admin)
        create_ok = self.client.post(
            reverse('category-list'),
            data=json.dumps({'name': 'Audio', 'slug': 'audio'}),
            content_type='application/json',
        )
        self.assertEqual(create_ok.status_code, 201)

    # --- 1. Token & Me ---

    def test_token_endpoint_auth_csrf_rate_limit_and_missing_secret(self):
        url = reverse('agent-token')
        anon = self.client.post(url)
        self.assertEqual(anon.status_code, 401)
        self.assertEqual(anon.json()['ok'], False)

        # CSRF enforced
        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user_a)
        no_csrf = csrf_client.post(url)
        self.assertEqual(no_csrf.status_code, 403)

        # Valid session token mint + rate limit 10/min
        self.client.force_login(self.user_a)
        for i in range(10):
            ok_res = self.client.post(url)
            self.assertEqual(ok_res.status_code, 200, f'call {i}')
            body = ok_res.json()
            self.assertTrue(body['ok'])
            self.assertEqual(body['expires_in'], 900)
            self.assertEqual(body['user']['role'], 'customer')
            token = body['token']

        limited = self.client.post(url)
        self.assertEqual(limited.status_code, 429)
        self.assertEqual(limited.json()['error']['code'], 'rate_limited')

        # Missing secret returns 503 safely
        cache.clear()
        with override_settings(AGENT_JWT_SECRET=''):
            unconf = self.client.post(url)
            self.assertEqual(unconf.status_code, 503)

        # Verify /api/agent/me/
        me_res = self.client.get(reverse('agent-me'), **self._auth(token))
        self.assertEqual(me_res.status_code, 200)
        self.assertEqual(me_res.json()['user']['email'], 'asha@example.com')

    def test_jwt_verification_and_db_role_check(self):
        me_url = reverse('agent-me')
        now = int(time.time())

        # No header
        self.assertEqual(self.client.get(me_url).status_code, 401)
        # Wrong signature
        bad_sig = _mint_custom_jwt(
            {'sub': str(self.user_a.pk), 'aud': AGENT_JWT_AUDIENCE, 'exp': now + 300, 'jti': 'x1'},
            secret='wrong-secret',
        )
        self.assertEqual(self.client.get(me_url, **self._auth(bad_sig)).status_code, 401)
        # Wrong aud
        bad_aud = _mint_custom_jwt(
            {'sub': str(self.user_a.pk), 'aud': 'other', 'exp': now + 300, 'jti': 'x2'}
        )
        self.assertEqual(self.client.get(me_url, **self._auth(bad_aud)).status_code, 401)
        # Missing jti
        no_jti = _mint_custom_jwt(
            {'sub': str(self.user_a.pk), 'aud': AGENT_JWT_AUDIENCE, 'exp': now + 300}
        )
        self.assertEqual(self.client.get(me_url, **self._auth(no_jti)).status_code, 401)
        # Expired
        expired = _mint_custom_jwt(
            {'sub': str(self.user_a.pk), 'aud': AGENT_JWT_AUDIENCE, 'exp': now - 5, 'jti': 'x3'}
        )
        self.assertEqual(self.client.get(me_url, **self._auth(expired)).status_code, 401)
        # Claim says admin, DB says customer -> MUST return customer
        forged_role = _mint_custom_jwt(
            {'sub': str(self.user_a.pk), 'role': 'admin', 'aud': AGENT_JWT_AUDIENCE, 'exp': now + 300, 'jti': 'x4'}
        )
        res = self.client.get(me_url, **self._auth(forged_role))
        self.assertEqual(res.status_code, 200)
        self.assertEqual(res.json()['user']['role'], 'customer')

        # Inactive user rejected
        self.user_a.is_active = False
        self.user_a.save(update_fields=['is_active'])
        self.assertEqual(self.client.get(me_url, **self._auth(self.token_a)).status_code, 401)

    # --- 2. Cart ---

    def test_cart_crud_validation_and_isolation(self):
        # Not found / unavailable / out of stock / exceeds stock
        self.assertEqual(
            self._json_post(reverse('agent-cart-items'), {'product_id': 99999, 'quantity': 1}, self.token_a).json()['error']['code'],
            'product_not_found',
        )
        self.assertEqual(
            self._json_post(reverse('agent-cart-items'), {'product_id': self.hidden_product.id, 'quantity': 1}, self.token_a).json()['error']['code'],
            'product_unavailable',
        )
        self.assertEqual(
            self._json_post(reverse('agent-cart-items'), {'product_id': self.zero_stock.id, 'quantity': 1}, self.token_a).json()['error']['code'],
            'out_of_stock',
        )
        too_many = self._json_post(
            reverse('agent-cart-items'),
            {'product_id': self.headphones.id, 'quantity': 10},
            self.token_a,
        )
        self.assertEqual(too_many.status_code, 400)
        self.assertEqual(too_many.json()['error']['code'], 'quantity_exceeds_stock')
        self.assertEqual(too_many.json()['error']['available'], 5)

        # Add 2 units
        added = self._json_post(
            reverse('agent-cart-items'),
            {'product_id': self.headphones.id, 'quantity': 2},
            self.token_a,
        )
        self.assertEqual(added.status_code, 201)
        cart = added.json()['cart']
        self.assertEqual(cart['cart_count'], 2)
        self.assertEqual(cart['subtotal'], '3998.00')
        self.assertEqual(cart['discount'], '0.00')
        self.assertEqual(cart['final_amount'], '3998.00')
        self.assertEqual(cart['currency'], 'INR')
        item_id = cart['items'][0]['item_id']

        # Patch quantity 0 blocked
        zero_res = self._json_patch(reverse('agent-cart-item-detail', args=[item_id]), {'quantity': 0}, self.token_a)
        self.assertEqual(zero_res.status_code, 400)

        # Patch increment -> 3
        inc_res = self._json_patch(reverse('agent-cart-item-detail', args=[item_id]), {'action': 'increment'}, self.token_a)
        self.assertEqual(inc_res.status_code, 200)
        self.assertEqual(inc_res.json()['cart']['cart_count'], 3)

        # Patch quantity 1, then decrement blocked (must use DELETE)
        self._json_patch(reverse('agent-cart-item-detail', args=[item_id]), {'quantity': 1}, self.token_a)
        dec_block = self._json_patch(reverse('agent-cart-item-detail', args=[item_id]), {'action': 'decrement'}, self.token_a)
        self.assertEqual(dec_block.status_code, 400)

        # Cross-user delete -> 404
        cross_del = self.client.delete(reverse('agent-cart-item-detail', args=[item_id]), **self._auth(self.token_b))
        self.assertEqual(cross_del.status_code, 404)

        # Delete item
        del_res = self.client.delete(reverse('agent-cart-item-detail', args=[item_id]), **self._auth(self.token_a))
        self.assertEqual(del_res.status_code, 200)
        self.assertEqual(del_res.json()['cart']['cart_count'], 0)

    # --- 3. Addresses & Profile ---

    def test_addresses_and_profile_endpoints(self):
        # Create & patch address
        created = self._json_post(
            reverse('agent-addresses'),
            {
                'label': 'work',
                'full_name': 'Asha Office',
                'phone': '9988776655',
                'line1': 'Tower B, IT Park',
                'city': 'Mohali',
                'state': 'Punjab',
                'pincode': '160055',
            },
            self.token_a,
        )
        self.assertEqual(created.status_code, 201)
        addr_id = created.json()['address']['id']
        self.assertEqual(created.json()['address']['line1'], 'Tower B, IT Park')

        patched = self._json_patch(
            reverse('agent-address-detail', args=[addr_id]),
            {'city': 'Panchkula'},
            self.token_a,
        )
        self.assertEqual(patched.status_code, 200)
        self.assertEqual(patched.json()['address']['city'], 'Panchkula')

        # Cross-user address patch -> 404
        cross = self._json_patch(reverse('agent-address-detail', args=[addr_id]), {'city': 'X'}, self.token_b)
        self.assertEqual(cross.status_code, 404)

        # Profile allows explicit fields only
        prof_bad = self._json_patch(reverse('agent-profile'), {'email': 'hack@x.com'}, self.token_a)
        self.assertEqual(prof_bad.status_code, 400)
        self.assertEqual(prof_bad.json()['error']['code'], 'field_not_allowed')

        prof_ok = self._json_patch(
            reverse('agent-profile'),
            {'first_name': 'Asha', 'last_name': 'Kapoor', 'phone': '9123456789'},
            self.token_a,
        )
        self.assertEqual(prof_ok.status_code, 200)
        self.assertEqual(prof_ok.json()['profile']['phone'], '9123456789')

    # --- 4. Preview, Orders, Idempotency & Cancel ---

    def test_preview_idempotent_order_online_no_cards_and_cancel(self):
        CartItem.objects.create(user=self.user_a, product=self.headphones, quantity=2)

        # Preview performs no writes
        prev = self._json_post(
            reverse('agent-checkout-preview'),
            {'payment_method': 'cod', 'address_id': self.address_a.id},
            self.token_a,
        )
        self.assertEqual(prev.status_code, 200)
        self.assertEqual(prev.json()['cart']['final_amount'], '3998.00')
        self.assertIsNotNone(prev.json()['eta'])
        self.assertEqual(Order.objects.count(), 0)

        # Missing idempotency key / unconfirmed / card data / both address inputs
        self.assertEqual(
            self._json_post(reverse('agent-orders'), {'payment_method': 'cod', 'address_id': self.address_a.id, 'confirmed': True}, self.token_a).json()['error']['code'],
            'missing_idempotency_key',
        )
        idem = {'HTTP_IDEMPOTENCY_KEY': 'idem-key-1234567890'}
        self.assertEqual(
            self._json_post(reverse('agent-orders'), {'payment_method': 'cod', 'address_id': self.address_a.id, 'confirmed': False}, self.token_a, idem).json()['error']['code'],
            'confirmation_required',
        )
        self.assertEqual(
            self._json_post(reverse('agent-orders'), {'payment_method': 'online', 'address_id': self.address_a.id, 'confirmed': True, 'card_number': '4242'}, self.token_a, idem).json()['error']['code'],
            'card_data_not_allowed',
        )
        self.assertEqual(
            self._json_post(reverse('agent-orders'), {'payment_method': 'cod', 'address_id': self.address_a.id, 'shipping': {'city': 'X'}, 'confirmed': True}, self.token_a, idem).json()['error']['code'],
            'invalid_address',
        )

        # Valid COD order
        payload = {
            'payment_method': 'cod',
            'address_id': self.address_a.id,
            'shipping': None,
            'confirmed': True,
        }
        created = self._json_post(reverse('agent-orders'), payload, self.token_a, idem)
        self.assertEqual(created.status_code, 201)
        order_data = created.json()['order']
        self.assertEqual(order_data['payment_status'], 'not_required')
        self.assertEqual(order_data['total_amount'], '3998.00')
        self.assertNotIn('cod_failure_probability', json.dumps(created.json()))
        self.assertNotIn('cost_price', json.dumps(created.json()))
        self.headphones.refresh_from_db()
        self.assertEqual(self.headphones.stock, 3)
        self.assertEqual(CartItem.objects.filter(user=self.user_a).count(), 0)

        # Replay exact same key & body -> 200 replayed:true, no second order
        replayed = self._json_post(reverse('agent-orders'), payload, self.token_a, idem)
        self.assertEqual(replayed.status_code, 200)
        self.assertTrue(replayed.json()['replayed'])
        self.assertEqual(replayed.json()['order']['id'], order_data['id'])
        self.assertEqual(Order.objects.count(), 1)

        # Same key & different body -> 409 conflict
        conflict = self._json_post(
            reverse('agent-orders'),
            {**payload, 'order_notes': 'different'},
            self.token_a,
            idem,
        )
        self.assertEqual(conflict.status_code, 409)
        self.assertEqual(conflict.json()['error']['code'], 'idempotency_conflict')

        # Cross-user order read -> 404
        self.assertEqual(
            self.client.get(reverse('agent-order-detail', args=[order_data['id']]), **self._auth(self.token_b)).status_code,
            404,
        )

        # Owner tracking detail includes eta + tracking_steps
        detail = self.client.get(reverse('agent-order-detail', args=[order_data['id']]), **self._auth(self.token_a))
        self.assertEqual(detail.status_code, 200)
        self.assertIn('eta', detail.json()['order'])
        self.assertIn('tracking_steps', detail.json()['order'])

        # Cancel requires confirmed=true, then restores stock
        cancel_no_confirm = self._json_post(reverse('agent-order-cancel', args=[order_data['id']]), {'confirmed': False}, self.token_a)
        self.assertEqual(cancel_no_confirm.status_code, 400)

        cancelled = self._json_post(reverse('agent-order-cancel', args=[order_data['id']]), {'confirmed': True, 'reason': 'changed mind'}, self.token_a)
        self.assertEqual(cancelled.status_code, 200)
        self.assertEqual(cancelled.json()['order']['status'], 'cancelled')
        self.headphones.refresh_from_db()
        self.assertEqual(self.headphones.stock, 5)

        # Second cancel -> 409 order_not_cancellable
        again = self._json_post(reverse('agent-order-cancel', args=[order_data['id']]), {'confirmed': True}, self.token_a)
        self.assertEqual(again.status_code, 409)
        self.assertEqual(again.json()['error']['code'], 'order_not_cancellable')

        # Stock changed -> 409 without creating order
        CartItem.objects.create(user=self.user_a, product=self.headphones, quantity=99)
        stock_err = self._json_post(
            reverse('agent-orders'),
            payload,
            self.token_a,
            {'HTTP_IDEMPOTENCY_KEY': 'idem-key-stock-000001'},
        )
        self.assertEqual(stock_err.status_code, 409)
        self.assertEqual(stock_err.json()['error']['code'], 'stock_changed')
        self.assertEqual(stock_err.json()['error']['items'][0]['available'], 5)

        # Online order via chat is blocked until payment is completed on /checkout/ (no unpaid fake order)
        CartItem.objects.filter(user=self.user_a).update(quantity=1)
        online = self._json_post(
            reverse('agent-orders'),
            {'payment_method': 'online', 'address_id': self.address_a.id, 'confirmed': True},
            self.token_a,
            {'HTTP_IDEMPOTENCY_KEY': 'idem-key-online-00001'},
        )
        self.assertEqual(online.status_code, 409)
        self.assertEqual(online.json()['error']['code'], 'online_payment_requires_checkout')
        self.assertEqual(online.json()['error']['checkout_url'], '/checkout/')
        self.assertEqual(Order.objects.count(), 1)
        self.assertEqual(AgentIdempotencyKey.objects.filter(user=self.user_a).count(), 1)

    # --- 5. Phase 5 Admin APIs ---

    def test_admin_endpoints_enforce_db_staff_and_audit_logs(self):
        # Forged JWT with role=admin for non-staff user MUST get 403
        forged_admin = _mint_custom_jwt(
            {'sub': str(self.user_a.pk), 'role': 'admin', 'aud': AGENT_JWT_AUDIENCE, 'exp': int(time.time()) + 300, 'jti': 'adm-f1'}
        )
        self.assertEqual(
            self.client.get(reverse('agent-admin-orders'), **self._auth(forged_admin)).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(reverse('agent-admin-cod-risk'), **self._auth(forged_admin)).status_code,
            403,
        )

        admin_tok, _ = issue_agent_jwt(self.admin)
        order = Order.objects.create(
            user=self.user_a,
            order_number='VS-ADM-001',
            status=Order.STATUS_PENDING,
            payment_method=Order.PAYMENT_COD,
            shipping_name='Asha K',
            shipping_phone='9876543210',
            shipping_address_line1='12 MG Road',
            shipping_city='Chandigarh',
            shipping_state='Chandigarh',
            shipping_pincode='160017',
            total_amount=Decimal('1999.00'),
            cod_failure_probability=0.82,
            cod_risk_label='high',
        )
        from products_app.models import OrderItem
        OrderItem.objects.create(
            order=order,
            product=self.headphones,
            quantity=1,
            unit_price=self.headphones.price,
            unit_cost=self.headphones.cost_price,
        )

        # Admin orders list (masked email, no cost_price / cod_failure_probability)
        olist = self.client.get(reverse('agent-admin-orders'), **self._auth(admin_tok))
        self.assertEqual(olist.status_code, 200)
        self.assertEqual(olist.json()['results'][0]['customer']['email_masked'], 'a***@example.com')
        self.assertNotIn('cost_price', json.dumps(olist.json()))
        self.assertNotIn('cod_failure_probability', json.dumps(olist.json()))

        # Invalid transition pending -> delivered
        bad_tr = self._json_patch(
            reverse('agent-admin-order-status', args=[order.id]),
            {'status': 'delivered', 'confirmed': True},
            admin_tok,
        )
        self.assertEqual(bad_tr.status_code, 409)
        self.assertEqual(bad_tr.json()['error']['code'], 'invalid_transition')

        # Valid transitions: pending -> confirmed -> shipped -> cancelled (restores stock)
        self._json_patch(reverse('agent-admin-order-status', args=[order.id]), {'status': 'confirmed', 'confirmed': True}, admin_tok)
        self._json_patch(reverse('agent-admin-order-status', args=[order.id]), {'status': 'shipped', 'confirmed': True}, admin_tok)
        canc = self._json_patch(
            reverse('agent-admin-order-status', args=[order.id]),
            {'status': 'cancelled', 'note': 'return to origin', 'confirmed': True},
            admin_tok,
        )
        self.assertEqual(canc.status_code, 200)
        self.assertEqual(canc.json()['order']['status'], 'cancelled')
        self.headphones.refresh_from_db()
        self.assertEqual(self.headphones.stock, 6)

        # Admin products & stock update (negative rejected, idempotent replay)
        plist = self.client.get(reverse('agent-admin-products'), **self._auth(admin_tok))
        self.assertEqual(plist.status_code, 200)
        self.assertNotIn('cost_price', json.dumps(plist.json()))

        neg = self.client.patch(
            reverse('agent-admin-product-stock', args=[self.headphones.id]),
            data=json.dumps({'delta': -50, 'reason': 'bad count', 'confirmed': True}),
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY='adm-stock-key-00001',
            **self._auth(admin_tok),
        )
        self.assertEqual(neg.status_code, 422)
        self.assertEqual(neg.json()['error']['code'], 'negative_stock')

        stk_ok = self.client.patch(
            reverse('agent-admin-product-stock', args=[self.headphones.id]),
            data=json.dumps({'delta': 4, 'reason': 'restock', 'confirmed': True}),
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY='adm-stock-key-00002',
            **self._auth(admin_tok),
        )
        self.assertEqual(stk_ok.status_code, 200)
        self.assertEqual(stk_ok.json()['product']['stock'], 10)

        stk_replay = self.client.patch(
            reverse('agent-admin-product-stock', args=[self.headphones.id]),
            data=json.dumps({'delta': 4, 'reason': 'restock', 'confirmed': True}),
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY='adm-stock-key-00002',
            **self._auth(admin_tok),
        )
        self.assertEqual(stk_replay.status_code, 200)
        self.assertTrue(stk_replay.json()['replayed'])
        self.headphones.refresh_from_db()
        self.assertEqual(self.headphones.stock, 10)

        # Price >30% requires confirm_large_change
        big_price = self.client.patch(
            reverse('agent-admin-product-price', args=[self.headphones.id]),
            data=json.dumps({'price': '500.00', 'confirmed': True}),
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY='adm-price-key-00001',
            **self._auth(admin_tok),
        )
        self.assertEqual(big_price.status_code, 409)
        self.assertEqual(big_price.json()['error']['code'], 'large_price_change')

        price_ok = self.client.patch(
            reverse('agent-admin-product-price', args=[self.headphones.id]),
            data=json.dumps({'price': '500.00', 'confirmed': True, 'confirm_large_change': True}),
            content_type='application/json',
            HTTP_IDEMPOTENCY_KEY='adm-price-key-00002',
            **self._auth(admin_tok),
        )
        self.assertEqual(price_ok.status_code, 200)
        self.assertEqual(price_ok.json()['product']['price'], '500.00')

        # Low-stock & COD-risk reports
        low = self.client.get(reverse('agent-admin-low-stock') + '?threshold=5', **self._auth(admin_tok))
        self.assertEqual(low.status_code, 200)
        self.assertGreaterEqual(low.json()['count'], 1)

        order.status = Order.STATUS_PENDING
        order.save(update_fields=['status'])
        risk = self.client.get(reverse('agent-admin-cod-risk') + '?min_risk=0.7&status=pending', **self._auth(admin_tok))
        self.assertEqual(risk.status_code, 200)
        self.assertEqual(risk.json()['count'], 1)
        self.assertAlmostEqual(risk.json()['orders'][0]['cod_failure_probability'], 0.82, places=2)

        # Trending refresh rate-limited 1 / 5 minutes
        t1 = self._json_post(reverse('agent-admin-trending-refresh'), {'confirmed': True}, admin_tok)
        self.assertEqual(t1.status_code, 200)
        t2 = self._json_post(reverse('agent-admin-trending-refresh'), {'confirmed': True}, admin_tok)
        self.assertEqual(t2.status_code, 429)

        # Audit logs recorded
        self.assertGreaterEqual(AgentAuditLog.objects.count(), 6)

    # --- 6. Persistent Chat History ---

    def test_persistent_history_isolation_and_products(self):
        url = reverse('agent-history')
        self.assertEqual(self.client.get(url).status_code, 401)

        csrf_client = Client(enforce_csrf_checks=True)
        csrf_client.force_login(self.user_a)
        self.assertEqual(
            csrf_client.post(url, data=json.dumps({'role': 'user', 'content': 'hi'}), content_type='application/json').status_code,
            403,
        )

        self.client.force_login(self.user_a)
        self.assertEqual(self.client.get(url).json()['messages'], [])

        r1 = self.client.post(
            url,
            data=json.dumps({'role': 'user', 'content': 'show headphones', 'session_id': 'vv_sid_1'}),
            content_type='application/json',
        )
        self.assertEqual(r1.status_code, 201)

        r2 = self.client.post(
            url,
            data=json.dumps({
                'role': 'assistant',
                'content': 'Here is Wireless Headphones.',
                'session_id': 'vv_sid_1',
                'nav_path': '/products/3/',
                'products': [{'id': 3, 'name': 'Wireless Headphones', 'price': '1999.00', 'stock': 5, 'image': 'https://example.com/hp.jpg'}],
            }),
            content_type='application/json',
        )
        self.assertEqual(r2.status_code, 201)

        hist_a = self.client.get(url).json()
        self.assertEqual(hist_a['session_id'], 'vv_sid_1')
        self.assertEqual(len(hist_a['messages']), 2)
        self.assertEqual(hist_a['messages'][1]['products'][0]['image'], 'https://example.com/hp.jpg')
        self.assertEqual(hist_a['messages'][1]['nav_path'], '/products/3/')

        # User B MUST NOT see User A's history
        self.client.force_login(self.user_b)
        self.assertEqual(self.client.get(url).json()['messages'], [])

        # User B deleting cannot delete User A's history
        self.client.delete(url)
        self.client.force_login(self.user_a)
        self.assertEqual(len(self.client.get(url).json()['messages']), 2)

        # User A clears own history
        self.assertEqual(self.client.delete(url).status_code, 200)
        self.assertEqual(self.client.get(url).json()['messages'], [])

    # --- 7. Twilio Delivery-Day Voice Call & DTMF Webhooks ---

    def test_twilio_delivery_call_and_dtmf_webhooks(self):
        from datetime import timedelta
        from unittest.mock import patch
        from django.utils import timezone
        from ai_assistant.twilio_voice import normalize_phone_e164

        self.assertEqual(normalize_phone_e164('9876543210'), '+919876543210')
        self.assertEqual(normalize_phone_e164('09876543210'), '+919876543210')
        self.assertEqual(normalize_phone_e164('+91 98765-43210'), '+919876543210')

        today = timezone.localdate()
        order = Order.objects.create(
            user=self.user_a,
            order_number='VS-CALL-001',
            status=Order.STATUS_PENDING,
            payment_method=Order.PAYMENT_COD,
            shipping_name='Asha K',
            shipping_phone='9876543210',
            shipping_address_line1='12 MG Road',
            shipping_city='Chandigarh',
            shipping_state='Chandigarh',
            shipping_pincode='160017',
            estimated_delivery_date=today,
            total_amount=Decimal('1999.00'),
        )

        # Non-staff blocked
        self.assertEqual(
            self.client.get(reverse('agent-admin-orders-due-today'), **self._auth(self.token_a)).status_code,
            403,
        )

        admin_tok, _ = issue_agent_jwt(self.admin)
        due = self.client.get(reverse('agent-admin-orders-due-today'), **self._auth(admin_tok))
        self.assertEqual(due.status_code, 200)
        self.assertEqual(due.json()['count'], 1)
        self.assertEqual(due.json()['orders'][0]['phone_e164'], '+919876543210')

        # Unconfigured Twilio returns 503 safely
        call_url = reverse('agent-admin-delivery-call', args=[order.id])
        with override_settings(TWILIO_ACCOUNT_SID='', TWILIO_AUTH_TOKEN='', TWILIO_PHONE_NUMBER=''):
            unconf = self._json_post(call_url, {}, admin_tok)
        self.assertEqual(unconf.status_code, 503)

        # Configured + mocked Twilio REST API succeeds
        with override_settings(
            TWILIO_ACCOUNT_SID='AC_TEST_123',
            TWILIO_AUTH_TOKEN='twilio_test_secret_token',
            TWILIO_PHONE_NUMBER='+15550001111',
            TWILIO_WEBHOOK_BASE_URL='https://authproject-three.vercel.app',
        ):
            with patch(
                'ai_assistant.agent_admin_api_views.trigger_twilio_call',
                return_value={'sid': 'CA_TEST_999', 'status': 'queued'},
            ):
                ok_call = self._json_post(call_url, {}, admin_tok)
            self.assertEqual(ok_call.status_code, 200)
            self.assertEqual(ok_call.json()['call_sid'], 'CA_TEST_999')

            # Missing/invalid Twilio signature -> 403
            voice_path = reverse('agent-twilio-voice', args=[order.id])
            dtmf_path = reverse('agent-twilio-dtmf', args=[order.id])
            self.assertEqual(self.client.post(voice_path).status_code, 403)
            self.assertEqual(self.client.post(dtmf_path, {'Digits': '1'}).status_code, 403)

            # Signed ?sig= query token (used when Twilio Trial omits X-Twilio-Signature) -> 200
            from ai_assistant.twilio_voice import compute_twilio_url_token
            voice_sig = compute_twilio_url_token(voice_path)
            v_trial = self.client.post(f'{voice_path}?sig={voice_sig}')
            self.assertEqual(v_trial.status_code, 200)
            self.assertIn(b'<Gather', v_trial.content)

            def _sign(full_url: str, params: dict) -> str:
                msg = full_url + ''.join(f'{k}{params[k]}' for k in sorted(params.keys()))
                sig = hmac.new(b'twilio_test_secret_token', msg.encode('utf-8'), hashlib.sha1).digest()
                return base64.b64encode(sig).decode('ascii')

            # Valid signature on /voice/ returns TwiML <Gather>
            v_res = self.client.post(
                voice_path,
                HTTP_X_TWILIO_SIGNATURE=_sign(f'https://authproject-three.vercel.app{voice_path}', {}),
            )
            self.assertEqual(v_res.status_code, 200)
            self.assertIn(b'<Gather', v_res.content)

            # DTMF 1 confirms pending order
            d1_params = {'Digits': '1'}
            d1_res = self.client.post(
                dtmf_path,
                d1_params,
                HTTP_X_TWILIO_SIGNATURE=_sign(f'https://authproject-three.vercel.app{dtmf_path}', d1_params),
            )
            self.assertEqual(d1_res.status_code, 200)
            self.assertIn(b'confirmed for today', d1_res.content)
            order.refresh_from_db()
            self.assertEqual(order.status, Order.STATUS_CONFIRMED)

            # DTMF 2 reschedules ETA by +1 day
            d2_params = {'Digits': '2'}
            d2_res = self.client.post(
                dtmf_path,
                d2_params,
                HTTP_X_TWILIO_SIGNATURE=_sign(f'https://authproject-three.vercel.app{dtmf_path}', d2_params),
            )
            self.assertEqual(d2_res.status_code, 200)
            self.assertIn(b'rescheduled to tomorrow', d2_res.content)
            order.refresh_from_db()
            self.assertEqual(order.estimated_delivery_date, today + timedelta(days=1))

    def test_auto_order_lifecycle_and_delivery_code_verification(self):
        from datetime import timedelta
        from django.conf import settings
        from django.utils import timezone
        from products_app.services.order_lifecycle import (
            advance_order_lifecycle,
            generate_delivery_code,
            verify_delivery_code,
        )

        User = get_user_model()
        staff = User.objects.create_user(
            username='staff_lifecycle',
            email='staff_lifecycle@example.com',
            password='Password123!',
            is_staff=True,
        )
        customer = User.objects.create_user(
            username='cust_lifecycle',
            email='cust_lifecycle@example.com',
            password='Password123!',
        )
        today = timezone.localdate()
        order = Order.objects.create(
            user=customer,
            order_number='VS-LIFE-001',
            total_amount=Decimal('1999.00'),
            payment_method='cod',
            status=Order.STATUS_PENDING,
            shipping_name='Cust Lifecycle',
            shipping_phone='9876543210',
            shipping_address_line1='123 Test Street',
            shipping_city='Mumbai',
            shipping_state='Maharashtra',
            shipping_pincode='400001',
            estimated_delivery_date=today,
        )
        # Backdate created_at by 2 hours so pending -> confirmed triggers
        Order.objects.filter(pk=order.pk).update(created_at=timezone.now() - timedelta(hours=2))
        order.refresh_from_db()

        code = generate_delivery_code(order)
        self.assertEqual(len(code), 4)
        self.assertTrue(code.isdigit())
        self.assertTrue(verify_delivery_code(order, code))
        self.assertFalse(verify_delivery_code(order, '0000' if code != '0000' else '9999'))

        # Customer order detail page should NOT show delivery code while pending
        self.client.force_login(customer)
        detail_pending = self.client.get(f'/orders/{order.id}/')
        self.assertEqual(detail_pending.status_code, 200)
        self.assertNotIn(b'Delivery Verification Code', detail_pending.content)

        # Cron endpoint rejects missing/wrong bearer token
        unauth_cron = self.client.get('/api/agent/cron/advance-orders/')
        self.assertEqual(unauth_cron.status_code, 401)

        # Cron run 1: pending -> confirmed
        cron_1 = self.client.get(
            '/api/agent/cron/advance-orders/',
            HTTP_AUTHORIZATION=f'Bearer {issue_agent_jwt(staff)[0]}',
        )
        # issue_agent_jwt is an Agent JWT, not AGENT_JWT_SECRET; should return 401
        self.assertEqual(cron_1.status_code, 401)

        cron_ok_1 = self.client.get(
            '/api/agent/cron/advance-orders/',
            HTTP_AUTHORIZATION=f'Bearer {TEST_JWT_SECRET}',
        )
        self.assertEqual(cron_ok_1.status_code, 200)
        self.assertEqual(cron_ok_1.json()['counts']['confirmed'], 1)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_CONFIRMED)

        # Cron run 2: confirmed -> shipped (ETA <= today + 1 day)
        cron_ok_2 = self.client.get(
            '/api/agent/cron/advance-orders/',
            HTTP_AUTHORIZATION=f'Bearer {TEST_JWT_SECRET}',
        )
        self.assertEqual(cron_ok_2.status_code, 200)
        self.assertEqual(cron_ok_2.json()['counts']['shipped'], 1)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_SHIPPED)

        # Customer order detail page now shows the 4-digit Delivery Verification Code
        detail_shipped = self.client.get(f'/orders/{order.id}/')
        self.assertEqual(detail_shipped.status_code, 200)
        self.assertIn(b'Delivery Verification Code', detail_shipped.content)
        self.assertIn(code.encode('utf-8'), detail_shipped.content)

        # Admin verify-delivery with wrong code returns 400
        staff_token, _ = issue_agent_jwt(staff)
        wrong_code = '0000' if code != '0000' else '9999'
        bad_verify = self.client.post(
            f'/api/agent/admin/orders/{order.id}/verify-delivery/',
            data=json.dumps({'code': wrong_code, 'confirmed': True}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {staff_token}',
        )
        self.assertEqual(bad_verify.status_code, 400)
        self.assertEqual(bad_verify.json()['error']['code'], 'invalid_delivery_code')

        # Admin verify-delivery with correct code marks order delivered
        good_verify = self.client.post(
            f'/api/agent/admin/orders/{order.id}/verify-delivery/',
            data=json.dumps({'code': code, 'confirmed': True}),
            content_type='application/json',
            HTTP_AUTHORIZATION=f'Bearer {staff_token}',
        )
        self.assertEqual(good_verify.status_code, 200)
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_DELIVERED)
        self.assertIsNotNone(order.delivered_at)

        # After 24h from delivered_at, advance_order_lifecycle marks order completed
        Order.objects.filter(pk=order.pk).update(delivered_at=timezone.now() - timedelta(hours=25))
        summary_final = advance_order_lifecycle()
        self.assertIn(order.id, summary_final['completed'])
        order.refresh_from_db()
        self.assertEqual(order.status, Order.STATUS_COMPLETED)

        # Verify lifecycle emails were sent for confirmed, shipped (with 4-digit code), delivered, completed
        from django.core import mail
        subjects = [m.subject for m in mail.outbox if order.order_number in m.subject]
        self.assertTrue(any('Confirmed' in s for s in subjects))
        self.assertTrue(any(f'Code: {code}' in s for s in subjects))
        self.assertTrue(any('Delivered' in s for s in subjects))
        self.assertTrue(any('Completed' in s for s in subjects))
