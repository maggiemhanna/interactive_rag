"""
Offline contract tests for exported OpenAPI 3.1 specifications and drift checks.

Verifies that:
1. ``infra/scripts/export_openapi.py --check`` reports zero drift between live
   FastAPI ``app.openapi()`` schemas and ``docs/openapi/*.openapi.json``.
2. Both ``ingest-api`` and ``agent-api`` declare ``FirebaseBearerAuth`` HTTP
   bearer JWT authentication globally in ``components.securitySchemes``, attach it
   to every non-``/health`` operation, and leave ``/health`` unauthenticated.
3. Legacy ``X-Dev-User-Id`` header parameters are completely absent.
4. Every endpoint documents typed ``200`` response schemas, ``/ingest`` documents
   both ``multipart/form-data`` and ``application/json`` request bodies, and
   ``/agent`` / ``/agent/stream`` document ``text/event-stream`` SSE responses.
"""

from __future__ import annotations

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any, Dict

from infra.scripts import export_openapi
from tests.policy_helpers import REPO_ROOT


OPENAPI_DIR = Path(REPO_ROOT) / "docs" / "openapi"
INGEST_SPEC_PATH = OPENAPI_DIR / "ingest-api.openapi.json"
AGENT_SPEC_PATH = OPENAPI_DIR / "agent-api.openapi.json"


def _load_json_spec(path: Path) -> Dict[str, Any]:
    """Loads and parses a committed OpenAPI JSON document from disk.

    Args:
        path: Absolute or repository-relative ``Path`` to the ``.openapi.json`` file.

    Returns:
        Parsed OpenAPI specification dictionary.

    Raises:
        FileNotFoundError: If ``path`` does not exist on disk.
        json.JSONDecodeError: If ``path`` does not contain valid JSON.
    """
    return json.loads(path.read_text(encoding="utf-8"))


class TestOpenAPISpecifications(unittest.TestCase):
    """Contract and drift-detection tests for checked-in OpenAPI specifications."""

    def test_01_export_script_check_mode_passes_with_zero_drift(self) -> None:
        """Verifies ``infra/scripts/export_openapi.py --check`` exits 0 with no drift.

        Args:
            None.

        Returns:
            None. Assertions fail if committed specs diverge from live FastAPI apps.

        Raises:
            AssertionError: If the CLI exit code is non-zero or any diff lines are returned.
        """
        in_sync, diffs = export_openapi.export_openapi_specs(OPENAPI_DIR, check=True)
        self.assertTrue(in_sync, f"Committed OpenAPI specs drifted: {diffs}")
        self.assertEqual(diffs, [])
        self.assertEqual(export_openapi.main(["--check", "--output-dir", str(OPENAPI_DIR)]), 0)

        proc = subprocess.run(
            [sys.executable, "infra/scripts/export_openapi.py", "--check"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(
            proc.returncode,
            0,
            f"export_openapi.py --check failed:\nstdout={proc.stdout}\nstderr={proc.stderr}",
        )

    def test_02_export_script_detects_drift_and_writes_deterministic_json(self) -> None:
        """Verifies ``export_openapi_specs`` detects stale files and writes canonical JSON.

        Args:
            None.

        Returns:
            None. Uses an isolated temporary directory without modifying tracked files.

        Raises:
            AssertionError: If drift detection or deterministic export fails.
        """
        with tempfile.TemporaryDirectory(prefix="openapi_export_test_") as tmp_dir:
            tmp_path = Path(tmp_dir)
            in_sync_empty, missing_diffs = export_openapi.export_openapi_specs(tmp_path, check=True)
            self.assertFalse(in_sync_empty)
            self.assertEqual(len(missing_diffs), len(export_openapi.OPENAPI_TARGETS))

            ok, export_diffs = export_openapi.export_openapi_specs(tmp_path, check=False)
            self.assertTrue(ok)
            self.assertEqual(export_diffs, [])

            in_sync_after, diffs_after = export_openapi.export_openapi_specs(tmp_path, check=True)
            self.assertTrue(in_sync_after, f"Unexpected drift right after export: {diffs_after}")

            for _, _, filename in export_openapi.OPENAPI_TARGETS:
                self.assertTrue((tmp_path / filename).is_file())
                self.assertEqual(
                    (tmp_path / filename).read_text(encoding="utf-8"),
                    (OPENAPI_DIR / filename).read_text(encoding="utf-8"),
                )

    def test_03_committed_specs_match_live_app_openapi_dicts(self) -> None:
        """Asserts committed JSON files match live ``app.openapi()`` dictionaries verbatim.

        Args:
            None.

        Returns:
            None. Assertions validate live FastAPI schema parity.

        Raises:
            AssertionError: If live app schemas differ from committed OpenAPI files.
        """
        rendered = export_openapi.render_openapi_specs()
        self.assertEqual(set(rendered.keys()), {"ingest-api.openapi.json", "agent-api.openapi.json"})
        self.assertEqual(
            INGEST_SPEC_PATH.read_text(encoding="utf-8"),
            rendered["ingest-api.openapi.json"],
        )
        self.assertEqual(
            AGENT_SPEC_PATH.read_text(encoding="utf-8"),
            rendered["agent-api.openapi.json"],
        )
        self.assertEqual(_load_json_spec(INGEST_SPEC_PATH), json.loads(rendered["ingest-api.openapi.json"]))
        self.assertEqual(_load_json_spec(AGENT_SPEC_PATH), json.loads(rendered["agent-api.openapi.json"]))

    def test_04_firebase_bearer_auth_and_absent_dev_header_across_specs(self) -> None:
        """Verifies Bearer JWT security scheme, route coverage, and absence of ``X-Dev-User-Id``.

        Args:
            None.

        Returns:
            None. Assertions verify security schemes and per-operation security requirements.

        Raises:
            AssertionError: If ``FirebaseBearerAuth`` is misconfigured, ``/health`` requires
                auth, a protected route lacks auth, or ``X-Dev-User-Id`` appears anywhere.
        """
        expected_paths_by_file = {
            INGEST_SPEC_PATH: {"/health", "/ingest"},
            AGENT_SPEC_PATH: {
                "/health",
                "/query",
                "/agent",
                "/agent/stream",
                "/collections",
                "/collections/{collection_name}",
                "/compliance/my-data",
            },
        }

        for spec_path, expected_paths in expected_paths_by_file.items():
            raw_text = spec_path.read_text(encoding="utf-8")
            self.assertNotIn("x-dev-user-id", raw_text.lower())

            spec = json.loads(raw_text)
            schemes = spec.get("components", {}).get("securitySchemes", {})
            self.assertIn("FirebaseBearerAuth", schemes)
            self.assertEqual(
                {
                    "type": schemes["FirebaseBearerAuth"].get("type"),
                    "scheme": schemes["FirebaseBearerAuth"].get("scheme"),
                    "bearerFormat": schemes["FirebaseBearerAuth"].get("bearerFormat"),
                },
                {
                    "type": "http",
                    "scheme": "bearer",
                    "bearerFormat": "JWT",
                },
            )

            paths = spec.get("paths", {})
            self.assertEqual(set(paths.keys()), expected_paths)

            for route_path, methods in paths.items():
                for http_method, operation in methods.items():
                    if http_method.startswith("x-"):
                        continue
                    param_names = {
                        str(param.get("name", "")).lower()
                        for param in operation.get("parameters", [])
                        if isinstance(param, dict)
                    }
                    self.assertNotIn("x-dev-user-id", param_names)

                    if route_path == "/health":
                        self.assertNotIn(
                            "security",
                            operation,
                            f"{spec_path.name} /health should remain unauthenticated",
                        )
                    else:
                        self.assertEqual(
                            operation.get("security"),
                            [{"FirebaseBearerAuth": []}],
                            f"{spec_path.name} {http_method.upper()} {route_path} must require FirebaseBearerAuth",
                        )

    def test_05_typed_200_responses_ingest_bodies_and_agent_sse_streams(self) -> None:
        """Validates typed 200 response schemas, multipart/JSON ingest, and SSE contracts.

        Args:
            None.

        Returns:
            None. Assertions validate every endpoint contract in both OpenAPI specs.

        Raises:
            AssertionError: If any expected 200 schema ref, request content type, or SSE
                response media type is missing.
        """
        ingest_spec = _load_json_spec(INGEST_SPEC_PATH)
        agent_spec = _load_json_spec(AGENT_SPEC_PATH)

        expected_json_200_refs = [
            (ingest_spec, "/health", "get", "#/components/schemas/HealthResponse"),
            (ingest_spec, "/ingest", "post", "#/components/schemas/IngestResponse"),
            (agent_spec, "/health", "get", "#/components/schemas/HealthResponse"),
            (agent_spec, "/query", "post", "#/components/schemas/QueryResponse"),
            (agent_spec, "/agent", "post", "#/components/schemas/AgentResponse"),
            (agent_spec, "/collections", "get", "#/components/schemas/CollectionListResponse"),
            (
                agent_spec,
                "/collections/{collection_name}",
                "delete",
                "#/components/schemas/CollectionDeleteResponse",
            ),
            (
                agent_spec,
                "/compliance/my-data",
                "get",
                "#/components/schemas/UserDataInventoryResponse",
            ),
            (
                agent_spec,
                "/compliance/my-data",
                "delete",
                "#/components/schemas/UserDataEraseResponse",
            ),
        ]

        for spec, route_path, method, expected_ref in expected_json_200_refs:
            op = spec["paths"][route_path][method]
            json_schema = op["responses"]["200"]["content"]["application/json"]["schema"]
            self.assertEqual(json_schema.get("$ref"), expected_ref)

        ingest_body_content = ingest_spec["paths"]["/ingest"]["post"]["requestBody"]["content"]
        self.assertIn("multipart/form-data", ingest_body_content)
        self.assertIn("application/json", ingest_body_content)

        for agent_route in ("/agent", "/agent/stream"):
            agent_200_content = agent_spec["paths"][agent_route]["post"]["responses"]["200"]["content"]
            self.assertIn("text/event-stream", agent_200_content)
            self.assertEqual(agent_200_content["text/event-stream"]["schema"]["type"], "string")


if __name__ == "__main__":
    unittest.main()
