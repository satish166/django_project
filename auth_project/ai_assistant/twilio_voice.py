import base64
import hashlib
import hmac
import json
import logging
import re
import urllib.error
import urllib.parse
import urllib.request
from xml.sax.saxutils import escape

from django.conf import settings

logger = logging.getLogger('django.request')


class TwilioCallError(Exception):
    """Raised when the Twilio REST API returns an error or network failure."""


def normalize_phone_e164(raw_phone: str) -> str | None:
    """Convert Indian 10-digit or formatted phone numbers to E.164 (+91XXXXXXXXXX)."""
    raw = (raw_phone or '').strip()
    if not raw:
        return None
    if raw.startswith('+'):
        digits = re.sub(r'\D', '', raw)
        return f'+{digits}' if 10 <= len(digits) <= 15 else None

    digits = re.sub(r'\D', '', raw)
    if len(digits) == 11 and digits.startswith('0'):
        digits = digits[1:]
    if len(digits) == 10:
        return f'+91{digits}'
    if len(digits) == 12 and digits.startswith('91'):
        return f'+{digits}'
    if 10 <= len(digits) <= 15:
        return f'+{digits}'
    return None


def get_twilio_config() -> tuple[str, str, str]:
    """Return (account_sid, auth_token, from_number) or raise RuntimeError if unconfigured."""
    sid = (getattr(settings, 'TWILIO_ACCOUNT_SID', '') or '').strip()
    token = (getattr(settings, 'TWILIO_AUTH_TOKEN', '') or '').strip()
    from_number = (getattr(settings, 'TWILIO_PHONE_NUMBER', '') or '').strip()
    if not (sid and token and from_number):
        raise RuntimeError(
            'Twilio is not configured. Set TWILIO_ACCOUNT_SID, TWILIO_AUTH_TOKEN, and TWILIO_PHONE_NUMBER.'
        )
    return sid, token, from_number


def build_public_url(request, path: str) -> str:
    """Build external HTTPS URL for Twilio callbacks, honoring TWILIO_WEBHOOK_BASE_URL."""
    base = (getattr(settings, 'TWILIO_WEBHOOK_BASE_URL', '') or '').strip().rstrip('/')
    if base:
        return f'{base}{path}'
    return request.build_absolute_uri(path)


def compute_twilio_url_token(path: str) -> str:
    """Compute a per-path HMAC-SHA256 query token for Twilio Trial webhook verification."""
    token = (getattr(settings, 'TWILIO_AUTH_TOKEN', '') or '').strip()
    if not token:
        return ''
    return hmac.new(
        token.encode('utf-8'),
        f'twilio-webhook:{path}'.encode('utf-8'),
        hashlib.sha256,
    ).hexdigest()[:24]


def build_signed_public_url(request, path: str) -> str:
    """Build external HTTPS URL with a signed ?sig= token for Twilio Trial compatibility."""
    url = build_public_url(request, path)
    sig = compute_twilio_url_token(path)
    if not sig:
        return url
    sep = '&' if '?' in url else '?'
    return f'{url}{sep}sig={sig}'


def verify_twilio_signature(request) -> bool:
    """Verify Twilio X-Twilio-Signature header, or signed ?sig= token when header is omitted on Trial."""
    token = (getattr(settings, 'TWILIO_AUTH_TOKEN', '') or '').strip()
    if not token:
        logger.warning('Twilio signature check failed: TWILIO_AUTH_TOKEN missing')
        return False

    provided = (request.META.get('HTTP_X_TWILIO_SIGNATURE') or '').strip()
    if not provided:
        query_sig = (request.GET.get('sig') or '').strip()
        expected_sig = compute_twilio_url_token(request.path)
        if query_sig and expected_sig and hmac.compare_digest(query_sig, expected_sig):
            return True
        logger.warning(
            'Twilio signature check failed: X-Twilio-Signature header missing and ?sig invalid/absent (method=%s path=%s)',
            request.method,
            request.get_full_path(),
        )
        return False

    params = request.POST if request.method == 'POST' else {}
    param_suffix = ''.join(f'{k}{params[k]}' for k in sorted(params.keys()))
    candidate_urls = [build_public_url(request, request.get_full_path())]
    abs_url = request.build_absolute_uri()
    if abs_url not in candidate_urls:
        candidate_urls.append(abs_url)

    for url in candidate_urls:
        data_str = url + param_suffix
        digest = hmac.new(token.encode('utf-8'), data_str.encode('utf-8'), hashlib.sha1).digest()
        expected = base64.b64encode(digest).decode('ascii')
        if hmac.compare_digest(provided, expected):
            return True

    logger.warning(
        'Twilio signature mismatch: method=%s urls=%s post_keys=%s content_type=%s',
        request.method,
        candidate_urls,
        sorted(params.keys()),
        request.META.get('CONTENT_TYPE', ''),
    )
    return False


def build_delivery_twiml(order, gather_url: str) -> str:
    """Generate TwiML greeting the customer and gathering 1 (confirm) or 2 (reschedule)."""
    name = escape(order.shipping_name or 'Customer')
    order_num = escape(order.order_number)
    amount_note = ''
    if order.payment_method == order.PAYMENT_COD:
        amount_note = f' Please keep rupees {escape(str(order.total_amount))} ready for Cash on Delivery.'

    prompt = (
        f'Hello {name}, this is Verve Store calling about your order {order_num}, '
        f'scheduled for delivery today.{amount_note} '
        'Press 1 to confirm your delivery today, or press 2 to reschedule delivery for tomorrow.'
    )
    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Response>'
        f'<Gather numDigits="1" action="{escape(gather_url)}" method="POST" timeout="8">'
        f'<Say voice="Polly.Aditi" language="en-IN">{prompt}</Say>'
        '</Gather>'
        '<Say voice="Polly.Aditi" language="en-IN">We did not receive your response. Thank you for shopping with Verve Store.</Say>'
        '</Response>'
    )


def build_dtmf_response_twiml(digit: str, order) -> str:
    """Generate TwiML confirmation message after customer presses 1 or 2."""
    order_num = escape(order.order_number)
    if digit == '1':
        msg = f'Thank you! Delivery for order {order_num} is confirmed for today. Have a great day!'
    elif digit == '2':
        msg = f'Got it! Delivery for order {order_num} has been rescheduled to tomorrow. Thank you!'
    else:
        msg = 'Invalid option selected. Please check your Verve Store orders page for updates. Goodbye.'

    return (
        '<?xml version="1.0" encoding="UTF-8"?>'
        '<Response>'
        f'<Say voice="Polly.Aditi" language="en-IN">{msg}</Say>'
        '</Response>'
    )


def trigger_twilio_call(to_number: str, twiml_url: str, timeout: int = 15) -> dict:
    """Place an outbound voice call via Twilio REST API using stdlib urllib."""
    sid, token, from_number = get_twilio_config()
    endpoint = f'https://api.twilio.com/2010-04-01/Accounts/{sid}/Calls.json'
    payload = urllib.parse.urlencode({
        'To': to_number,
        'From': from_number,
        'Url': twiml_url,
    }).encode('utf-8')
    auth_b64 = base64.b64encode(f'{sid}:{token}'.encode('utf-8')).decode('ascii')
    req = urllib.request.Request(
        endpoint,
        data=payload,
        method='POST',
        headers={
            'Authorization': f'Basic {auth_b64}',
            'Content-Type': 'application/x-www-form-urlencoded',
        },
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return json.loads(resp.read().decode('utf-8'))
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode('utf-8', errors='replace')
        raise TwilioCallError(f'Twilio API error ({exc.code}): {err_body[:300]}') from exc
    except Exception as exc:
        raise TwilioCallError(f'Failed to reach Twilio API: {exc}') from exc
