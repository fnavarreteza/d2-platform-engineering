"""Unit tests for Google Cloud IAP JWT, OIDC auth, and public LB console."""

from __future__ import annotations

import base64
import json

from absl.testing import absltest
from fastapi import testclient

from gke_day2_platform import auth
from gke_day2_platform import models
from gke_day2_platform import server


class GoogleAuthAndPublicLbTest(absltest.TestCase):

  def _make_iap_verifier(self, claims_by_token: dict[str, dict[str, object]]):
    def _verify(token: str, expected_audience: str | None):
      del expected_audience
      if token not in claims_by_token:
        raise ValueError('invalid signature')
      return claims_by_token[token]

    return _verify

  def test_iap_strict_rejects_spoofed_email_header_without_jwt(self):
    verifier = auth.GoogleAuthVerifier(
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        iap_jwt_verifier=self._make_iap_verifier({}),
    )
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        public_lb_enabled=True,
        auth_verifier=verifier,
    )
    client = testclient.TestClient(api)

    health = client.get('/healthz')
    self.assertEqual(health.status_code, 200)
    self.assertEqual(health.json()['auth_mode'], 'iap_strict')
    self.assertTrue(health.json()['public_lb_enabled'])

    spoofed = client.get(
        '/v1/me',
        headers={
            'X-Goog-Authenticated-User-Email': 'accounts.google.com:admin@example.com'
        },
    )
    self.assertEqual(spoofed.status_code, 401)

  def test_iap_strict_accepts_verified_jwt_and_bootstrap_admin(self):
    verifier = auth.GoogleAuthVerifier(
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        iap_jwt_verifier=self._make_iap_verifier({
            'valid-admin-jwt': {
                'iss': auth.IAP_ISSUER,
                'aud': '/projects/1122334455/global/backendServices/987654321',
                'email': 'alice@company.com',
                'sub': 'accounts.google.com:10001',
            },
            'wrong-project-jwt': {
                'iss': auth.IAP_ISSUER,
                'aud': '/projects/9999999999/global/backendServices/987654321',
                'email': 'alice@company.com',
                'sub': 'accounts.google.com:10001',
            },
            'unknown-user-jwt': {
                'iss': auth.IAP_ISSUER,
                'aud': '/projects/1122334455/global/backendServices/987654321',
                'email': 'bob@company.com',
                'sub': 'accounts.google.com:10002',
            },
        }),
    )
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        bootstrap_admin_emails=('alice@company.com',),
        public_lb_enabled=True,
        auth_verifier=verifier,
    )
    client = testclient.TestClient(api)

    # Wrong backend project audience is rejected with 401.
    wrong_proj = client.get(
        '/v1/me', headers={'X-Goog-IAP-JWT-Assertion': 'wrong-project-jwt'}
    )
    self.assertEqual(wrong_proj.status_code, 401)

    # Bootstrapped Google Cloud admin succeeds and receives IAP logout link.
    session = client.get(
        '/v1/auth/session',
        headers={'X-Goog-IAP-JWT-Assertion': 'valid-admin-jwt'},
    )
    self.assertEqual(session.status_code, 200)
    self.assertTrue(session.json()['authenticated'])
    self.assertTrue(session.json()['authorized'])
    self.assertEqual(session.json()['auth_method'], 'iap_jwt')
    self.assertEqual(session.json()['iap_logout_url'], auth.IAP_LOGOUT_PATH)
    self.assertEqual(session.json()['user']['role'], 'admin')

    me = client.get(
        '/v1/me', headers={'X-Goog-IAP-JWT-Assertion': 'valid-admin-jwt'}
    )
    self.assertEqual(me.status_code, 200)
    self.assertEqual(me.json()['email'], 'alice@company.com')

    # Unregistered IAP user gets authorized=False on session and 403 on /v1/me.
    bob_session = client.get(
        '/v1/auth/session',
        headers={'X-Goog-IAP-JWT-Assertion': 'unknown-user-jwt'},
    )
    self.assertEqual(bob_session.status_code, 200)
    self.assertTrue(bob_session.json()['authenticated'])
    self.assertFalse(bob_session.json()['authorized'])
    self.assertEqual(
        client.get(
            '/v1/me',
            headers={'X-Goog-IAP-JWT-Assertion': 'unknown-user-jwt'},
        ).status_code,
        403,
    )

  def test_auto_provision_iap_viewer_grants_viewer_role(self):
    verifier = auth.GoogleAuthVerifier(
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_expected_audience='/projects/1122334455/global/backendServices/99',
        iap_jwt_verifier=self._make_iap_verifier({
            'viewer-jwt': {
                'iss': auth.IAP_ISSUER,
                'aud': '/projects/1122334455/global/backendServices/99',
                'email': 'new-viewer@company.com',
                'sub': 'accounts.google.com:20001',
            },
        }),
    )
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_expected_audience='/projects/1122334455/global/backendServices/99',
        auto_provision_iap_viewer=True,
        public_lb_enabled=True,
        auth_verifier=verifier,
    )
    client = testclient.TestClient(api)

    me = client.get(
        '/v1/me', headers={'X-Goog-IAP-JWT-Assertion': 'viewer-jwt'}
    )
    self.assertEqual(me.status_code, 200)
    self.assertEqual(me.json()['email'], 'new-viewer@company.com')
    self.assertEqual(me.json()['role'], 'viewer')

  def test_oidc_bearer_and_pubsub_push_validation(self):
    invoker_sa = 'day2-adk-invoker@example-platform-pilot.iam.gserviceaccount.com'
    verifier = auth.GoogleAuthVerifier(
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        allowed_oidc_emails=(invoker_sa,),
        oidc_token_verifier=self._make_iap_verifier({
            'good-oidc': {
                'iss': 'https://accounts.google.com',
                'aud': 'https://gke-day2-adk-runtime-xyz.a.run.app',
                'email': invoker_sa,
                'email_verified': True,
                'sub': 'sa-123',
            },
            'rogue-oidc': {
                'iss': 'https://accounts.google.com',
                'aud': 'https://gke-day2-adk-runtime-xyz.a.run.app',
                'email': 'someone-else@evil.iam.gserviceaccount.com',
                'email_verified': True,
                'sub': 'sa-999',
            },
        }),
    )
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        invoker_sa_email=invoker_sa,
        auth_verifier=verifier,
    )
    client = testclient.TestClient(api)

    self.assertEqual(
        client.post(
            '/v1/day2/pubsub',
            headers={'Authorization': 'Bearer rogue-oidc'},
            json={'message': {'data': ''}},
        ).status_code,
        401,
    )

    me = client.get(
        '/v1/me', headers={'Authorization': 'Bearer good-oidc'}
    )
    self.assertEqual(me.status_code, 200)
    self.assertEqual(me.json()['role'], 'operator')
    self.assertEqual(me.json()['auth_method'], 'google_oidc')

    bad_payload = base64.b64encode(json.dumps({}).encode('utf-8')).decode(
        'ascii'
    )
    resp = client.post(
        '/v1/day2/pubsub',
        headers={'Authorization': 'Bearer good-oidc'},
        json={'message': {'data': bad_payload}},
    )
    self.assertEqual(resp.status_code, 422)

  def test_security_headers_docs_lockdown_and_no_default_users_in_iap_strict(
      self,
  ):
    verifier = auth.GoogleAuthVerifier(
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        iap_jwt_verifier=self._make_iap_verifier({
            'default-admin-jwt': {
                'iss': auth.IAP_ISSUER,
                'aud': '/projects/1122334455/global/backendServices/1',
                'email': 'admin@example.com',
                'sub': 'accounts.google.com:999',
            },
            'real-admin-jwt': {
                'iss': auth.IAP_ISSUER,
                'aud': '/projects/1122334455/global/backendServices/1',
                'email': 'alice@company.com',
                'sub': 'accounts.google.com:100',
            },
        }),
    )
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        bootstrap_admin_emails=('alice@company.com',),
        public_lb_enabled=True,
        auth_verifier=verifier,
    )
    client = testclient.TestClient(api)

    # OpenAPI / Swagger UI disabled in iap_strict mode.
    self.assertEqual(client.get('/docs').status_code, 404)
    self.assertEqual(client.get('/openapi.json').status_code, 404)

    # Strict HTTP security headers present on root and /v1/* endpoints.
    root_resp = client.get('/')
    self.assertEqual(root_resp.status_code, 200)
    self.assertEqual(root_resp.headers['x-frame-options'], 'DENY')
    self.assertEqual(root_resp.headers['x-content-type-options'], 'nosniff')
    self.assertIn("default-src 'self'", root_resp.headers['content-security-policy'])
    self.assertIn('max-age=31536000', root_resp.headers['strict-transport-security'])

    me_resp = client.get(
        '/v1/me', headers={'X-Goog-IAP-JWT-Assertion': 'real-admin-jwt'}
    )
    self.assertEqual(me_resp.status_code, 200)
    self.assertEqual(me_resp.headers['cache-control'], 'no-store')

    # Default @example.com admin is NOT seeded in iap_strict mode.
    self.assertEqual(
        client.get(
            '/v1/me',
            headers={'X-Goog-IAP-JWT-Assertion': 'default-admin-jwt'},
        ).status_code,
        403,
    )

  def test_empty_assigned_projects_fails_closed_and_audit_is_scoped(self):
    verifier = auth.GoogleAuthVerifier(
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        iap_jwt_verifier=self._make_iap_verifier({
            'admin-jwt': {
                'iss': auth.IAP_ISSUER,
                'aud': '/projects/1122334455/global/backendServices/1',
                'email': 'alice@company.com',
                'sub': 'sub-admin',
            },
            'empty-viewer-jwt': {
                'iss': auth.IAP_ISSUER,
                'aud': '/projects/1122334455/global/backendServices/1',
                'email': 'scoped@company.com',
                'sub': 'sub-viewer',
            },
        }),
    )
    api = server.build_fastapi_app(
        autonomy_level=models.AutonomyLevel.L0_OBSERVER,
        auth_mode=models.AuthMode.IAP_STRICT,
        iap_project_number='1122334455',
        bootstrap_admin_emails=('alice@company.com',),
        auth_verifier=verifier,
    )
    client = testclient.TestClient(api)
    admin_hdr = {'X-Goog-IAP-JWT-Assertion': 'admin-jwt'}
    viewer_hdr = {'X-Goog-IAP-JWT-Assertion': 'empty-viewer-jwt'}

    # Malformed email rejected with 422.
    bad_user = client.post(
        '/v1/users',
        headers=admin_hdr,
        json={
            'email': 'not-an-email',
            'display_name': 'Bad',
            'role': 'viewer',
        },
    )
    self.assertEqual(bad_user.status_code, 422)

    # Create viewer with empty assigned_projects -> must see zero projects.
    created = client.post(
        '/v1/users',
        headers=admin_hdr,
        json={
            'email': 'scoped@company.com',
            'display_name': 'Scoped Viewer',
            'role': 'viewer',
            'assigned_projects': [],
        },
    )
    self.assertEqual(created.status_code, 201)

    self.assertEqual(
        client.get('/v1/projects', headers=viewer_hdr).json()['projects'], []
    )
    self.assertEqual(
        client.get(
            '/v1/resources',
            headers=viewer_hdr,
            params={'project_id': 'example-platform-pilot'},
        ).status_code,
        403,
    )
    # Viewer does not see admin's users:create audit entry.
    viewer_audit = client.get('/v1/audit', headers=viewer_hdr).json()['audit']
    self.assertFalse(any(e['tool_name'] == 'users:create' for e in viewer_audit))


if __name__ == '__main__':
  absltest.main()
