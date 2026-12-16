import json
import re
import urllib.error
import urllib.request


PINCODE_RE = re.compile(r'^\d{6}$')
POSTAL_PINCODE_API_URL = 'https://api.postalpincode.in/pincode/{pincode}'


class PincodeLookupError(Exception):
    """Raised when a PIN code lookup fails validation, finds no record, or fails upstream."""

    def __init__(self, message, status_code=400):
        super().__init__(message)
        self.message = message
        self.status_code = status_code


def _pick_clean_value(*candidates):
    for candidate in candidates:
        value = ' '.join((candidate or '').split())
        if value and value.upper() not in {'NA', 'N/A', 'NULL', 'NONE'}:
            return value
    return ''


def fetch_city_state_by_pincode(pincode, timeout=6):
    """Fetch Indian city/district and state from https://api.postalpincode.in."""
    cleaned = (pincode or '').strip()
    if not PINCODE_RE.match(cleaned):
        raise PincodeLookupError('Enter a valid 6-digit Indian PIN code.', status_code=400)

    url = POSTAL_PINCODE_API_URL.format(pincode=cleaned)
    req = urllib.request.Request(
        url,
        headers={
            'Accept': 'application/json',
            'User-Agent': 'VerveStore/1.0',
        },
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as response:
            raw_body = response.read().decode('utf-8')
    except (urllib.error.URLError, TimeoutError, OSError) as exc:
        raise PincodeLookupError(
            'Unable to reach postal PIN service right now. You can enter city and state manually.',
            status_code=502,
        ) from exc

    try:
        payload = json.loads(raw_body)
    except ValueError as exc:
        raise PincodeLookupError(
            'Received an unexpected response from postal PIN service.',
            status_code=502,
        ) from exc

    if not isinstance(payload, list) or not payload:
        raise PincodeLookupError('No address details found for this PIN code.', status_code=404)

    first_entry = payload[0]
    if not isinstance(first_entry, dict) or first_entry.get('Status') != 'Success':
        raise PincodeLookupError('No records found for this 6-digit PIN code.', status_code=404)

    post_offices = first_entry.get('PostOffice') or []
    if not post_offices or not isinstance(post_offices, list):
        raise PincodeLookupError('No post office records found for this PIN code.', status_code=404)

    primary = post_offices[0] if isinstance(post_offices[0], dict) else {}
    state = _pick_clean_value(primary.get('State'))
    city = _pick_clean_value(
        primary.get('District'),
        primary.get('Block'),
        primary.get('Division'),
        primary.get('Region'),
        primary.get('Name'),
    )
    post_office = _pick_clean_value(primary.get('Name'))

    if not city and not state:
        raise PincodeLookupError('City and state could not be determined for this PIN code.', status_code=404)

    return {
        'pincode': cleaned,
        'city': city,
        'state': state,
        'post_office': post_office,
    }
