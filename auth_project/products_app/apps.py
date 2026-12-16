from django.apps import AppConfig


def _on_user_logged_in(sender, request, user, **kwargs):
    from .services import merge_session_cart_into_user, merge_session_wishlist_into_user

    merge_session_cart_into_user(request, user)
    merge_session_wishlist_into_user(request, user)


class ProductsAppConfig(AppConfig):
    name = 'products_app'

    def ready(self):
        from django.contrib.auth.signals import user_logged_in

        user_logged_in.connect(
            _on_user_logged_in,
            dispatch_uid='products_app_merge_session_cart',
        )
