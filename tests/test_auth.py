"""Automated offline unit test suite for Layer 1: Identity & Access Management (`src.core.auth`).

Verifies:
- HTTP 401 enforcement when `Authorization: Bearer <token>` is missing, malformed, forged, expired, or revoked.
- `HTTPBearer` security scheme metadata (`FirebaseBearerAuth`, `auto_error=False`, `JWT`).
- `check_revoked=True` enforcement, `UserDisabledError` (HTTP 403), and `CertificateFetchError` / `FirebaseError` (HTTP 503).
- Email verification (`email_verified`), `AUTH_ALLOWED_EMAIL_DOMAINS`, and RBAC `require_roles` / `AUTH_REQUIRE_EXPLICIT_ROLE` policies.
- Extraction of `AuthenticatedUser` claims (`uid`, `email`, `name`, `email_verified`, `roles`).
- Path-traversal and unsafe UID rejection (`^[a-zA-Z0-9_-]{1,128}$`).
- Local development bypass (`AUTH_DISABLED=true` + `X-Dev-User-Id`) and fail-closed enforcement on Cloud Run (`K_SERVICE` set).
- `delete_identity_user` deletion, `UserNotFoundError` idempotency, local bypass, and upstream error propagation.
"""

import os
from typing import List
import unittest
from unittest.mock import MagicMock, patch

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from firebase_admin import auth as firebase_auth
from firebase_admin import exceptions as firebase_exceptions

from src.core.auth import (
    AuthenticatedUser,
    bearer_scheme,
    delete_identity_user,
    get_current_user,
    get_current_user_info,
    require_roles,
    verify_bearer_token,
)
from src.core.compliance import register_audit_listener
from src.core.config import get_google_cloud_project
from src.core.logger import setup_logging

logger = setup_logging(name="tests.auth")


def _build_test_app() -> FastAPI:
    """Builds a minimal FastAPI application mounting auth and RBAC inspection routes.

    Returns:
        Configured `FastAPI` instance with `/whoami`, `/me`, `/viewer-read`,
        `/user-write`, and `/admin-only` routes.
    """
    app = FastAPI()

    @app.get("/whoami")
    def whoami(uid: str = Depends(get_current_user)):
        """Returns the authenticated tenant UID."""
        return {"uid": uid}

    @app.get("/me")
    def me(user: AuthenticatedUser = Depends(get_current_user_info)):
        """Returns the serialized `AuthenticatedUser` profile."""
        return user.model_dump()

    @app.get("/viewer-read")
    def viewer_read(
        user: AuthenticatedUser = Depends(require_roles("viewer", "user", "admin")),
    ):
        """Read-only route accepting `viewer`, `user`, or `admin`."""
        return {"uid": user.uid, "roles": list(user.roles)}

    @app.post("/user-write")
    def user_write(
        user: AuthenticatedUser = Depends(require_roles("user", "admin")),
    ):
        """Mutating route accepting `user` or `admin`."""
        return {"uid": user.uid, "roles": list(user.roles)}

    @app.delete("/admin-only")
    def admin_only(
        user: AuthenticatedUser = Depends(require_roles("admin")),
    ):
        """Administrative route restricted to `admin`."""
        return {"uid": user.uid, "roles": list(user.roles)}

    return app


class TestBackendAuthModule(unittest.TestCase):
    """Unit tests for Firebase / Identity Platform JWT verification, RBAC, and identity deletion."""

    def setUp(self) -> None:
        """Initializes the FastAPI `TestClient`, offline base env, and audit listener."""
        self.client = TestClient(_build_test_app())
        self.base_env = {
            "GOOGLE_CLOUD_PROJECT": get_google_cloud_project() or "interactive-rag",
            "AUTH_DISABLED": "false",
            "K_SERVICE": "",
            "AUTH_CHECK_REVOKED": "true",
            "AUTH_REQUIRE_EMAIL_VERIFIED": "true",
            "AUTH_ALLOWED_EMAIL_DOMAINS": "",
            "AUTH_REQUIRE_EXPLICIT_ROLE": "false",
        }
        self.audit_events: List[dict] = []
        self._unsub = register_audit_listener(self.audit_events.append)

    def tearDown(self) -> None:
        """Unsubscribes the in-memory audit event listener."""
        self._unsub()

    def test_01_missing_authorization_header_returns_401(self) -> None:
        """Verifies requests without an `Authorization` header return HTTP 401 with `WWW-Authenticate: Bearer`."""
        with patch.dict(os.environ, self.base_env, clear=False):
            resp = self.client.get("/whoami")
            self.assertEqual(resp.status_code, 401)
            self.assertEqual(resp.headers.get("WWW-Authenticate"), "Bearer")

    def test_02_malformed_authorization_headers_return_401(self) -> None:
        """Verifies non-Bearer or empty Bearer `Authorization` headers return HTTP 401."""
        with patch.dict(os.environ, self.base_env, clear=False):
            for header_val in ["Basic dXNlcjpwYXNz", "Bearer", "Bearer    ", "Token abc123"]:
                resp = self.client.get("/whoami", headers={"Authorization": header_val})
                self.assertEqual(resp.status_code, 401, f"Expected 401 for header {header_val!r}")

    def test_03_forged_jwt_rejected_by_firebase_sdk(self) -> None:
        """Verifies an unsigned/forged JWT string is rejected with HTTP 401 by the Firebase Admin SDK."""
        forged_jwt = (
            "eyJhbGciOiJSUzI1NiIsInR5cCI6IkpXVCJ9."
            "eyJzdWIiOiJhdHRhY2tlciIsImF1ZCI6InRlc3QtZ2NwLXByb2plY3QifQ."
            "invalidsignature"
        )
        with patch.dict(os.environ, self.base_env, clear=False):
            resp = self.client.get("/whoami", headers={"Authorization": f"Bearer {forged_jwt}"})
            self.assertEqual(resp.status_code, 401)

    def test_04_valid_verified_token_extracts_uid_and_profile_with_revocation_check(self) -> None:
        """Verifies verified token claims populate `AuthenticatedUser` and enforce `check_revoked=True`."""
        mock_claims = {
            "uid": "user_alice_01",
            "email": "alice@example.com",
            "name": "Alice",
            "email_verified": True,
        }
        with patch.dict(os.environ, self.base_env, clear=False), patch(
            "src.core.auth.firebase_auth.verify_id_token", return_value=mock_claims
        ) as mock_verify:
            resp = self.client.get("/me", headers={"Authorization": "Bearer valid.jwt.token"})
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(
                resp.json(),
                {
                    "uid": "user_alice_01",
                    "email": "alice@example.com",
                    "name": "Alice",
                    "email_verified": True,
                    "roles": ["user"],
                },
            )
            mock_verify.assert_called_once()
            self.assertTrue(mock_verify.call_args.kwargs.get("check_revoked"))

    def test_05_expired_token_returns_401(self) -> None:
        """Verifies `ExpiredIdTokenError` maps cleanly to HTTP 401 with an expiration detail message."""
        with patch.dict(os.environ, self.base_env, clear=False), patch(
            "src.core.auth.firebase_auth.verify_id_token",
            side_effect=firebase_auth.ExpiredIdTokenError("Token expired", cause=None),
        ):
            resp = self.client.get("/whoami", headers={"Authorization": "Bearer expired.jwt.token"})
            self.assertEqual(resp.status_code, 401)
            self.assertIn("expired", resp.json()["detail"].lower())

    def test_06_path_traversal_uids_are_blocked(self) -> None:
        """Verifies UIDs containing path-traversal sequences, slashes, spaces, or excessive length return HTTP 401."""
        unsafe_uids = [
            "../other_user",
            "../../etc/passwd",
            "alice/bob",
            "alice\\bob",
            "user with spaces",
            "",
            "a" * 129,
        ]
        for bad_uid in unsafe_uids:
            with patch.dict(os.environ, self.base_env, clear=False), patch(
                "src.core.auth.firebase_auth.verify_id_token",
                return_value={"uid": bad_uid, "email_verified": True},
            ):
                resp = self.client.get("/whoami", headers={"Authorization": "Bearer token"})
                self.assertEqual(resp.status_code, 401, f"Unsafe uid {bad_uid!r} should fail")

    def test_07_local_auth_bypass_works_only_outside_cloud_run(self) -> None:
        """Verifies `AUTH_DISABLED=true` allows `DEV_USER_ID` and `X-Dev-User-Id` locally while blocking traversal UIDs."""
        local_bypass_env = {
            **self.base_env,
            "AUTH_DISABLED": "true",
            "DEV_USER_ID": "local-tester",
            "K_SERVICE": "",
        }
        with patch.dict(os.environ, local_bypass_env, clear=False):
            resp_default = self.client.get("/whoami")
            self.assertEqual(resp_default.status_code, 200)
            self.assertEqual(resp_default.json()["uid"], "local-tester")

            resp_bob = self.client.get("/whoami", headers={"X-Dev-User-Id": "tenant_bob"})
            self.assertEqual(resp_bob.status_code, 200)
            self.assertEqual(resp_bob.json()["uid"], "tenant_bob")

            resp_traversal = self.client.get("/whoami", headers={"X-Dev-User-Id": "../tenant_alice"})
            self.assertEqual(resp_traversal.status_code, 401)

    def test_08_cloud_run_blocks_auth_bypass_even_if_misconfigured(self) -> None:
        """Verifies `AUTH_DISABLED=true` is ignored whenever `K_SERVICE` indicates a Cloud Run runtime."""
        cloud_run_env = {
            **self.base_env,
            "AUTH_DISABLED": "true",
            "K_SERVICE": "interactive-rag-ingestion-prod",
        }
        with patch.dict(os.environ, cloud_run_env, clear=False):
            resp = self.client.get("/whoami", headers={"X-Dev-User-Id": "attacker"})
            self.assertEqual(resp.status_code, 401)

    def test_09_http_bearer_security_scheme_configuration(self) -> None:
        """Verifies `bearer_scheme` configures OpenAPI `FirebaseBearerAuth` (`HTTPBearer`) without breaking bypass."""
        self.assertEqual(bearer_scheme.scheme_name, "FirebaseBearerAuth")
        self.assertFalse(bearer_scheme.auto_error)
        dumped_model = bearer_scheme.model.model_dump(mode="json", by_alias=True)
        self.assertEqual(dumped_model["type"], "http")
        self.assertEqual(dumped_model["scheme"], "bearer")
        self.assertEqual(dumped_model["bearerFormat"], "JWT")

    def test_10_revoked_disabled_and_provider_error_mappings(self) -> None:
        """Verifies `RevokedIdTokenError` (401), `UserDisabledError` (403), and provider failures (503)."""
        with patch.dict(os.environ, self.base_env, clear=False):
            self.audit_events.clear()
            with patch(
                "src.core.auth.firebase_auth.verify_id_token",
                side_effect=firebase_auth.RevokedIdTokenError("Revoked"),
            ):
                r_revoked = self.client.get(
                    "/whoami", headers={"Authorization": "Bearer revoked.jwt"}
                )
            self.assertEqual(r_revoked.status_code, 401)
            self.assertEqual(r_revoked.headers.get("WWW-Authenticate"), "Bearer")
            self.assertIn("revoked", r_revoked.json()["detail"].lower())
            self.assertEqual(self.audit_events[-1]["reason"], "revoked_token")

            self.audit_events.clear()
            with patch(
                "src.core.auth.firebase_auth.verify_id_token",
                side_effect=firebase_auth.UserDisabledError("Disabled"),
            ):
                r_disabled = self.client.get(
                    "/whoami", headers={"Authorization": "Bearer disabled.jwt"}
                )
            self.assertEqual(r_disabled.status_code, 403)
            self.assertIn("disabled", r_disabled.json()["detail"].lower())
            self.assertEqual(self.audit_events[-1]["reason"], "user_disabled")

            self.audit_events.clear()
            with patch(
                "src.core.auth.firebase_auth.verify_id_token",
                side_effect=firebase_auth.CertificateFetchError("Cert fetch error", cause=None),
            ):
                r_cert = self.client.get(
                    "/whoami", headers={"Authorization": "Bearer cert-err.jwt"}
                )
            self.assertEqual(r_cert.status_code, 503)
            self.assertEqual(self.audit_events[-1]["reason"], "certificate_fetch_error")

            self.audit_events.clear()
            with patch(
                "src.core.auth.firebase_auth.verify_id_token",
                side_effect=firebase_exceptions.UnavailableError("Identity Platform outage"),
            ):
                r_rpc = self.client.get(
                    "/whoami", headers={"Authorization": "Bearer rpc-err.jwt"}
                )
            self.assertEqual(r_rpc.status_code, 503)
            self.assertEqual(self.audit_events[-1]["reason"], "identity_provider_unavailable")

        with patch.dict(
            os.environ, {**self.base_env, "AUTH_CHECK_REVOKED": "false"}, clear=False
        ), patch(
            "src.core.auth.firebase_auth.verify_id_token",
            return_value={"uid": "user_no_revoke", "email_verified": True},
        ) as mock_verify_no_revoke:
            resp = self.client.get("/whoami", headers={"Authorization": "Bearer ok.jwt"})
            self.assertEqual(resp.status_code, 200)
            self.assertFalse(mock_verify_no_revoke.call_args.kwargs.get("check_revoked"))

    def test_11_email_verification_and_domain_allowlist_enforcement(self) -> None:
        """Verifies `AUTH_REQUIRE_EMAIL_VERIFIED` and `AUTH_ALLOWED_EMAIL_DOMAINS` reject unauthorized accounts with 403."""
        unverified_claims = {
            "uid": "user_unverified",
            "email": "alice@corp.example.com",
            "email_verified": False,
        }
        with patch.dict(os.environ, self.base_env, clear=False), patch(
            "src.core.auth.firebase_auth.verify_id_token", return_value=unverified_claims
        ):
            self.audit_events.clear()
            r_unverified = self.client.get("/whoami", headers={"Authorization": "Bearer jwt"})
            self.assertEqual(r_unverified.status_code, 403)
            self.assertIn("verified email", r_unverified.json()["detail"].lower())
            self.assertEqual(self.audit_events[-1]["reason"], "email_not_verified")

        with patch.dict(
            os.environ, {**self.base_env, "AUTH_REQUIRE_EMAIL_VERIFIED": "false"}, clear=False
        ), patch(
            "src.core.auth.firebase_auth.verify_id_token", return_value=unverified_claims
        ):
            r_opt_out = self.client.get("/whoami", headers={"Authorization": "Bearer jwt"})
            self.assertEqual(r_opt_out.status_code, 200)

        domain_env = {
            **self.base_env,
            "AUTH_REQUIRE_EMAIL_VERIFIED": "false",
            "AUTH_ALLOWED_EMAIL_DOMAINS": "@corp.example.com, partner.org",
        }
        with patch.dict(os.environ, domain_env, clear=False):
            with patch(
                "src.core.auth.firebase_auth.verify_id_token", return_value=unverified_claims
            ):
                r_dom_unverified = self.client.get(
                    "/whoami", headers={"Authorization": "Bearer jwt"}
                )
                self.assertEqual(r_dom_unverified.status_code, 403)

            with patch(
                "src.core.auth.firebase_auth.verify_id_token",
                return_value={
                    "uid": "user_outsider",
                    "email": "eve@gmail.com",
                    "email_verified": True,
                },
            ):
                self.audit_events.clear()
                r_bad_dom = self.client.get("/whoami", headers={"Authorization": "Bearer jwt"})
                self.assertEqual(r_bad_dom.status_code, 403)
                self.assertEqual(self.audit_events[-1]["reason"], "email_domain_not_allowed")

            with patch(
                "src.core.auth.firebase_auth.verify_id_token",
                return_value={
                    "uid": "user_partner",
                    "email": "bob@Partner.ORG",
                    "email_verified": True,
                },
            ):
                r_good_dom = self.client.get("/whoami", headers={"Authorization": "Bearer jwt"})
                self.assertEqual(r_good_dom.status_code, 200)
                self.assertEqual(r_good_dom.json()["uid"], "user_partner")

    def test_12_rbac_require_roles_and_explicit_role_claim_policies(self) -> None:
        """Verifies `require_roles` enforces role hierarchies (200/403) and `AUTH_REQUIRE_EXPLICIT_ROLE` rejects missing claims."""
        with self.assertRaises(ValueError):
            require_roles()

        with patch.dict(os.environ, self.base_env, clear=False):
            # Viewer can read but cannot mutate or run admin actions
            with patch(
                "src.core.auth.firebase_auth.verify_id_token",
                return_value={
                    "uid": "viewer_1",
                    "email": "viewer@example.com",
                    "email_verified": True,
                    "role": "viewer",
                },
            ):
                self.assertEqual(
                    self.client.get("/viewer-read", headers={"Authorization": "Bearer jwt"}).status_code,
                    200,
                )
                self.audit_events.clear()
                r_deny_write = self.client.post(
                    "/user-write", headers={"Authorization": "Bearer jwt"}
                )
                self.assertEqual(r_deny_write.status_code, 403)
                self.assertEqual(self.audit_events[-1]["reason"], "insufficient_role")
                self.assertEqual(
                    self.client.delete("/admin-only", headers={"Authorization": "Bearer jwt"}).status_code,
                    403,
                )

            # Standard user defaults to ("user",) when claim omitted
            with patch(
                "src.core.auth.firebase_auth.verify_id_token",
                return_value={
                    "uid": "user_1",
                    "email": "user@example.com",
                    "email_verified": True,
                },
            ):
                self.assertEqual(
                    self.client.get("/viewer-read", headers={"Authorization": "Bearer jwt"}).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.post("/user-write", headers={"Authorization": "Bearer jwt"}).status_code,
                    200,
                )
                self.assertEqual(
                    self.client.delete("/admin-only", headers={"Authorization": "Bearer jwt"}).status_code,
                    403,
                )

            # Admin with mixed-case roles list succeeds everywhere
            with patch(
                "src.core.auth.firebase_auth.verify_id_token",
                return_value={
                    "uid": "admin_1",
                    "email": "admin@example.com",
                    "email_verified": True,
                    "roles": ["ADMIN", "user", "unknown_ignored"],
                },
            ):
                r_admin = self.client.delete("/admin-only", headers={"Authorization": "Bearer jwt"})
                self.assertEqual(r_admin.status_code, 200)
                self.assertEqual(r_admin.json()["roles"], ["admin", "user"])

        with patch.dict(
            os.environ, {**self.base_env, "AUTH_REQUIRE_EXPLICIT_ROLE": "true"}, clear=False
        ), patch(
            "src.core.auth.firebase_auth.verify_id_token",
            return_value={
                "uid": "user_no_role",
                "email": "norole@example.com",
                "email_verified": True,
                "roles": ["guest"],
            },
        ):
            self.audit_events.clear()
            r_missing_role = self.client.get(
                "/viewer-read", headers={"Authorization": "Bearer jwt"}
            )
            self.assertEqual(r_missing_role.status_code, 403)
            self.assertEqual(self.audit_events[-1]["reason"], "missing_required_role")

        with patch.dict(
            os.environ, {**self.base_env, "AUTH_DISABLED": "true", "K_SERVICE": ""}, clear=False
        ):
            self.assertEqual(self.client.delete("/admin-only").status_code, 200)

    def test_13_delete_identity_user_deleted_idempotent_bypass_and_errors(self) -> None:
        """Verifies `delete_identity_user` handles deleted, `UserNotFoundError`, local bypass, and Firebase errors."""
        fake_app = MagicMock()
        with patch.dict(os.environ, self.base_env, clear=False), patch(
            "src.core.auth.init_firebase", return_value=fake_app
        ):
            with patch("src.core.auth.firebase_auth.delete_user") as mock_del:
                status_deleted = delete_identity_user("user_alice_01")
                self.assertEqual(status_deleted, "deleted")
                mock_del.assert_called_once_with("user_alice_01", app=fake_app)

            with patch(
                "src.core.auth.firebase_auth.delete_user",
                side_effect=firebase_auth.UserNotFoundError("Already gone"),
            ):
                status_missing = delete_identity_user("user_alice_01")
                self.assertEqual(status_missing, "not_found")

            with patch(
                "src.core.auth.firebase_auth.delete_user",
                side_effect=firebase_exceptions.UnavailableError("Identity RPC error"),
            ):
                with self.assertRaises(firebase_exceptions.FirebaseError):
                    delete_identity_user("user_alice_01")

        with patch.dict(
            os.environ, {**self.base_env, "AUTH_DISABLED": "true", "K_SERVICE": ""}, clear=False
        ), patch("src.core.auth.firebase_auth.delete_user") as mock_del_local:
            self.assertEqual(delete_identity_user("user_alice_01"), "skipped_local_bypass")
            mock_del_local.assert_not_called()

        with patch.dict(
            os.environ,
            {**self.base_env, "AUTH_DISABLED": "true", "K_SERVICE": "agent-api"},
            clear=False,
        ), patch("src.core.auth.init_firebase", return_value=fake_app), patch(
            "src.core.auth.firebase_auth.delete_user"
        ) as mock_del_cloud:
            self.assertEqual(delete_identity_user("user_alice_01"), "deleted")
            mock_del_cloud.assert_called_once_with("user_alice_01", app=fake_app)


if __name__ == "__main__":
    live_token = os.getenv("ID_TOKEN", "").strip()
    if live_token:
        logger.info("ID_TOKEN detected in environment — verifying live Firebase/Identity Platform token...")
        claims = verify_bearer_token(live_token)
        logger.info(
            f"Live token verified successfully! uid={claims.get('uid')!r}, email={claims.get('email')!r}"
        )

    logger.info("Running Layer 1 Authentication unit test suite...")
    unittest.main(verbosity=2)
