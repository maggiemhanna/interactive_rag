#!/usr/bin/env python3
"""Offline OpenAPI specification exporter and drift verifier for InteractiveRAG services.

Imports `src.ingest.app.app` (`ingest-api`) and `src.agent.app.app` (`agent-api`) offline
without requiring `.env` or live GCP credentials, and serializes deterministic formatted
OpenAPI JSON specs to `docs/openapi/ingest-api.openapi.json` and
`docs/openapi/agent-api.openapi.json`. Supports `--check` mode for CI drift enforcement.
"""

import argparse
import difflib
import importlib
import json
import os
from pathlib import Path
import sys
from typing import Any, Dict, List, Optional, Sequence, Tuple

REPO_ROOT = Path(__file__).resolve().parents[2]

OPENAPI_TARGETS: Tuple[Tuple[str, str, str], ...] = (
    ("src.ingest.app", "ingest-api", "ingest-api.openapi.json"),
    ("src.agent.app", "agent-api", "agent-api.openapi.json"),
)


def _seed_offline_env() -> None:
    """Populates safe offline environment defaults if unset so FastAPI apps import without `.env`."""
    os.environ.setdefault("GOOGLE_CLOUD_PROJECT", "interactive-rag")
    os.environ.setdefault("GOOGLE_CLOUD_LOCATION", "us-central1")
    os.environ.setdefault(
        "ALLOWED_LLM_MODELS",
        "gemini-2.5-flash,gemini-2.5-pro,gemini-2.5-flash-lite",
    )
    os.environ.setdefault(
        "ALLOWED_EMBEDDING_MODELS",
        "gemini-embedding-001,text-embedding-004,text-embedding-005",
    )
    os.environ.setdefault("AUDIT_CLOUD_LOGGING_ENABLED", "false")
    os.environ.setdefault("TELEMETRY_CLOUD_LOGGING_ENABLED", "false")
    os.environ.setdefault("CLOUD_TRACE_ENABLED", "false")
    os.environ.setdefault("MODEL_ARMOR_FAIL_CLOSED", "false")


def _ensure_repo_on_syspath() -> None:
    """Ensures the repository root is present on `sys.path` when invoked directly."""
    repo_str = str(REPO_ROOT)
    if repo_str not in sys.path:
        sys.path.insert(0, repo_str)


def _load_service_apps() -> Dict[str, Any]:
    """Imports `ingest-api` and `agent-api` FastAPI application objects offline.

    Returns:
        Mapping from logical output filename (`'ingest-api.openapi.json'`,
        `'agent-api.openapi.json'`) to the corresponding `FastAPI` instance.

    Raises:
        RuntimeError: If FastAPI or runtime dependencies are missing from the active Python
            environment, or if the imported module does not expose `.app`.
    """
    _ensure_repo_on_syspath()
    _seed_offline_env()

    loaded: Dict[str, Any] = {}
    for module_path, service_name, filename in OPENAPI_TARGETS:
        try:
            module = importlib.import_module(module_path)
        except ImportError as exc:
            raise RuntimeError(
                f"Failed to import '{module_path}' for '{service_name}'. "
                f"Ensure project Python dependencies (`requirements.txt`) are installed: {exc}"
            ) from exc

        app = getattr(module, "app", None)
        if app is None or not callable(getattr(app, "openapi", None)):
            raise RuntimeError(
                f"Module '{module_path}' does not expose a FastAPI `app` with `.openapi()`."
            )
        loaded[filename] = app
    return loaded


def render_openapi_specs() -> Dict[str, str]:
    """Generates deterministic formatted OpenAPI JSON strings for both backend microservices.

    Returns:
        Dictionary mapping target filename (`'ingest-api.openapi.json'`,
        `'agent-api.openapi.json'`) to sorted, 2-space-indented JSON with a trailing newline.

    Raises:
        RuntimeError: If service modules or FastAPI dependencies cannot be loaded.
    """
    apps = _load_service_apps()
    rendered: Dict[str, str] = {}
    for filename, app in apps.items():
        schema = app.openapi()
        rendered[filename] = json.dumps(schema, indent=2, sort_keys=True) + "\n"
    return rendered


def export_openapi_specs(
    output_dir: Path,
    *,
    check: bool = False,
) -> Tuple[bool, List[str]]:
    """Writes OpenAPI specifications to `output_dir` or verifies committed specs when `check=True`.

    Args:
        output_dir: Directory containing `ingest-api.openapi.json` and `agent-api.openapi.json`.
        check: When `True`, compares live specs against `output_dir` without modifying files.

    Returns:
        Tuple `(ok, diffs)` where `ok` is `True` when export succeeds or all checked files match,
        and `diffs` contains unified diff / missing-file diagnostics when drift is detected.

    Raises:
        RuntimeError: If service modules or FastAPI dependencies cannot be loaded.
        OSError: If writing output files fails when `check=False`.
    """
    rendered = render_openapi_specs()
    if not check:
        output_dir.mkdir(parents=True, exist_ok=True)
        for filename, content in rendered.items():
            target_path = output_dir / filename
            target_path.write_text(content, encoding="utf-8")
        return True, []

    diffs: List[str] = []
    for filename, expected_content in rendered.items():
        target_path = output_dir / filename
        if not target_path.is_file():
            diff_text = "".join(
                difflib.unified_diff(
                    [],
                    expected_content.splitlines(keepends=True),
                    fromfile=f"{target_path} (missing)",
                    tofile=f"{target_path} (expected)",
                )
            )
            diffs.append(f"Missing OpenAPI specification file: {target_path}\n{diff_text}")
            continue

        actual_content = target_path.read_text(encoding="utf-8")
        if actual_content != expected_content:
            diff_text = "".join(
                difflib.unified_diff(
                    actual_content.splitlines(keepends=True),
                    expected_content.splitlines(keepends=True),
                    fromfile=f"{target_path} (committed)",
                    tofile=f"{target_path} (generated)",
                )
            )
            diffs.append(f"OpenAPI specification drift detected in {target_path}:\n{diff_text}")

    return len(diffs) == 0, diffs


def main(argv: Optional[Sequence[str]] = None) -> int:
    """CLI entrypoint exporting or verifying OpenAPI JSON contracts for `ingest-api` and `agent-api`.

    Args:
        argv: Optional argument sequence overriding `sys.argv[1:]` (for tests).

    Returns:
        Exit status `0` on success or `1` when `--check` detects missing/stale specs or import errors.
    """
    default_output_dir = REPO_ROOT / "docs" / "openapi"
    parser = argparse.ArgumentParser(
        description="Export or verify OpenAPI JSON specifications for ingest-api and agent-api."
    )
    parser.add_argument(
        "--check",
        action="store_true",
        help="Verify committed OpenAPI files match live FastAPI schemas and exit non-zero on drift.",
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=default_output_dir,
        help=f"Directory for exported OpenAPI JSON files (default: {default_output_dir}).",
    )
    args = parser.parse_args(list(argv) if argv is not None else None)

    try:
        ok, diffs = export_openapi_specs(args.output_dir, check=args.check)
    except (RuntimeError, OSError) as exc:
        print(f"ERROR: {exc}", file=sys.stderr)
        return 1

    if not ok:
        for diff in diffs:
            print(diff, file=sys.stderr)
        print(
            "Run `python3 infra/scripts/export_openapi.py` (or `make openapi`) to regenerate.",
            file=sys.stderr,
        )
        return 1

    mode_label = "verified (up to date)" if args.check else "exported"
    print(f"OK: OpenAPI specifications {mode_label} in {args.output_dir}.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
