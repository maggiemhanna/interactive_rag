"""Google Identity Platform / Firebase JWT authentication, RBAC, and tenant UID validation.

Implements Pillar 1 & Pillar 2 identity enforcement for FastAPI endpoints:
- Verifies RS256 Bearer ID tokens via the Firebase Admin SDK using Application Default Credentials,
  enforcing session revocation checks (`check_revoked=is_auth_check_revoked_enabled()`),
  disabled-account rejection, verified-email requirements, email domain allowlists, and RBAC roles.
- Validates user identifiers (`UID_PATTERN`) to prevent filesystem and GCS prefix path traversal.
- Supports local-only developer bypass (`AUTH_DISABLED=true`) while hard-blocking bypass in Cloud Run.
- Records structured `auth.failure` and `auth.authorization_denied` compliance audit events and
  provides `delete_identity_user()` for GDPR Art. 17 account erasure.
"""

import re
import threading
from typing import Any, Callable, Dict, List, Optional, Tuple

import firebase_admin
from fastapi import Depends, Header, HTTPException, Request, Security, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from firebase_admin import auth as firebase_auth
from firebase_admin import exceptions as firebase_exceptions
from pydantic import BaseModel

from src.core.compliance.audit import emit_audit_event
from src.core.config import (
    get_allowed_origins,
    get_auth_allowed_email_domains,
    get_dev_user_id,
    get_firebase_project_id,
    is_auth_check_revoked_enabled,
    is_auth_disabled,
    is_auth_require_email_verified,
    is_auth_require_explicit_role,
    is_cloud_run,
)
from src.core.context import set_request_uid
from src.core.logger import setup_logging

logger = setup_logging(name="core.auth")

# Strict allowlist pattern preventing path traversal when constructing `/tmp/chroma_db/{uid}` or GCS prefixes
UID_PATTERN = re.compile(r"^[a-zA-Z0-9_-]{1,128}$")

VALID_ROLES: frozenset[str] = frozenset({"viewer", "user", "admin"})

_firebase_init_lock = threading.Lock()

WWW_AUTHENTICATE_HEADER = {"WWW-Authenticate": "Bearer"}

bearer_scheme = HTTPBearer(
    auto_error=False,
    scheme_name="FirebaseBearerAuth",
    bearerFormat="JWT",
    description=(
        "Google Identity Platform / Firebase RS256 ID token "
        "(Authorization: Bearer <ID_TOKEN>)."
    ),
)


class AuthenticatedUser(BaseModel):
    """Verified user identity extracted from a Google Identity Platform / Firebase ID token.

    Attributes:
        uid: Path-safe unique user subject identifier.
        email: Optional primary email claim from the verified token.
        name: Optional display name claim from the verified token.
        email_verified: Whether the identity provider marked the email address as verified.
        roles: Normalized tuple of RBAC roles assigned to the user (`'viewer'`, `'user'`, `'admin'`).
    """

    uid: str
    email: Optional[str] = None
    name: Optional[str] = None
    email_verified: bool = False
    roles: Tuple[str, ...] = ("user",)


def validate_uid(uid: Optional[str]) -> str:
    """Validates that a user ID is safe for filesystem directory and GCS object prefix construction.

    Args:
        uid: Candidate user identifier extracted from JWT claims or local dev headers.

    Returns:
        Validated `uid` string matching `UID_PATTERN`.

    Raises:
        HTTPException: HTTP 401 if `uid` is missing, empty, overlong, or contains unsafe characters.
    """
    if not uid or not isinstance(uid, str) or not UID_PATTERN.match(uid):
        logger.warning("Rejected unsafe or malformed uid format.")
        emit_audit_event(
            "auth.failure",
            severity="WARNING",
            status="denied",
            reason="invalid_uid_format",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid user identifier format.",
            headers=WWW_AUTHENTICATE_HEADER,
        )
    return uid


def is_auth_bypassed() -> bool:
    """Checks whether local-only authentication bypass (`AUTH_DISABLED=true`) is active.

    Never allows bypass when `K_SERVICE` is set (Cloud Run), even if `AUTH_DISABLED=true`
    is accidentally configured in container environment variables.

    Returns:
        True only when `AUTH_DISABLED` is truthy and the service is not running in Cloud Run.
    """
    if not is_auth_disabled():
        return False

    if is_cloud_run():
        logger.error(
            "AUTH_DISABLED=true is set inside Cloud Run (K_SERVICE detected). "
            "Ignoring bypass and enforcing strict JWT verification."
        )
        return False

    return True


def init_firebase() -> firebase_admin.App:
    """Initializes the Firebase Admin SDK once per process using Application Default Credentials.

    Returns:
        Initialized `firebase_admin.App` singleton bound to the configured GCP project.

    Raises:
        HTTPException: HTTP 500 if neither `GOOGLE_CLOUD_PROJECT` nor `FIREBASE_PROJECT_ID` is set.
    """
    if firebase_admin._apps:
        return firebase_admin.get_app()

    with _firebase_init_lock:
        if firebase_admin._apps:
            return firebase_admin.get_app()

        project_id = get_firebase_project_id()
        if not project_id:
            logger.error(
                "GOOGLE_CLOUD_PROJECT (or FIREBASE_PROJECT_ID) must be configured to verify ID tokens."
            )
            raise HTTPException(
                status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
                detail="Server authentication configuration error: missing project ID.",
            )

        app = firebase_admin.initialize_app(options={"projectId": project_id})
        logger.info(f"Initialized Firebase Admin SDK for project '{project_id}'.")
        return app


def _extract_bearer_token(authorization: Optional[str]) -> str:
    """Extracts the raw JWT string from an `'Authorization: Bearer <ID_TOKEN>'` HTTP header.

    Args:
        authorization: Raw `Authorization` request header value, if present.

    Returns:
        Trimmed raw JWT token string.

    Raises:
        HTTPException: HTTP 401 if the header is missing or does not follow `Bearer <token>` syntax.
    """
    if not authorization:
        emit_audit_event(
            "auth.failure",
            severity="WARNING",
            status="denied",
            reason="missing_authorization_header",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing Authorization header. Expected 'Bearer <ID_TOKEN>'.",
            headers=WWW_AUTHENTICATE_HEADER,
        )

    parts = authorization.strip().split(" ", 1)
    if len(parts) != 2 or parts[0].lower() != "bearer" or not parts[1].strip():
        emit_audit_event(
            "auth.failure",
            severity="WARNING",
            status="denied",
            reason="malformed_authorization_header",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Malformed Authorization header. Expected 'Bearer <ID_TOKEN>'.",
            headers=WWW_AUTHENTICATE_HEADER,
        )

    return parts[1].strip()


def verify_bearer_token(token: str) -> Dict[str, Any]:
    """Verifies a Firebase / Google Identity Platform ID token and returns decoded claims.

    Enforces signature, expiry, and session revocation checks (`check_revoked`) and
    classifies disabled accounts (HTTP 403) and upstream identity-provider outages (HTTP 503)
    separately from invalid/expired client tokens (HTTP 401).

    Args:
        token: Raw RS256 JWT extracted from the `Authorization: Bearer` header.

    Returns:
        Dictionary of verified JWT claims (including `uid`/`sub`, `email`, `email_verified`, and `name`).

    Raises:
        HTTPException: HTTP 401 on expired, revoked, or invalid tokens; HTTP 403 when the user
            account is disabled; HTTP 503 when signing certificates or Identity Platform RPCs fail.
    """
    app = init_firebase()
    try:
        decoded_claims = firebase_auth.verify_id_token(
            token,
            app=app,
            check_revoked=is_auth_check_revoked_enabled(),
        )
        return decoded_claims
    except firebase_auth.ExpiredIdTokenError:
        emit_audit_event(
            "auth.failure",
            severity="WARNING",
            status="denied",
            reason="expired_token",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has expired.",
            headers=WWW_AUTHENTICATE_HEADER,
        )
    except firebase_auth.RevokedIdTokenError:
        emit_audit_event(
            "auth.failure",
            severity="WARNING",
            status="denied",
            reason="revoked_token",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication token has been revoked.",
            headers=WWW_AUTHENTICATE_HEADER,
        )
    except firebase_auth.UserDisabledError:
        logger.warning("Rejected authentication attempt for disabled user account.")
        emit_audit_event(
            "auth.failure",
            severity="WARNING",
            status="denied",
            reason="user_disabled",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="User account has been disabled.",
        )
    except firebase_auth.CertificateFetchError as e:
        logger.error(f"Failed to fetch Google public signing certificates: {e}")
        emit_audit_event(
            "auth.failure",
            severity="ERROR",
            status="error",
            reason="certificate_fetch_error",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Unable to verify authentication token at this time.",
        )
    except (firebase_auth.InvalidIdTokenError, ValueError) as e:
        logger.warning(f"Rejected invalid ID token: {e}")
        emit_audit_event(
            "auth.failure",
            severity="WARNING",
            status="denied",
            reason="invalid_token",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid authentication token.",
            headers=WWW_AUTHENTICATE_HEADER,
        )
    except firebase_exceptions.FirebaseError as e:
        logger.error(f"Identity Platform token verification RPC failed: {e}")
        emit_audit_event(
            "auth.failure",
            severity="ERROR",
            status="error",
            reason="identity_provider_unavailable",
        )
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail="Authentication provider is temporarily unavailable.",
        )
    except HTTPException:
        raise
    except Exception as e:
        logger.error(f"Unexpected error during ID token verification: {e}")
        emit_audit_event(
            "auth.failure",
            severity="WARNING",
            status="denied",
            reason="verification_error",
        )
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication failed.",
            headers=WWW_AUTHENTICATE_HEADER,
        )


def _extract_user_roles(claims: Dict[str, Any], uid: str) -> Tuple[str, ...]:
    """Extracts and normalizes RBAC roles from JWT custom claims (`roles` and `role`).

    Args:
        claims: Decoded JWT claim dictionary returned by Firebase Admin SDK.
        uid: Verified path-safe user identifier for audit attribution.

    Returns:
        Deduplicated tuple of normalized roles in `VALID_ROLES` (`('user',)` fallback unless
        `AUTH_REQUIRE_EXPLICIT_ROLE=true`).

    Raises:
        HTTPException: HTTP 403 if `AUTH_REQUIRE_EXPLICIT_ROLE=true` and no valid role claim exists.
    """
    candidates: List[str] = []
    raw_roles = claims.get("roles")
    if isinstance(raw_roles, (list, tuple, set)):
        for item in raw_roles:
            if isinstance(item, str):
                candidates.append(item.strip().lower())
    elif isinstance(raw_roles, str):
        for item in raw_roles.split(","):
            if item.strip():
                candidates.append(item.strip().lower())

    raw_role = claims.get("role")
    if isinstance(raw_role, str) and raw_role.strip():
        candidates.append(raw_role.strip().lower())

    normalized = tuple(dict.fromkeys(r for r in candidates if r in VALID_ROLES))
    if normalized:
        return normalized

    if is_auth_require_explicit_role():
        logger.warning(f"Authorization denied for uid='{uid}': missing required RBAC role claim.")
        emit_audit_event(
            "auth.authorization_denied",
            severity="WARNING",
            status="denied",
            uid=uid,
            reason="missing_required_role",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Account does not have an assigned access role.",
        )

    return ("user",)


def get_current_user_info(
    request: Request,
    credentials: Optional[HTTPAuthorizationCredentials] = Security(bearer_scheme),
    x_dev_user_id: Optional[str] = Header(
        default=None, alias="X-Dev-User-Id", include_in_schema=False
    ),
) -> AuthenticatedUser:
    """FastAPI dependency returning full verified user metadata (`uid`, `email`, `name`, `email_verified`, `roles`).

    Binds the verified `uid` into the active request's compliance audit context and enforces
    email verification, domain allowlist, and explicit RBAC role claim policies when enabled.

    Args:
        request: Incoming FastAPI `Request` used to inspect raw `Authorization` headers when needed.
        credentials: Optional Bearer credentials parsed by `HTTPBearer(auto_error=False)`.
        x_dev_user_id: Optional `X-Dev-User-Id` header honored only when `is_auth_bypassed()` is True.

    Returns:
        Verified `AuthenticatedUser` model instance.

    Raises:
        HTTPException: HTTP 401 when credentials are missing/invalid; HTTP 403 when email
            verification, domain allowlist, or required role claims fail; HTTP 503 if the
            identity provider cannot be reached.
    """
    if is_auth_bypassed():
        raw_dev_uid = (x_dev_user_id or get_dev_user_id()).strip()
        uid = validate_uid(raw_dev_uid)
        set_request_uid(uid)
        return AuthenticatedUser(
            uid=uid,
            email=f"{uid}@local.dev",
            name=f"Local Dev ({uid})",
            email_verified=True,
            roles=("user",),
        )

    if credentials and credentials.scheme.lower() == "bearer" and credentials.credentials.strip():
        token = credentials.credentials.strip()
    else:
        token = _extract_bearer_token(request.headers.get("authorization"))

    claims = verify_bearer_token(token)
    raw_uid = claims.get("uid") or claims.get("sub")
    uid = validate_uid(raw_uid)
    set_request_uid(uid)

    raw_email = claims.get("email")
    email = raw_email.strip() if isinstance(raw_email, str) and raw_email.strip() else None
    email_verified = claims.get("email_verified") is True
    allowed_domains = get_auth_allowed_email_domains()
    require_verified = is_auth_require_email_verified() or bool(allowed_domains)

    if require_verified and not email_verified:
        logger.warning(f"Authorization denied for uid='{uid}': email address is not verified.")
        emit_audit_event(
            "auth.authorization_denied",
            severity="WARNING",
            status="denied",
            uid=uid,
            reason="email_not_verified",
        )
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Verified email address is required.",
        )

    if allowed_domains:
        domain = email.rsplit("@", 1)[1].strip().lower() if email and "@" in email else ""
        if not domain or domain not in allowed_domains:
            logger.warning(f"Authorization denied for uid='{uid}': email domain not in allowlist.")
            emit_audit_event(
                "auth.authorization_denied",
                severity="WARNING",
                status="denied",
                uid=uid,
                reason="email_domain_not_allowed",
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="User email domain is not authorized for this application.",
            )

    roles = _extract_user_roles(claims, uid)

    return AuthenticatedUser(
        uid=uid,
        email=email,
        name=claims.get("name"),
        email_verified=email_verified,
        roles=roles,
    )


def get_current_user(
    user: AuthenticatedUser = Depends(get_current_user_info),
) -> str:
    """FastAPI dependency returning the verified, path-safe tenant `uid` string.

    Args:
        user: Verified `AuthenticatedUser` injected by `get_current_user_info`.

    Returns:
        Path-safe tenant `uid` string.
    """
    return user.uid


def require_roles(*allowed_roles: str) -> Callable[..., AuthenticatedUser]:
    """FastAPI dependency factory enforcing that the authenticated user holds one of `allowed_roles`.

    Bypasses role checks when `is_auth_bypassed()` is `True` (local `AUTH_DISABLED=true`
    outside Cloud Run), and emits `auth.authorization_denied` with HTTP 403 otherwise.

    Args:
        *allowed_roles: One or more permitted role identifiers (`'viewer'`, `'user'`, `'admin'`).

    Returns:
        FastAPI dependency callable resolving to the verified `AuthenticatedUser`.

    Raises:
        ValueError: If no non-empty allowed role names are supplied.
    """
    normalized_allowed = tuple(
        dict.fromkeys(
            role.strip().lower()
            for role in allowed_roles
            if isinstance(role, str) and role.strip()
        )
    )
    if not normalized_allowed:
        raise ValueError("require_roles() requires at least one allowed role name.")

    def _role_dependency(
        user: AuthenticatedUser = Depends(get_current_user_info),
    ) -> AuthenticatedUser:
        """Checks whether `user.roles` intersects `normalized_allowed`."""
        if is_auth_bypassed():
            return user
        if not any(role in normalized_allowed for role in user.roles):
            logger.warning(
                f"Authorization denied for uid='{user.uid}': roles={user.roles} not in {normalized_allowed}."
            )
            emit_audit_event(
                "auth.authorization_denied",
                severity="WARNING",
                status="denied",
                uid=user.uid,
                reason="insufficient_role",
                required_roles=list(normalized_allowed),
                user_roles=list(user.roles),
            )
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions for this operation.",
            )
        return user

    return _role_dependency


def delete_identity_user(uid: str) -> str:
    """Permanently deletes a user's Google Identity Platform / Firebase Auth account.

    Skips deletion cleanly when `is_auth_bypassed()` is True (local development) and treats
    `firebase_auth.UserNotFoundError` as idempotent (`'not_found'`) for safe DSAR retries.

    Args:
        uid: Path-safe user identifier to delete from Identity Platform.

    Returns:
        Deletion status literal: `'deleted'`, `'not_found'`, or `'skipped_local_bypass'`.

    Raises:
        HTTPException: HTTP 401 if `uid` is invalid, or HTTP 500 if Firebase config is missing.
        firebase_admin.exceptions.FirebaseError: If Identity Platform account deletion fails upstream.
    """
    safe_uid = validate_uid(uid)
    if is_auth_bypassed():
        logger.info(
            f"Skipping Identity Platform user deletion for uid='{safe_uid}' under AUTH_DISABLED bypass."
        )
        return "skipped_local_bypass"

    app = init_firebase()
    try:
        firebase_auth.delete_user(safe_uid, app=app)
        logger.info(f"Deleted Identity Platform account for uid='{safe_uid}'.")
        return "deleted"
    except firebase_auth.UserNotFoundError:
        logger.info(
            f"Identity Platform account for uid='{safe_uid}' was already deleted (idempotent retry)."
        )
        return "not_found"


__all__ = [
    "AuthenticatedUser",
    "UID_PATTERN",
    "VALID_ROLES",
    "WWW_AUTHENTICATE_HEADER",
    "bearer_scheme",
    "delete_identity_user",
    "get_allowed_origins",
    "get_current_user",
    "get_current_user_info",
    "init_firebase",
    "is_auth_bypassed",
    "is_cloud_run",
    "require_roles",
    "validate_uid",
    "verify_bearer_token",
]
