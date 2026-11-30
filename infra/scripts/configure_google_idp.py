#!/usr/bin/env python3
"""Idempotent out-of-band Google OAuth IdP configurator for Identity Platform.

Reads Google OAuth 2.0 Web Client ID and Client Secret strictly in memory from
Google Cloud Secret Manager and configures the `google.com` default supported
Identity Provider via the Identity Platform Admin v2 API without ever writing
OAuth secrets to Terraform state or local disk.
"""

import argparse
import base64
import json
import subprocess
import sys
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Dict, Optional

SECRET_MANAGER_BASE = "https://secretmanager.googleapis.com/v1"
IDENTITY_TOOLKIT_ADMIN_BASE = "https://identitytoolkit.googleapis.com/admin/v2"
DEFAULT_IDP_ID = "google.com"


def _get_access_token() -> str:
    """Obtains a short-lived GCP OAuth2 bearer token via ADC or the `gcloud` CLI.

    Returns:
        Non-empty OAuth2 bearer access token string.

    Raises:
        RuntimeError: If neither Application Default Credentials nor `gcloud`
            can mint an access token.
    """
    adc_error: Optional[str] = None
    try:
        import google.auth
        import google.auth.transport.requests

        credentials, _ = google.auth.default(
            scopes=["https://www.googleapis.com/auth/cloud-platform"]
        )
        credentials.refresh(google.auth.transport.requests.Request())
        if credentials.token:
            return str(credentials.token)
    except Exception as exc:  # noqa: BLE001 — fallback cleanly to gcloud CLI
        adc_error = str(exc)

    proc = subprocess.run(
        ["gcloud", "auth", "print-access-token"],
        capture_output=True,
        text=True,
        check=False,
    )
    token = proc.stdout.strip()
    if proc.returncode == 0 and token:
        return token

    detail = proc.stderr.strip() or adc_error or "Unable to obtain GCP access token."
    raise RuntimeError(
        "Failed to authenticate to Google Cloud for Secret Manager / Identity Platform. "
        f"Run 'gcloud auth application-default login' or 'gcloud auth login'. Details: {detail}"
    )


def _http_json_request(
    method: str,
    url: str,
    token: str,
    project_id: str,
    payload: Optional[Dict[str, Any]] = None,
    timeout: float = 15.0,
) -> tuple[int, Dict[str, Any]]:
    """Executes an authenticated JSON HTTP request against a Google Cloud REST endpoint.

    Args:
        method: HTTP verb (`"GET"`, `"POST"`, or `"PATCH"`).
        url: Full HTTPS endpoint URL.
        token: Short-lived OAuth2 bearer access token.
        project_id: GCP Project ID sent in `X-Goog-User-Project` for quota attribution.
        payload: Optional JSON-serializable dictionary request body.
        timeout: Socket timeout in seconds (default `15.0`).

    Returns:
        Tuple `(status_code, parsed_json_dict)`.

    Raises:
        RuntimeError: On HTTP 4xx/5xx responses (except `404` on `GET`, which is
            returned to callers for idempotent create-or-update checks) or transport errors.
    """
    headers = {
        "Authorization": f"Bearer {token}",
        "X-Goog-User-Project": project_id,
        "Accept": "application/json",
    }
    body_bytes: Optional[bytes] = None
    if payload is not None:
        headers["Content-Type"] = "application/json"
        body_bytes = json.dumps(payload).encode("utf-8")

    request = urllib.request.Request(url, data=body_bytes, headers=headers, method=method)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as response:
            raw = response.read().decode("utf-8").strip()
            return response.status, (json.loads(raw) if raw else {})
    except urllib.error.HTTPError as exc:
        err_body = exc.read().decode("utf-8", errors="replace")[:300]
        if method == "GET" and exc.code == 404:
            return 404, {}
        raise RuntimeError(
            f"Google Cloud API {method} {url.split('?')[0]} failed with HTTP {exc.code}: {err_body}"
        ) from exc
    except urllib.error.URLError as exc:
        raise RuntimeError(
            f"Transport error calling Google Cloud API {method} {url.split('?')[0]}: {exc.reason}"
        ) from exc


def fetch_secret_value(
    project_id: str,
    secret_name: str,
    version: str = "latest",
    token: Optional[str] = None,
) -> str:
    """Reads a secret payload strictly in memory from Google Cloud Secret Manager.

    Args:
        project_id: GCP Project ID hosting the secret.
        secret_name: Secret Manager secret resource ID.
        version: Secret version identifier or alias (default `"latest"`).
        token: Optional pre-fetched OAuth2 bearer access token.

    Returns:
        Decoded, whitespace-stripped secret string (kept strictly in memory).

    Raises:
        ValueError: If `project_id` or `secret_name` is empty, or if the secret
            payload is empty.
        RuntimeError: If the Secret Manager API request fails or returns malformed data.
    """
    cleaned_project = project_id.strip()
    cleaned_secret = secret_name.strip()
    cleaned_version = (version or "latest").strip() or "latest"
    if not cleaned_project or not cleaned_secret:
        raise ValueError("Both project_id and secret_name must be non-empty.")

    bearer = token or _get_access_token()
    encoded_project = urllib.parse.quote(cleaned_project, safe="")
    encoded_secret = urllib.parse.quote(cleaned_secret, safe="")
    encoded_version = urllib.parse.quote(cleaned_version, safe="")
    url = (
        f"{SECRET_MANAGER_BASE}/projects/{encoded_project}"
        f"/secrets/{encoded_secret}/versions/{encoded_version}:access"
    )
    _, data = _http_json_request("GET", url, bearer, cleaned_project)

    encoded_payload = ((data.get("payload") or {}).get("data") or "").strip()
    if not encoded_payload:
        raise ValueError(
            f"Secret '{cleaned_secret}' (version '{cleaned_version}') in project '{cleaned_project}' has an empty payload."
        )

    decoded = base64.b64decode(encoded_payload).decode("utf-8").strip()
    if not decoded:
        raise ValueError(
            f"Secret '{cleaned_secret}' (version '{cleaned_version}') decoded to an empty string."
        )
    return decoded


def configure_google_idp(
    project_id: str,
    client_id_secret: str = "google_oauth_client_id",
    client_secret_secret: str = "google_oauth_client_secret",
    version: str = "latest",
    enabled: bool = True,
) -> str:
    """Idempotently creates or updates Identity Platform's `google.com` OAuth IdP config.

    Args:
        project_id: Target GCP Project ID with Identity Platform enabled.
        client_id_secret: Secret Manager secret name storing the OAuth 2.0 Web Client ID.
        client_secret_secret: Secret Manager secret name storing the OAuth 2.0 Web Client Secret.
        version: Secret Manager secret version to read (default `"latest"`).
        enabled: Whether Google Sign-In (`google.com`) should be enabled (`True`) or
            disabled (`False`).

    Returns:
        Action summary string (`"updated"`, `"created"`, `"disabled"`, or `"unchanged"`).

    Raises:
        ValueError: If `project_id` is empty or secret values are invalid.
        RuntimeError: If GCP authentication or Identity Platform API calls fail.
    """
    cleaned_project = project_id.strip()
    if not cleaned_project:
        raise ValueError("project_id must be non-empty.")

    token = _get_access_token()
    encoded_project = urllib.parse.quote(cleaned_project, safe="")
    resource_url = (
        f"{IDENTITY_TOOLKIT_ADMIN_BASE}/projects/{encoded_project}"
        f"/defaultSupportedIdpConfigs/{DEFAULT_IDP_ID}"
    )

    status_code, _ = _http_json_request("GET", resource_url, token, cleaned_project)

    if not enabled:
        if status_code == 404:
            return "unchanged"
        patch_url = f"{resource_url}?updateMask=enabled"
        _http_json_request("PATCH", patch_url, token, cleaned_project, payload={"enabled": False})
        return "disabled"

    client_id = fetch_secret_value(
        cleaned_project, client_id_secret, version=version, token=token
    )
    client_secret = fetch_secret_value(
        cleaned_project, client_secret_secret, version=version, token=token
    )
    body = {
        "enabled": True,
        "clientId": client_id,
        "clientSecret": client_secret,
    }

    if status_code == 404:
        create_url = (
            f"{IDENTITY_TOOLKIT_ADMIN_BASE}/projects/{encoded_project}"
            f"/defaultSupportedIdpConfigs?idpId={urllib.parse.quote(DEFAULT_IDP_ID, safe='')}"
        )
        _http_json_request("POST", create_url, token, cleaned_project, payload=body)
        return "created"

    patch_url = f"{resource_url}?updateMask=enabled,clientId,clientSecret"
    _http_json_request("PATCH", patch_url, token, cleaned_project, payload=body)
    return "updated"


def main() -> int:
    """CLI entrypoint synchronizing Secret Manager Google OAuth credentials to Identity Platform.

    Returns:
        Exit status `0` on success, or `1` when configuration or API calls fail.
    """
    parser = argparse.ArgumentParser(
        description="Idempotently configure Google OAuth IdP in Identity Platform from Secret Manager in memory."
    )
    parser.add_argument("--project", required=True, help="Target GCP Project ID")
    parser.add_argument(
        "--client-id-secret",
        default="google_oauth_client_id",
        help="Secret Manager secret name for the Google OAuth 2.0 Web Client ID",
    )
    parser.add_argument(
        "--client-secret-secret",
        default="google_oauth_client_secret",
        help="Secret Manager secret name for the Google OAuth 2.0 Web Client Secret",
    )
    parser.add_argument(
        "--version",
        default="latest",
        help="Secret Manager version to access (default: latest)",
    )
    parser.add_argument(
        "--disable",
        action="store_true",
        help="Disable the google.com IdP instead of enabling/updating credentials",
    )
    args = parser.parse_args()

    try:
        action = configure_google_idp(
            project_id=args.project,
            client_id_secret=args.client_id_secret,
            client_secret_secret=args.client_secret_secret,
            version=args.version,
            enabled=not args.disable,
        )
    except Exception as exc:  # noqa: BLE001
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    print(
        f"OK: Identity Platform defaultSupportedIdpConfigs/{DEFAULT_IDP_ID} "
        f"({action}) for project '{args.project}' without writing secrets to disk or Terraform state."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
