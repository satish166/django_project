"""Bridge between Django Order/User records and the fraud_dl COD delivery-failure ANN."""

from decimal import Decimal
import logging

from django.db.models import Count, Q
from django.utils import timezone

from products_app.models import Order

logger = logging.getLogger(__name__)


def build_cod_order_features(user, total_amount, total_items, pincode, when=None):
    """Build the 11-feature dict expected by fraud_ml.fraud_dl.predict."""
    failure_q = Q(delivery_outcome=Order.OUTCOME_DELIVERY_FAILURE) | (
        Q(status=Order.STATUS_CANCELLED) & Q(order_notes__icontains='DELIVERY_FAILURE')
    )
    ordinary_cancel_q = (
        Q(status=Order.STATUS_CANCELLED)
        & ~Q(delivery_outcome=Order.OUTCOME_DELIVERY_FAILURE)
        & ~Q(order_notes__icontains='DELIVERY_FAILURE')
    )

    stats = Order.objects.filter(user=user).aggregate(
        previous_orders=Count('id'),
        previous_delivered=Count(
            'id',
            filter=Q(status__in=[Order.STATUS_DELIVERED, Order.STATUS_COMPLETED]),
        ),
        previous_delivery_failures=Count('id', filter=failure_q),
        previous_cancelled=Count('id', filter=ordinary_cancel_q),
    )

    previous_orders = int(stats['previous_orders'] or 0)
    previous_delivered = int(stats['previous_delivered'] or 0)
    previous_delivery_failures = int(stats['previous_delivery_failures'] or 0)
    previous_cancelled = int(stats['previous_cancelled'] or 0)

    local_dt = timezone.localtime(when or timezone.now())

    return {
        'order_amount': float(Decimal(total_amount)),
        'total_items': int(total_items),
        'previous_orders': previous_orders,
        'previous_delivered': previous_delivered,
        'previous_delivery_failures': previous_delivery_failures,
        'previous_cancelled': previous_cancelled,
        'customer_order_number': previous_orders + 1,
        'pincode': str(pincode or '').strip(),
        'order_hour': local_dt.hour,
        'order_day': local_dt.weekday(),
        'is_new_customer': int(previous_orders == 0),
    }


def score_cod_order(features):
    """Safely invoke the lazy-loaded ANN model; return None instead of breaking checkout."""
    try:
        from fraud_ml.fraud_dl.predict import predict_delivery_failure

        result = predict_delivery_failure(features)
        prob_pct = Decimal(str(result['failure_probability'])).quantize(Decimal('0.01'))
        risk_label = str(result.get('prediction') or '')[:32]
        return {
            'failure_probability': prob_pct,
            'risk_label': risk_label,
            'is_flagged_high_risk': risk_label == 'Delivery Failure',
            'raw': result,
        }
    except Exception:
        logger.exception('COD delivery-failure scoring failed; continuing checkout safely.')
        return None
