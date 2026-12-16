"""Bridge between Django shipping details and delivery_ml ETA regression model."""

from datetime import date, timedelta
import logging

from django.utils import timezone

logger = logging.getLogger(__name__)

_LOCAL_STATES = {'punjab', 'chandigarh'}
_NEARBY_STATES = {'delhi', 'haryana', 'uttar pradesh', 'rajasthan', 'uttarakhand'}
_REMOTE_STATES = {
    'himachal pradesh',
    'jammu and kashmir',
    'ladakh',
    'arunachal pradesh',
    'sikkim',
    'meghalaya',
    'nagaland',
    'mizoram',
    'manipur',
    'tripura',
    'andaman and nicobar islands',
    'andaman and nicobar',
    'lakshadweep',
}


def get_zone_tier(pincode, state=''):
    """Map Indian PIN code and state to shipping zone tier (0=local .. 3=remote/hilly)."""
    pin = str(pincode or '').strip()
    norm_state = ' '.join((state or '').strip().lower().split())

    if norm_state in _LOCAL_STATES or pin.startswith(('160', '140', '141', '144')):
        return 0
    if norm_state in _REMOTE_STATES or pin.startswith(('17', '18', '19', '79')):
        return 3
    if norm_state in _NEARBY_STATES or pin.startswith(('110', '12', '13', '20', '30')):
        return 1
    return 2


def _add_business_days(start_date, num_days):
    current = start_date
    added = 0
    while added < num_days:
        current += timedelta(days=1)
        if current.weekday() != 6:  # Skip Sundays
            added += 1
    return current


def _fallback_eta(zone_tier, start_date):
    min_days = 2 + zone_tier
    max_days = min_days + 1
    date_from = _add_business_days(start_date, min_days)
    date_to = _add_business_days(start_date, max_days)
    return {
        'predicted_days': float(min_days + 0.5),
        'min_days': min_days,
        'max_days': max_days,
        'estimated_date_from': date_from.isoformat(),
        'estimated_date_to': date_to.isoformat(),
        'date_to': date_to,
        'display_text': f"Expected delivery: {date_from.strftime('%d %b')} - {date_to.strftime('%d %b')} ({min_days}-{max_days} days)",
        'zone_tier': zone_tier,
        'source': 'fallback',
    }


def estimate_delivery_eta(pincode, state='', total_items=1, payment_method='cod', when=None):
    """Predict delivery ETA via delivery_ml.predict with safe rule-based fallback."""
    pin = str(pincode or '').strip()
    clean_state = (state or '').strip()
    zone_tier = get_zone_tier(pin, clean_state)

    local_dt = timezone.localtime(when or timezone.now())
    order_date = local_dt.date()
    is_festival = 1 if local_dt.month in {10, 11} else 0
    method = (payment_method or 'cod').strip().lower()
    method = method if method in {'cod', 'online'} else 'cod'

    features = {
        'pincode': pin,
        'state': clean_state or 'Unknown',
        'zone_tier': zone_tier,
        'order_hour': local_dt.hour,
        'order_day': local_dt.weekday(),
        'total_items': max(1, int(total_items or 1)),
        'payment_method': method,
        'is_festival_season': is_festival,
    }

    try:
        from delivery_ml.predict import predict_delivery_eta

        result = predict_delivery_eta(features, order_date=order_date)
        return {
            **result,
            'date_to': date.fromisoformat(result['estimated_date_to']),
            'zone_tier': zone_tier,
            'source': 'ml',
        }
    except Exception:
        logger.exception('Delivery ETA prediction failed; using fallback rule-based estimate.')
        return _fallback_eta(zone_tier, order_date)
