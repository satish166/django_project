import base64
import hashlib
import hmac
import json
import secrets
import time

from django.conf import settings
from django.contrib.auth import get_user_model
from rest_framework import exceptions
from rest_framework.authentication import BaseAuthentication
from rest_framework.response import Response
from rest_framework.views import exception_handler as drf_exception_handler

AGENT_JWT_AUDIENCE = 'verve-agent'
AGENT_JWT_TTL_SECONDS = 900  # 15 minutes


class ServiceUnavailableError(exceptions.APIException):
    status_code = 503
    default_detail = 'Service is not configured right now.'
    default_code = 'not_configured'


def _b64url_encode(data: bytes) -> str:
    return base64.urlsafe_b64encode(data).rstrip(b'=').decode('ascii')


def _b64url_decode(segment: str) -> bytes:
    padding = '=' * (-len(segment) % 4)
    return base64.urlsafe_b64decode((segment + padding).encode('ascii'))


def get_agent_jwt_secret() -> str:
    """Return dedicated AGENT_JWT_SECRET; never fall back to Django SECRET_KEY."""
    secret = (getattr(settings, 'AGENT_JWT_SECRET', '') or '').strip()
    if not secret:
        raise RuntimeError('AGENT_JWT_SECRET is not configured.')
    return secret


def user_role(user) -> str:
    """Always derive role from live DB flag, never from token claims."""
    return 'admin' if user.is_staff else 'customer'


def issue_agent_jwt(user, ttl_seconds: int = AGENT_JWT_TTL_SECONDS) -> tuple[str, int]:
    """Mint a short-lived HS256 JWT scoped to aud='verve-agent' using stdlib crypto."""
    secret = get_agent_jwt_secret().encode('utf-8')
    now = int(time.time())
    header = {'alg': 'HS256', 'typ': 'JWT'}
    payload = {
        'sub': str(user.pk),
        'role': user_role(user),  # informational only
        'aud': AGENT_JWT_AUDIENCE,
        'iat': now,
        'exp': now + ttl_seconds,
        'jti': secrets.token_urlsafe(16),
    }
    header_b64 = _b64url_encode(json.dumps(header, separators=(',', ':'), sort_keys=True).encode('utf-8'))
    payload_b64 = _b64url_encode(json.dumps(payload, separators=(',', ':'), sort_keys=True).encode('utf-8'))
    signing_input = f'{header_b64}.{payload_b64}'.encode('ascii')
    sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    return f'{header_b64}.{payload_b64}.{_b64url_encode(sig)}', ttl_seconds


def decode_agent_jwt(token: str) -> dict:
    """Verify HS256 signature, exp, aud='verve-agent', jti, and sub claims."""
    secret = get_agent_jwt_secret().encode('utf-8')
    parts = token.split('.')
    if len(parts) != 3:
        raise exceptions.AuthenticationFailed('Malformed authentication token.')

    header_b64, payload_b64, sig_b64 = parts
    try:
        header = json.loads(_b64url_decode(header_b64).decode('utf-8'))
        payload = json.loads(_b64url_decode(payload_b64).decode('utf-8'))
        actual_sig = _b64url_decode(sig_b64)
    except Exception as exc:
        raise exceptions.AuthenticationFailed('Invalid token encoding.') from exc

    if not isinstance(header, dict) or header.get('alg') != 'HS256':
        raise exceptions.AuthenticationFailed('Unsupported token algorithm.')
    if not isinstance(payload, dict):
        raise exceptions.AuthenticationFailed('Invalid token payload.')

    signing_input = f'{header_b64}.{payload_b64}'.encode('ascii')
    expected_sig = hmac.new(secret, signing_input, hashlib.sha256).digest()
    if not hmac.compare_digest(actual_sig, expected_sig):
        raise exceptions.AuthenticationFailed('Invalid token signature.')

    if payload.get('aud') != AGENT_JWT_AUDIENCE:
        raise exceptions.AuthenticationFailed('Invalid token audience.')

    jti = payload.get('jti')
    if not isinstance(jti, str) or not jti.strip():
        raise exceptions.AuthenticationFailed('Token missing jti claim.')

    exp = payload.get('exp')
    if not isinstance(exp, (int, float)) or isinstance(exp, bool):
        raise exceptions.AuthenticationFailed('Token missing exp claim.')
    if int(time.time()) >= exp:
        raise exceptions.AuthenticationFailed('Token has expired.')

    sub = payload.get('sub')
    if sub is None or str(sub).strip() == '':
        raise exceptions.AuthenticationFailed('Token missing sub claim.')

    return payload


class AgentJWTAuthentication(BaseAuthentication):
    """Authenticate /api/agent/* requests strictly via Authorization: Bearer <JWT>."""

    keyword = 'Bearer'

    def authenticate(self, request):
        auth_header = request.META.get('HTTP_AUTHORIZATION', '').strip()
        if not auth_header:
            return None

        parts = auth_header.split()
        if len(parts) != 2 or parts[0] != self.keyword:
            raise exceptions.AuthenticationFailed('Use Authorization: Bearer <token>.')

        try:
            payload = decode_agent_jwt(parts[1])
        except RuntimeError as exc:
            raise ServiceUnavailableError(str(exc)) from exc

        try:
            user_id = int(payload['sub'])
        except (TypeError, ValueError) as exc:
            raise exceptions.AuthenticationFailed('Invalid token subject.') from exc

        user = get_user_model().objects.filter(pk=user_id, is_active=True).first()
        if user is None:
            raise exceptions.AuthenticationFailed('User account not found or inactive.')

        return (user, payload)

    def authenticate_header(self, request):
        return f'{self.keyword} realm="{AGENT_JWT_AUDIENCE}"'


def agent_error(code: str, message: str, status: int = 400, **extra) -> Response:
    """Standardized error envelope for all /api/agent/* endpoints."""
    error_body = {'code': code, 'message': message}
    error_body.update(extra)
    return Response({'ok': False, 'error': error_body}, status=status)


def agent_exception_handler(exc, context):
    """Format DRF auth/permission/404/validation exceptions into the /api/agent/* envelope."""
    response = drf_exception_handler(exc, context)
    if response is None:
        return None

    status_code = response.status_code
    if isinstance(exc, (exceptions.NotAuthenticated, exceptions.AuthenticationFailed)):
        code = 'unauthorized'
    elif isinstance(exc, exceptions.PermissionDenied):
        code = 'forbidden'
    elif isinstance(exc, exceptions.NotFound):
        code = 'not_found'
    elif isinstance(exc, exceptions.Throttled):
        code = 'rate_limited'
    elif isinstance(exc, RuntimeError) or status_code == 503:
        code = 'not_configured'
    elif status_code >= 500:
        code = 'server_error'
    else:
        code = 'invalid_request'

    detail = response.data.get('detail') if isinstance(response.data, dict) else None
    message = str(detail) if detail is not None else 'Request could not be completed.'
    response.data = {'ok': False, 'error': {'code': code, 'message': message}}
    return response
