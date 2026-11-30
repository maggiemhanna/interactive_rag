"""InteractiveRAG test suite package with PEP 562 lazy helper forwarding.

Keeps top-level `import tests` lightweight (standard library only) so pure-stdlib
tests such as `tests/test_availability.py` can run without third-party GCP or ML
packages installed while preserving backwards-compatible `tests.<symbol>` imports.
"""

from __future__ import annotations

import importlib
from typing import Any, Tuple

_POLICY_HELPER_EXPORTS = frozenset({"REPO_ROOT", "create_synthetic_repo_copy"})
_HEAVY_HELPER_EXPORTS = frozenset(
    {
        "DeterministicFakeEmbeddings",
        "FakeGCSBlob",
        "FakeGCSBucket",
        "GroundedCitingChatModel",
        "cleanup_chroma_tmpdir",
        "make_blocked_pi_prompt_response",
        "make_clean_output_response",
        "make_clean_prompt_response",
        "make_dlp_redacted_output_response",
        "make_dlp_redacted_prompt_response",
        "make_test_pdf",
        "parse_sse_frames",
        "reset_memory_saver",
    }
)

__all__: Tuple[str, ...] = tuple(sorted(_POLICY_HELPER_EXPORTS | _HEAVY_HELPER_EXPORTS))


def __getattr__(name: str) -> Any:
    """Lazily resolves exported test helper symbols on attribute access.

    Args:
        name: Attribute name requested from the `tests` package.

    Returns:
        Resolved constant, class, or function from `tests.policy_helpers` or `tests.helpers`.

    Raises:
        AttributeError: If `name` is not part of the exported test helper API.
    """
    if name in _POLICY_HELPER_EXPORTS:
        module = importlib.import_module("tests.policy_helpers")
        return getattr(module, name)
    if name in _HEAVY_HELPER_EXPORTS:
        module = importlib.import_module("tests.helpers")
        return getattr(module, name)
    raise AttributeError(f"module 'tests' has no attribute {name!r}")


def __dir__() -> list[str]:
    """Returns sorted public exports on `tests` for introspection tools."""
    return sorted(__all__)
