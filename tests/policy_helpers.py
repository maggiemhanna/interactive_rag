"""Standard-library-only repository copy and Terraform policy test helpers.

Separated from `tests/helpers.py` so stdlib-only infrastructure and policy suites
(such as `tests/test_availability.py`) can execute cleanly with `/usr/bin/python3`
without importing Google Cloud, LangChain, or ChromaDB packages.
"""

from __future__ import annotations

import os
import shutil
import tempfile

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


def create_synthetic_repo_copy(
    repo_root: str = REPO_ROOT,
    prefix: str = "static_policy_",
) -> str:
    """Creates a temporary copy of `infra/` and `src/core/config.py` for policy mutation tests.

    Copies `infra/` and `src/core/config.py` into an isolated temporary directory and removes
    any copied `terraform.tfvars` file so host developer overrides never taint offline
    static policy checks.

    Args:
        repo_root: Source repository root path (defaults to `REPO_ROOT`).
        prefix: Temporary directory name prefix passed to `tempfile.mkdtemp`.

    Returns:
        Absolute filesystem path to the temporary synthetic repository root.

    Raises:
        FileNotFoundError: If `infra/` or `src/core/config.py` does not exist under `repo_root`.
        OSError: If creating the temporary directory or copying repository files fails.
    """
    syn_root = tempfile.mkdtemp(prefix=prefix)
    os.makedirs(os.path.join(syn_root, "src", "core"), exist_ok=True)
    shutil.copytree(
        os.path.join(repo_root, "infra"),
        os.path.join(syn_root, "infra"),
    )
    shutil.copy2(
        os.path.join(repo_root, "src", "core", "config.py"),
        os.path.join(syn_root, "src", "core", "config.py"),
    )
    syn_tfvars = os.path.join(syn_root, "infra", "terraform", "terraform.tfvars")
    if os.path.exists(syn_tfvars):
        os.remove(syn_tfvars)
    return syn_root


__all__ = ["REPO_ROOT", "create_synthetic_repo_copy"]
