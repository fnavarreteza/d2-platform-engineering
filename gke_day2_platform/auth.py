"""Google Cloud IAP JWT and OIDC authentication verification."""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
import re
from typing import Any

from absl import logging

from gke_day2_platform import models

IAP_JWT_HEADER = 'X-Goog-IAP-JWT-Assertion'
IAP_EMAIL_HEADER = 'X-Goog-Authenticated-User-Email'
IAP_ISSUER = 'https://cloud.google.com/iap'
IAP_CERTS_URL = 'https://www.gstatic.com/iap/verify/public_key'
IAP_LOGOUT_PATH = '/_gcp_iap/clear_login_cookie'
_GOOGLE_OIDC_ISSUERS = frozenset({'https://accounts.google.com', 'accounts.google.com'})

JwtVerifierFn = Callable[[str, str | None], Mapping[str, Any]]


class AuthError(ValueError):
  """Raised when an IAP assertion or OIDC bearer token fails verification."""


def parse_email_csv(raw: str) -> tuple[str, ...]:
  """Parses a comma-separated list of emails into deduplicated lowercase tuples."""
  seen: list[str] = []
  for part in raw.split(','):
    cleaned = part.strip().lower()
    if cleaned and cleaned not in seen:
      seen.append(cleaned)
  return tuple(seen)


def extract_iap_header_email(raw_header: str) -> str:
  """Extracts normalized email from X-Goog-Authenticated-User-Email."""
  cleaned = raw_header.strip()
  if not cleaned:
    return ''
  return cleaned.split(':', 1)[-1].strip().lower()


def _default_iap_jwt_verifier(
    token: str, expected_audience: str | None
) -> Mapping[str, Any]:
  from google.auth.transport import requests as google_requests  # pylint: disable=g-import-not-at-top
  from google.oauth2 import id_token  # pylint: disable=g-import-not-at-top

  return id_token.verify_token(
      token,
      google_requests.Request(),
      audience=expected_audience,
      certs_url=IAP_CERTS_URL,
  )


def _default_oidc_verifier(
    token: str, expected_audience: str | None
) -> Mapping[str, Any]:
  from google.auth.transport import requests as google_requests  # pylint: disable=g-import-not-at-top
  from google.oauth2 import id_token  # pylint: disable=g-import-not-at-top

  return id_token.verify_oauth2_token(
      token,
      google_requests.Request(),
      audience=expected_audience,
  )


class GoogleAuthVerifier:
  """Verifies Google Cloud IAP assertions, Google OIDC tokens, or dev headers."""

  def __init__(
      self,
      *,
      auth_mode: models.AuthMode = models.AuthMode.IAP_HEADER,
      iap_expected_audience: str = '',
      iap_project_number: str = '',
      oidc_expected_audience: str = '',
      allowed_oidc_emails: Iterable[str] = (),
      dev_user_email: str = '',
      iap_jwt_verifier: JwtVerifierFn | None = None,
      oidc_token_verifier: JwtVerifierFn | None = None,
  ) -> None:
    self.auth_mode = auth_mode
    self.iap_expected_audience = iap_expected_audience.strip()
    self.iap_project_number = iap_project_number.strip()
    self.oidc_expected_audience = oidc_expected_audience.strip()
    self.allowed_oidc_emails = frozenset(
        e.strip().lower() for e in allowed_oidc_emails if e.strip()
    )
    self.dev_user_email = dev_user_email.strip().lower()
    self._iap_jwt_verifier = iap_jwt_verifier or _default_iap_jwt_verifier
    self._oidc_token_verifier = oidc_token_verifier or _default_oidc_verifier

  def _verify_iap_jwt(self, token: str) -> models.AuthenticatedIdentity:
    if (
        not self.iap_expected_audience
        and not self.iap_project_number
        and self.auth_mode == models.AuthMode.IAP_STRICT
    ):
      raise AuthError(
          'IAP audience or project number must be configured in iap_strict mode.'
      )
    try:
      claims = self._iap_jwt_verifier(
          token, self.iap_expected_audience or None
      )
    except Exception as exc:  # pragma: no cover - defensive crypto wrapper
      raise AuthError(f'Invalid IAP JWT assertion: {exc}') from exc

    issuer = str(claims.get('iss') or '').strip()
    if issuer != IAP_ISSUER:
      raise AuthError(f'Unexpected IAP JWT issuer: {issuer!r}')

    audience = str(claims.get('aud') or '').strip()
    if self.iap_expected_audience:
      if audience != self.iap_expected_audience:
        raise AuthError('IAP JWT audience mismatch.')
    elif self.iap_project_number:
      pattern = (
          rf'/projects/{re.escape(self.iap_project_number)}'
          r'/global/backendServices/\d+'
      )
      if not re.fullmatch(pattern, audience):
        raise AuthError(
            f'IAP JWT audience {audience!r} does not match project '
            f'{self.iap_project_number!r}.'
        )

    email = str(claims.get('email') or '').strip().lower()
    if not email or '@' not in email:
      raise AuthError('IAP JWT assertion is missing a valid email claim.')

    subject = str(claims.get('sub') or '').strip()
    if not subject:
      raise AuthError('IAP JWT assertion is missing a subject claim.')

    return models.AuthenticatedIdentity(
        email=email,
        auth_method='iap_jwt',
        subject=subject,
        issuer=issuer,
        audience=audience,
    )

  def _verify_oidc_bearer(
      self, auth_header: str
  ) -> models.AuthenticatedIdentity | None:
    if not auth_header.lower().startswith('bearer '):
      return None
    token = auth_header.split(' ', 1)[1].strip()
    if not token:
      raise AuthError('Empty Bearer token.')
    if (
        self.auth_mode == models.AuthMode.IAP_STRICT
        and not self.oidc_expected_audience
        and not self.allowed_oidc_emails
    ):
      raise AuthError(
          'OIDC audience or allowed_oidc_emails must be configured for Bearer '
          'tokens in iap_strict mode.'
      )
    try:
      claims = self._oidc_token_verifier(
          token, self.oidc_expected_audience or None
      )
    except Exception as exc:  # pragma: no cover - defensive crypto wrapper
      raise AuthError(f'Invalid Google OIDC token: {exc}') from exc

    issuer = str(claims.get('iss') or '').strip()
    if issuer not in _GOOGLE_OIDC_ISSUERS:
      raise AuthError(f'Unexpected OIDC token issuer: {issuer!r}')

    audience = str(claims.get('aud') or '').strip()
    if self.oidc_expected_audience and audience != self.oidc_expected_audience:
      raise AuthError('OIDC token audience mismatch.')

    if claims.get('email_verified') is not True:
      raise AuthError('Google account email is not verified.')

    email = str(claims.get('email') or '').strip().lower()
    if not email or '@' not in email:
      raise AuthError('OIDC token is missing a valid email claim.')

    if self.allowed_oidc_emails and email not in self.allowed_oidc_emails:
      raise AuthError(f'OIDC caller {email!r} is not in allowed_oidc_emails.')

    return models.AuthenticatedIdentity(
        email=email,
        auth_method='google_oidc',
        subject=str(claims.get('sub') or ''),
        issuer=issuer,
        audience=audience,
    )

  def authenticate_headers(
      self, headers: Mapping[str, str]
  ) -> models.AuthenticatedIdentity | None:
    """Authenticates an incoming HTTP request from headers."""
    lowered = {k.lower(): v for k, v in headers.items()}

    iap_jwt = lowered.get(IAP_JWT_HEADER.lower(), '').strip()
    if iap_jwt:
      return self._verify_iap_jwt(iap_jwt)

    auth_header = lowered.get('authorization', '').strip()
    if auth_header:
      oidc_identity = self._verify_oidc_bearer(auth_header)
      if oidc_identity is not None:
        return oidc_identity

    if self.auth_mode == models.AuthMode.IAP_STRICT:
      if lowered.get(IAP_EMAIL_HEADER.lower(), '').strip():
        logging.warning(
            'Rejected unverified %s header without %s under iap_strict mode.',
            IAP_EMAIL_HEADER,
            IAP_JWT_HEADER,
        )
      return None

    if self.auth_mode == models.AuthMode.IAP_HEADER:
      header_email = extract_iap_header_email(
          lowered.get(IAP_EMAIL_HEADER.lower(), '')
      )
      if header_email:
        return models.AuthenticatedIdentity(
            email=header_email,
            auth_method='iap_header',
        )

    if self.dev_user_email:
      return models.AuthenticatedIdentity(
          email=self.dev_user_email,
          auth_method='dev_fallback',
      )

    if self.auth_mode == models.AuthMode.DEV:
      header_email = extract_iap_header_email(
          lowered.get(IAP_EMAIL_HEADER.lower(), '')
      )
      if header_email:
        return models.AuthenticatedIdentity(
            email=header_email,
            auth_method='iap_header',
        )

    return None
