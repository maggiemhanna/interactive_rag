#!/usr/bin/env python3
"""Static pre-deploy policy gate for InteractiveRAG Python config and modular Terraform HCL.

Verifies offline compliance & security invariants before `make plan` and `make deploy`:
1. Single-region data residency across `src/core/config.py`, all recursive `.tf` files
   under `infra/terraform/` (including `modules/*`), and optional `terraform.tfvars`.
2. Zero secrets in Terraform state: forbids `data "google_secret_manager_secret_version"`
   and managed `google_identity_platform_default_supported_idp_config` resources, and
   verifies anonymous/phone auth are disabled in `google_identity_platform_config`.
3. Storage encryption at rest: requires Cloud KMS CMEK (`encryption { default_kms_key_name }`)
   and key rotation on `chroma_persistence`.
4. Zero-trust network & WAF: requires `delete_default_routes_on_create = true`, explicit
   default-deny egress & ingress `google_compute_firewall` rules, `restricted.googleapis.com`
   routing, and Cloud Armor `security_policy` on all three Load Balancer backend services.
5. Cloud Run runtime security & probes: requires `prod` `deletion_protection`, `startup_probe`
   and `liveness_probe` on all 3 services, fail-closed `MODEL_ARMOR_FAIL_CLOSED`,
   `AUTH_CHECK_REVOKED = "true"`, and env-scoped audit/telemetry log names.
6. Observability & availability: requires regional log buckets, all 10 env-scoped
   `google_logging_metric` names (`${var.environment}`), `notification_channels` on all
   `google_monitoring_alert_policy` blocks, HTTPS/TLS-validated uptime checks, and SLOs.
"""

import argparse
import os
import re
import sys
from pathlib import Path
from typing import Dict, Iterator, List, Optional, Tuple

GCP_SINGLE_REGION_RE = re.compile(r"^[a-z]+-[a-z]+[0-9]+$")
FORBIDDEN_MULTI_LOCATIONS = {"global", "us", "eu", "asia", "nam4", "eur4"}

_TF_VAR_HEADER_RE = re.compile(r'variable\s+"(?P<name>[^"]+)"\s*\{')
_TF_RESOURCE_HEADER_RE = re.compile(
    r'resource\s+"(?P<type>[^"]+)"\s+"(?P<name>[^"]+)"\s*\{'
)
_TF_DATA_HEADER_RE = re.compile(
    r'data\s+"(?P<type>[^"]+)"\s+"(?P<name>[^"]+)"\s*\{'
)
_TF_LOCALS_HEADER_RE = re.compile(r"\blocals\s*\{")
_ENV_BLOCK_RE = re.compile(
    r'env\s*\{\s*name\s*=\s*"(?P<name>[^"]+)"\s*value\s*=\s*(?P<value>[^\n\}]+?)\s*\}',
    re.DOTALL,
)


def _iter_hcl_blocks(
    tf_text: str, header_re: re.Pattern[str]
) -> Iterator[Tuple[re.Match[str], str]]:
    """Yields `(header_match, body_text)` pairs for balanced-brace HCL blocks.

    Properly skips string literals and `#` / `//` / `/* ... */` comments so nested
    sub-blocks inside resources or variables never truncate early.

    Args:
        tf_text: Raw HCL file text.
        header_re: Compiled regex matching the block header up to and including `{`.

    Yields:
        Tuples of `(regex_match, inner_block_text)` for every matched top-level or nested block.
    """
    text_len = len(tf_text)
    for match in header_re.finditer(tf_text):
        open_idx = match.end() - 1
        depth = 0
        in_string = False
        escaped = False
        in_line_comment = False
        in_block_comment = False
        idx = open_idx

        while idx < text_len:
            ch = tf_text[idx]
            nxt = tf_text[idx + 1] if idx + 1 < text_len else ""

            if in_line_comment:
                if ch == "\n":
                    in_line_comment = False
                idx += 1
                continue

            if in_block_comment:
                if ch == "*" and nxt == "/":
                    in_block_comment = False
                    idx += 2
                    continue
                idx += 1
                continue

            if in_string:
                if escaped:
                    escaped = False
                elif ch == "\\":
                    escaped = True
                elif ch == '"':
                    in_string = False
                idx += 1
                continue

            if ch == "#" or (ch == "/" and nxt == "/"):
                in_line_comment = True
                idx += 1
                continue
            if ch == "/" and nxt == "*":
                in_block_comment = True
                idx += 2
                continue
            if ch == '"':
                in_string = True
                idx += 1
                continue
            if ch == "{":
                depth += 1
            elif ch == "}":
                depth -= 1
                if depth == 0:
                    yield match, tf_text[open_idx + 1 : idx]
                    break
            idx += 1


def _load_tf_files(infra_dir: str) -> Dict[str, str]:
    """Recursively reads all `.tf` files under `infra_dir`, excluding `.terraform/`.

    Args:
        infra_dir: Root Terraform configuration directory (`infra/terraform` or `infra`).

    Returns:
        Mapping of POSIX relative file path -> UTF-8 file contents, sorted by path.
    """
    base = Path(infra_dir)
    if not base.is_dir():
        return {}

    tf_files: Dict[str, str] = {}
    for path in sorted(base.rglob("*.tf")):
        if ".terraform" in path.parts:
            continue
        rel_path = path.relative_to(base).as_posix()
        tf_files[rel_path] = path.read_text(encoding="utf-8")
    return tf_files


def _extract_file_locals(tf_text: str) -> Dict[str, str]:
    """Extracts simple `key = value` expressions from `locals { ... }` blocks in one file.

    Args:
        tf_text: Contents of a single `.tf` file.

    Returns:
        Mapping of local name -> raw single-line expression string.
    """
    locals_map: Dict[str, str] = {}
    for _, body in _iter_hcl_blocks(tf_text, _TF_LOCALS_HEADER_RE):
        for match in re.finditer(
            r"^\s*([a-zA-Z0-9_]+)\s*=\s*(.+?)\s*$", body, re.MULTILINE
        ):
            locals_map[match.group(1)] = match.group(2).strip()
    return locals_map


def _resolve_locals_in_text(raw_text: str, locals_map: Dict[str, str]) -> str:
    """Iteratively substitutes `local.<name>` and `${local.<name>}` references.

    Args:
        raw_text: HCL attribute or expression snippet.
        locals_map: Locals mapping extracted from the same `.tf` file.

    Returns:
        Text with chained local references expanded up to 5 passes.
    """
    resolved = raw_text.strip()
    for _ in range(5):
        updated = resolved
        if updated.startswith("local."):
            local_name = updated[len("local.") :].strip()
            if local_name in locals_map:
                updated = locals_map[local_name].strip()
        for loc_k, loc_v in locals_map.items():
            updated = updated.replace(f"${{local.{loc_k}}}", loc_v.strip('"'))
        if updated == resolved:
            break
        resolved = updated
    return resolved


def _resolve_local_expr(raw_expr: str, locals_map: Dict[str, str]) -> str:
    """Resolves chained `local.<name>` references using `locals_map`.

    Args:
        raw_expr: Raw HCL attribute value expression.
        locals_map: Locals mapping extracted from the same `.tf` file.

    Returns:
        Resolved expression string, or the original stripped expression if not a local ref.
    """
    return _resolve_locals_in_text(raw_expr, locals_map)


def _collect_resources(
    tf_files: Dict[str, str], resource_type: str
) -> Dict[str, Tuple[str, str, Dict[str, str]]]:
    """Collects all `resource "<resource_type>" "<name>"` blocks across recursive `.tf` files.

    Args:
        tf_files: Mapping of relative `.tf` path -> HCL source text.
        resource_type: Terraform resource type name to filter for.

    Returns:
        Mapping of `resource_name -> (rel_path, body_text, file_locals_map)`.
    """
    collected: Dict[str, Tuple[str, str, Dict[str, str]]] = {}
    for rel_path, content in tf_files.items():
        file_locals = _extract_file_locals(content)
        for match, body in _iter_hcl_blocks(content, _TF_RESOURCE_HEADER_RE):
            if match.group("type") == resource_type:
                collected[match.group("name")] = (rel_path, body, file_locals)
    return collected


def _extract_tf_default(var_body: str) -> Optional[str]:
    """Extracts the raw `default = ...` expression from a Terraform `variable` block body.

    Args:
        var_body: Inner HCL text of a `variable "<name>" { ... }` block.

    Returns:
        Stripped default value token (with surrounding quotes preserved if string), or `None`.
    """
    match = re.search(r"^\s*default\s*=\s*(.+?)\s*$", var_body, re.MULTILINE)
    return match.group(1).strip() if match else None


def _check_python_config(repo_root: str) -> List[str]:
    """Checks `src/core/config.py` for single-region `GOOGLE_CLOUD_LOCATION` defaults.

    Args:
        repo_root: Repository root directory path.

    Returns:
        List of human-readable policy violation messages (empty when compliant).
    """
    violations: List[str] = []
    config_path = os.path.join(repo_root, "src", "core", "config.py")
    if not os.path.isfile(config_path):
        return [f"Missing required Python config file: {config_path}"]

    with open(config_path, encoding="utf-8") as fh:
        content = fh.read()

    if re.search(r"\bDEFAULT_LOCATION\b", content):
        violations.append(
            "src/core/config.py must not define legacy DEFAULT_LOCATION; unify on GOOGLE_CLOUD_LOCATION."
        )

    loc_fn_match = re.search(
        r"def\s+get_google_cloud_location\(\).*?return\s+([^\n]+)",
        content,
        re.DOTALL,
    )
    if not loc_fn_match:
        violations.append("src/core/config.py is missing get_google_cloud_location().")
    else:
        return_expr = loc_fn_match.group(1)
        fallback_literals = re.findall(r'or\s+["\']([^"\']+)["\']', return_expr)
        if not fallback_literals:
            violations.append(
                "src/core/config.py get_google_cloud_location() must declare an explicit regional fallback."
            )
        for literal in fallback_literals:
            if not GCP_SINGLE_REGION_RE.match(literal.strip().lower()):
                violations.append(
                    f"src/core/config.py get_google_cloud_location() fallback '{literal}' is not a concrete single GCP region."
                )

    return violations


def _check_terraform_variables(
    tf_files: Dict[str, str], infra_dir: str
) -> List[str]:
    """Checks root `variables.tf` for single-region defaults, fail-closed security, and sizing.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.
        infra_dir: Path to the root Terraform directory.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []
    vars_content = tf_files.get("variables.tf")
    if vars_content is None:
        return [f"Missing required Terraform variables file: {os.path.join(infra_dir, 'variables.tf')}"]

    var_blocks = {
        m.group("name"): body
        for m, body in _iter_hcl_blocks(vars_content, _TF_VAR_HEADER_RE)
    }

    if "region" not in var_blocks:
        violations.append('infra/terraform/variables.tf is missing variable "region".')
    else:
        raw_default = _extract_tf_default(var_blocks["region"])
        unquoted = (raw_default or "").strip().strip('"').lower()
        if not GCP_SINGLE_REGION_RE.match(unquoted):
            violations.append(
                f'infra/terraform/variables.tf variable "region" default ({raw_default!r}) must be a concrete single GCP region.'
            )

    if "model_armor_fail_closed" not in var_blocks:
        violations.append(
            'infra/terraform/variables.tf is missing variable "model_armor_fail_closed".'
        )
    else:
        raw_fail_closed = (
            _extract_tf_default(var_blocks["model_armor_fail_closed"]) or ""
        ).lower()
        if raw_fail_closed != "true":
            violations.append(
                f'infra/terraform/variables.tf variable "model_armor_fail_closed" must default to true (found {raw_fail_closed!r}).'
            )

    if "archive_uploads_to_gcs" in var_blocks:
        raw_archive = (
            _extract_tf_default(var_blocks["archive_uploads_to_gcs"]) or ""
        ).lower()
        if raw_archive != "false":
            violations.append(
                f'infra/terraform/variables.tf variable "archive_uploads_to_gcs" must default to false (found {raw_archive!r}).'
            )

    if "cloud_armor_preview_mode" in var_blocks:
        raw_preview = (
            _extract_tf_default(var_blocks["cloud_armor_preview_mode"]) or ""
        ).lower()
        if raw_preview != "false":
            violations.append(
                f'infra/terraform/variables.tf variable "cloud_armor_preview_mode" must default to false (found {raw_preview!r}).'
            )

    for required_var in (
        "app_name",
        "environment",
        "manage_project_singletons",
        "ingest_cpu",
        "ingest_memory",
        "ingest_concurrency",
        "ingest_min_instances",
        "ingest_max_instances",
        "agent_cpu",
        "agent_memory",
        "agent_concurrency",
        "agent_min_instances",
        "agent_max_instances",
        "frontend_cpu",
        "frontend_memory",
        "frontend_concurrency",
        "frontend_min_instances",
        "frontend_max_instances",
        "chroma_tmp_max_bytes",
        "chroma_tmp_min_free_bytes",
    ):
        if required_var not in var_blocks:
            violations.append(
                f'infra/terraform/variables.tf is missing variable "{required_var}".'
            )

    for subnet_var in ("ingest_subnet_cidr", "agent_subnet_cidr"):
        if subnet_var not in var_blocks:
            violations.append(
                f'infra/terraform/variables.tf is missing variable "{subnet_var}".'
            )
        else:
            raw_cidr = (
                (_extract_tf_default(var_blocks[subnet_var]) or "").strip().strip('"')
            )
            if "/" not in raw_cidr or int(raw_cidr.split("/")[1]) > 26:
                violations.append(
                    f'infra/terraform/variables.tf variable "{subnet_var}" default ({raw_cidr!r}) must have prefix length <= 26 (e.g., /24).'
                )

    return violations


def _check_cloud_run_tf(tf_files: Dict[str, str]) -> List[str]:
    """Checks Cloud Run services across all `.tf` files for probes, revocation checks, fail-closed AI screening, and env-scoped logging.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []
    services = _collect_resources(tf_files, "google_cloud_run_v2_service")
    if not services:
        return ["No google_cloud_run_v2_service resources found under infra/terraform/."]

    expected_services = ("ingest_api", "agent_api", "frontend")
    for svc_name in expected_services:
        if svc_name not in services:
            violations.append(
                f'Terraform is missing google_cloud_run_v2_service "{svc_name}".'
            )
            continue

        rel_path, body, _ = services[svc_name]
        del_match = re.search(
            r"^\s*deletion_protection\s*=\s*(.+?)\s*$", body, re.MULTILINE
        )
        if not del_match:
            violations.append(
                f'{rel_path} service "{svc_name}" must explicitly configure deletion_protection.'
            )
        else:
            normalized_expr = re.sub(r"\s+", " ", del_match.group(1).strip())
            if normalized_expr != 'var.environment == "prod"':
                violations.append(
                    f'{rel_path} service "{svc_name}" must set '
                    f'deletion_protection = var.environment == "prod" (found `{normalized_expr}`).'
                )

        if not re.search(
            r"^\s*max_instance_request_concurrency\s*=\s*.+$", body, re.MULTILINE
        ):
            violations.append(
                f'{rel_path} service "{svc_name}" must explicitly configure max_instance_request_concurrency.'
            )

        if not re.search(r"\bstartup_probe\s*\{", body):
            violations.append(
                f'{rel_path} service "{svc_name}" must define an explicit startup_probe.'
            )
        if not re.search(r"\bliveness_probe\s*\{", body):
            violations.append(
                f'{rel_path} service "{svc_name}" must define an explicit liveness_probe.'
            )

    expected_app_modules = {
        "ingest_api": "src.ingest.app:app",
        "agent_api": "src.agent.app:app",
    }
    for backend_svc in ("ingest_api", "agent_api"):
        if backend_svc not in services:
            continue
        rel_path, body, file_locals = services[backend_svc]
        env_map = {
            m.group("name"): _resolve_local_expr(m.group("value"), file_locals)
            for m in _ENV_BLOCK_RE.finditer(body)
        }
        raw_app_mod = (env_map.get("APP_MODULE") or "").strip('"')
        if raw_app_mod != expected_app_modules[backend_svc]:
            violations.append(
                f'{rel_path} service "{backend_svc}" must set APP_MODULE="{expected_app_modules[backend_svc]}" (found {raw_app_mod!r}).'
            )

        for loc_env in ("GOOGLE_CLOUD_LOCATION", "MODEL_ARMOR_LOCATION"):
            raw_loc = env_map.get(loc_env)
            if not raw_loc:
                violations.append(
                    f'{rel_path} service "{backend_svc}" must set {loc_env}.'
                )
            elif raw_loc.strip('"').lower() in FORBIDDEN_MULTI_LOCATIONS:
                violations.append(
                    f'{rel_path} service "{backend_svc}" sets {loc_env}={raw_loc}, violating single-region residency.'
                )

        fail_closed_val = env_map.get("MODEL_ARMOR_FAIL_CLOSED")
        if not fail_closed_val:
            violations.append(
                f'{rel_path} service "{backend_svc}" must set MODEL_ARMOR_FAIL_CLOSED.'
            )
        elif fail_closed_val.strip('"').lower() in {"false", "0", "no"}:
            violations.append(
                f'{rel_path} service "{backend_svc}" must not disable MODEL_ARMOR_FAIL_CLOSED ({fail_closed_val}).'
            )

        auth_revoked_val = env_map.get("AUTH_CHECK_REVOKED")
        if not auth_revoked_val:
            violations.append(
                f'{rel_path} service "{backend_svc}" must set AUTH_CHECK_REVOKED="true".'
            )
        elif auth_revoked_val.strip('"').lower() in {"false", "0", "no"}:
            violations.append(
                f'{rel_path} service "{backend_svc}" must not disable AUTH_CHECK_REVOKED ({auth_revoked_val}).'
            )

        for tmp_env in ("CHROMA_TMP_MAX_BYTES", "CHROMA_TMP_MIN_FREE_BYTES"):
            if not env_map.get(tmp_env):
                violations.append(
                    f'{rel_path} service "{backend_svc}" must set {tmp_env}.'
                )

        for env_key, expected_prefix in (
            ("AUDIT_LOG_NAME", "interactiverag-audit"),
            ("TELEMETRY_LOG_NAME", "interactiverag-telemetry"),
        ):
            raw_log_name = env_map.get(env_key)
            if not raw_log_name:
                violations.append(
                    f'{rel_path} service "{backend_svc}" must set {env_key}.'
                )
            else:
                cleaned_log_name = raw_log_name.strip('"')
                if (
                    expected_prefix not in cleaned_log_name
                    or "${var.environment}" not in cleaned_log_name
                ):
                    violations.append(
                        f'{rel_path} service "{backend_svc}" {env_key} ({raw_log_name}) must be env-scoped with ${{var.environment}} (e.g., "{expected_prefix}-${{var.environment}}").'
                    )

        for obs_env, expected_val in (
            ("STRUCTURED_LOGGING", "true"),
            ("CLOUD_TRACE_ENABLED", "true"),
        ):
            raw_obs = env_map.get(obs_env)
            if not raw_obs:
                violations.append(
                    f'{rel_path} service "{backend_svc}" must set {obs_env}.'
                )
            elif raw_obs.strip('"') != expected_val:
                violations.append(
                    f'{rel_path} service "{backend_svc}" must set {obs_env}="{expected_val}" (found {raw_obs}).'
                )

    return violations


def _check_compliance_tf(tf_files: Dict[str, str]) -> List[str]:
    """Checks modular compliance resources for regional audit bucket, env-scoped sink, and `_Default` exclusion.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []

    log_sinks = _collect_resources(tf_files, "google_logging_project_sink")
    if "compliance_audit_sink" not in log_sinks:
        violations.append(
            'Terraform is missing google_logging_project_sink "compliance_audit_sink".'
        )
    else:
        rel_path, audit_sink_body, audit_sink_locals = log_sinks["compliance_audit_sink"]
        resolved_audit_sink = _resolve_locals_in_text(audit_sink_body, audit_sink_locals)
        if "interactiverag-audit-${var.environment}" not in resolved_audit_sink:
            violations.append(
                f'{rel_path} "compliance_audit_sink" filter must scope interactiverag-audit-${{var.environment}}.'
            )

    exclusions = _collect_resources(tf_files, "google_logging_project_exclusion")
    if "exclude_compliance_from_default" not in exclusions:
        violations.append(
            'Terraform is missing google_logging_project_exclusion "exclude_compliance_from_default".'
        )
    else:
        rel_path, excl_body, _ = exclusions["exclude_compliance_from_default"]
        if re.search(
            r"^\s*disabled\s*=\s*true\b", excl_body, re.MULTILINE | re.IGNORECASE
        ):
            violations.append(
                f'{rel_path} "exclude_compliance_from_default" must not set disabled = true.'
            )
        if "compliance_audit_sink.filter" not in excl_body:
            violations.append(
                f'{rel_path} "exclude_compliance_from_default" must reference google_logging_project_sink.compliance_audit_sink.filter.'
            )

    return violations


def _check_observability_tf(tf_files: Dict[str, str]) -> List[str]:
    """Checks observability log buckets, `_Default` sink exclusion, env-scoped log metrics, dashboard, and alerts.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []

    log_buckets = _collect_resources(tf_files, "google_logging_project_bucket_config")
    if "observability_telemetry" not in log_buckets:
        violations.append(
            'Terraform is missing google_logging_project_bucket_config "observability_telemetry".'
        )
    else:
        rel_path, bucket_body, _ = log_buckets["observability_telemetry"]
        loc_match = re.search(
            r"^\s*location\s*=\s*(.+?)\s*$", bucket_body, re.MULTILINE
        )
        if not loc_match or loc_match.group(1).strip() != "var.region":
            violations.append(
                f'{rel_path} "observability_telemetry" bucket must set location = var.region.'
            )
        if not re.search(r"precondition\s*\{.*?regex\(", bucket_body, re.DOTALL):
            violations.append(
                f'{rel_path} "observability_telemetry" bucket must enforce a single-region regex precondition.'
            )

    log_sinks = _collect_resources(tf_files, "google_logging_project_sink")
    if "observability_sink" not in log_sinks:
        violations.append(
            'Terraform is missing google_logging_project_sink "observability_sink".'
        )
    else:
        rel_path, sink_body, sink_locals = log_sinks["observability_sink"]
        resolved_sink = _resolve_locals_in_text(sink_body, sink_locals)
        if "interactiverag-telemetry" not in resolved_sink:
            violations.append(
                f'{rel_path} "observability_sink" filter must include interactiverag-telemetry.'
            )

    exclusions = _collect_resources(tf_files, "google_logging_project_exclusion")
    if "exclude_observability_from_default" not in exclusions:
        violations.append(
            'Terraform is missing google_logging_project_exclusion "exclude_observability_from_default".'
        )
    else:
        rel_path, obs_excl_body, _ = exclusions["exclude_observability_from_default"]
        if re.search(
            r"^\s*disabled\s*=\s*true\b", obs_excl_body, re.MULTILINE | re.IGNORECASE
        ):
            violations.append(
                f'{rel_path} "exclude_observability_from_default" must not set disabled = true.'
            )
        if "observability_sink.filter" not in obs_excl_body:
            violations.append(
                f'{rel_path} "exclude_observability_from_default" must reference google_logging_project_sink.observability_sink.filter.'
            )

    log_metrics = _collect_resources(tf_files, "google_logging_metric")
    for metric_name in (
        "agent_turn_latency_ms",
        "agent_ttft_ms",
        "agent_llm_stage_latency_ms",
        "agent_retrieval_stage_latency_ms",
        "agent_input_tokens",
        "agent_output_tokens",
        "agent_total_tokens",
        "retrieval_mean_similarity_score",
        "agent_ungrounded_answers",
        "ingest_chunks_added",
    ):
        if metric_name not in log_metrics:
            violations.append(
                f'Terraform is missing google_logging_metric "{metric_name}".'
            )
        else:
            rel_path, metric_body, metric_locals = log_metrics[metric_name]
            name_match = re.search(
                r"^\s*name\s*=\s*(.+?)\s*$", metric_body, re.MULTILINE
            )
            resolved_name = ""
            if name_match:
                resolved_name = _resolve_locals_in_text(
                    name_match.group(1).strip(), metric_locals
                )
            if "${var.environment}" not in resolved_name:
                violations.append(
                    f'{rel_path} google_logging_metric "{metric_name}" name must be env-scoped with ${{var.environment}} (found {resolved_name!r}).'
                )

    dashboards = _collect_resources(tf_files, "google_monitoring_dashboard")
    if "observability_dashboard" not in dashboards:
        violations.append(
            'Terraform is missing google_monitoring_dashboard "observability_dashboard".'
        )

    alert_policies = _collect_resources(tf_files, "google_monitoring_alert_policy")
    for alert_name in (
        "agent_high_latency_alert",
        "cloud_run_memory_saturation_alert",
        "cloud_run_5xx_error_rate_alert",
    ):
        if alert_name not in alert_policies:
            violations.append(
                f'Terraform is missing google_monitoring_alert_policy "{alert_name}".'
            )

    for alert_name, (rel_path, alert_body, _) in alert_policies.items():
        if not re.search(r"^\s*notification_channels\s*=\s*.+$", alert_body, re.MULTILINE):
            violations.append(
                f'{rel_path} google_monitoring_alert_policy "{alert_name}" must wire notification_channels.'
            )

    return violations


def _check_availability_tf(tf_files: Dict[str, str]) -> List[str]:
    """Checks modular availability resources for HTTPS uptime checks, custom services, SLOs, and burn alerts.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []

    uptime_checks = _collect_resources(tf_files, "google_monitoring_uptime_check_config")
    for check_name in ("frontend_health", "ingest_api_health", "agent_api_health"):
        if check_name not in uptime_checks:
            violations.append(
                f'Terraform is missing google_monitoring_uptime_check_config "{check_name}".'
            )
            continue
        rel_path, check_body, _ = uptime_checks[check_name]
        if not re.search(r"^\s*use_ssl\s*=\s*true\s*$", check_body, re.MULTILINE):
            violations.append(
                f'{rel_path} uptime check "{check_name}" must enforce use_ssl = true.'
            )
        if not re.search(r"^\s*validate_ssl\s*=\s*true\s*$", check_body, re.MULTILINE):
            violations.append(
                f'{rel_path} uptime check "{check_name}" must enforce validate_ssl = true.'
            )
        if not re.search(
            r"^\s*count\s*=\s*var\.enable_uptime_checks\b", check_body, re.MULTILINE
        ):
            violations.append(
                f'{rel_path} uptime check "{check_name}" must gate provisioning via var.enable_uptime_checks.'
            )
        if not re.search(
            r"^\s*selected_regions\s*=\s*local\.selected_regions_or_null\s*$",
            check_body,
            re.MULTILINE,
        ):
            violations.append(
                f'{rel_path} uptime check "{check_name}" must configure selected_regions = local.selected_regions_or_null.'
            )

    custom_services = _collect_resources(tf_files, "google_monitoring_custom_service")
    for svc_name in ("agent_api", "ingest_api", "frontend"):
        if svc_name not in custom_services:
            violations.append(
                f'Terraform is missing google_monitoring_custom_service "{svc_name}".'
            )

    slos = _collect_resources(tf_files, "google_monitoring_slo")
    for slo_name in (
        "agent_api_availability_slo",
        "agent_api_latency_slo",
        "ingest_api_availability_slo",
        "frontend_availability_slo",
    ):
        if slo_name not in slos:
            violations.append(
                f'Terraform is missing google_monitoring_slo "{slo_name}".'
            )

    alert_policies = _collect_resources(tf_files, "google_monitoring_alert_policy")
    for alert_name in ("uptime_check_failure_alert", "slo_fast_burn_alert"):
        if alert_name not in alert_policies:
            violations.append(
                f'Terraform is missing google_monitoring_alert_policy "{alert_name}".'
            )

    combined_tf = "\n".join(tf_files.values())
    if "select_slo_burn_rate(" not in combined_tf:
        violations.append(
            "Terraform must configure error-budget burn-rate alerting via select_slo_burn_rate(...)."
        )

    return violations


def _check_auth_no_secrets_tf(tf_files: Dict[str, str]) -> List[str]:
    """Ensures zero secrets enter Terraform state and Identity Platform auth is hardened.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []

    for rel_path, content in tf_files.items():
        for match, _ in _iter_hcl_blocks(content, _TF_DATA_HEADER_RE):
            if match.group("type") == "google_secret_manager_secret_version":
                violations.append(
                    f'{rel_path} defines forbidden data "google_secret_manager_secret_version" "{match.group("name")}", which persists plaintext secrets in Terraform state.'
                )
        for match, _ in _iter_hcl_blocks(content, _TF_RESOURCE_HEADER_RE):
            if match.group("type") == "google_identity_platform_default_supported_idp_config":
                violations.append(
                    f'{rel_path} defines forbidden resource "google_identity_platform_default_supported_idp_config" "{match.group("name")}", which persists OAuth client_secret in Terraform state.'
                )

    auth_configs = _collect_resources(tf_files, "google_identity_platform_config")
    if "auth" not in auth_configs:
        violations.append('Terraform is missing google_identity_platform_config "auth".')
    else:
        rel_path, auth_body, _ = auth_configs["auth"]
        if not re.search(r"anonymous\s*\{\s*enabled\s*=\s*false\s*\}", auth_body, re.DOTALL):
            violations.append(
                f'{rel_path} google_identity_platform_config "auth" must explicitly set anonymous {{ enabled = false }}.'
            )
        if not re.search(
            r"phone_number\s*\{\s*enabled\s*=\s*false\s*\}", auth_body, re.DOTALL
        ):
            violations.append(
                f'{rel_path} google_identity_platform_config "auth" must explicitly set phone_number {{ enabled = false }}.'
            )

    return violations


def _check_storage_cmek_tf(tf_files: Dict[str, str]) -> List[str]:
    """Verifies Cloud KMS CMEK encryption and key rotation on the ChromaDB GCS bucket.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []

    kms_keys = _collect_resources(tf_files, "google_kms_crypto_key")
    if not kms_keys:
        violations.append(
            "Terraform must provision a regional google_kms_crypto_key for GCS CMEK encryption."
        )
    else:
        for key_name, (rel_path, key_body, _) in kms_keys.items():
            if not re.search(r"^\s*rotation_period\s*=\s*.+$", key_body, re.MULTILINE):
                violations.append(
                    f'{rel_path} google_kms_crypto_key "{key_name}" must configure automatic rotation_period.'
                )

    buckets = _collect_resources(tf_files, "google_storage_bucket")
    if "chroma_persistence" not in buckets:
        violations.append(
            'Terraform is missing google_storage_bucket "chroma_persistence".'
        )
    else:
        rel_path, bucket_body, _ = buckets["chroma_persistence"]
        if not re.search(
            r"encryption\s*\{[^}]*default_kms_key_name\s*=", bucket_body, re.DOTALL
        ):
            violations.append(
                f'{rel_path} google_storage_bucket "chroma_persistence" must configure encryption {{ default_kms_key_name = ... }} (CMEK).'
            )
        if not re.search(
            r"^\s*uniform_bucket_level_access\s*=\s*true\s*$", bucket_body, re.MULTILINE
        ):
            violations.append(
                f'{rel_path} google_storage_bucket "chroma_persistence" must enforce uniform_bucket_level_access = true.'
            )
        if not re.search(
            r'^\s*public_access_prevention\s*=\s*"enforced"\s*$',
            bucket_body,
            re.MULTILINE,
        ):
            violations.append(
                f'{rel_path} google_storage_bucket "chroma_persistence" must enforce public_access_prevention = "enforced".'
            )

    return violations


def _check_network_firewalls_tf(tf_files: Dict[str, str]) -> List[str]:
    """Verifies zero-internet VPC settings, restricted VIP routing, and explicit default-deny firewalls.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []

    vpcs = _collect_resources(tf_files, "google_compute_network")
    if "main" not in vpcs:
        violations.append('Terraform is missing google_compute_network "main".')
    else:
        rel_path, vpc_body, _ = vpcs["main"]
        if not re.search(
            r"^\s*delete_default_routes_on_create\s*=\s*true\s*$",
            vpc_body,
            re.MULTILINE,
        ):
            violations.append(
                f'{rel_path} google_compute_network "main" must enforce delete_default_routes_on_create = true.'
            )

    firewalls = _collect_resources(tf_files, "google_compute_firewall")
    has_deny_all_egress = False
    has_deny_all_ingress = False
    for fw_name, (rel_path, fw_body, _) in firewalls.items():
        if not re.search(r"log_config\s*\{[^}]*metadata\s*=", fw_body, re.DOTALL):
            violations.append(
                f'{rel_path} google_compute_firewall "{fw_name}" must enable log_config metadata logging.'
            )
        is_deny_all = bool(
            re.search(r'deny\s*\{\s*protocol\s*=\s*"all"\s*\}', fw_body, re.DOTALL)
        )
        is_default_deny_priority = bool(
            re.search(r"^\s*priority\s*=\s*65534\s*$", fw_body, re.MULTILINE)
        )
        if not (is_deny_all and is_default_deny_priority):
            continue
        if (
            re.search(r'^\s*direction\s*=\s*"EGRESS"\s*$', fw_body, re.MULTILINE)
            and '"0.0.0.0/0"' in fw_body
        ):
            has_deny_all_egress = True
        if (
            re.search(r'^\s*direction\s*=\s*"INGRESS"\s*$', fw_body, re.MULTILINE)
            and '"0.0.0.0/0"' in fw_body
        ):
            has_deny_all_ingress = True

    if not has_deny_all_egress:
        violations.append(
            'Terraform must define an explicit default-deny EGRESS google_compute_firewall rule for "0.0.0.0/0".'
        )
    if not has_deny_all_ingress:
        violations.append(
            'Terraform must define an explicit default-deny INGRESS google_compute_firewall rule for "0.0.0.0/0".'
        )

    combined_tf = "\n".join(tf_files.values())
    if "199.36.153.4/30" not in combined_tf or "restricted.googleapis.com." not in combined_tf:
        violations.append(
            "Terraform network module must configure restricted.googleapis.com (199.36.153.4/30) routing and DNS."
        )

    return violations


def _check_load_balancer_waf_tf(tf_files: Dict[str, str]) -> List[str]:
    """Verifies Cloud Armor WAF policies and attachment to all External HTTPS LB backend services.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []

    waf_policies = _collect_resources(tf_files, "google_compute_security_policy")
    if not waf_policies:
        violations.append(
            "Terraform must define at least one Cloud Armor google_compute_security_policy WAF."
        )
    else:
        for waf_name, (rel_path, waf_body, _) in waf_policies.items():
            if "evaluatePreconfiguredWaf(" not in waf_body:
                violations.append(
                    f'{rel_path} Cloud Armor policy "{waf_name}" must configure OWASP CRS rules via evaluatePreconfiguredWaf(...).'
                )
            if "deny(429)" not in waf_body:
                violations.append(
                    f'{rel_path} Cloud Armor policy "{waf_name}" must enforce IP rate limiting with deny(429).'
                )
            if re.search(r"^\s*preview\s*=\s*true\s*$", waf_body, re.MULTILINE):
                violations.append(
                    f'{rel_path} Cloud Armor policy "{waf_name}" must not hardcode preview = true.'
                )

    backends = _collect_resources(tf_files, "google_compute_backend_service")
    for backend_name in ("frontend_backend", "ingest_backend", "agent_backend"):
        if backend_name not in backends:
            violations.append(
                f'Terraform is missing google_compute_backend_service "{backend_name}".'
            )
            continue
        rel_path, body, _ = backends[backend_name]
        if not re.search(r"^\s*security_policy\s*=\s*.+$", body, re.MULTILINE):
            violations.append(
                f'{rel_path} backend service "{backend_name}" must attach a Cloud Armor security_policy.'
            )
        if not re.search(r"^\s*enable_cdn\s*=\s*false\s*$", body, re.MULTILINE):
            violations.append(
                f'{rel_path} backend service "{backend_name}" must set enable_cdn = false.'
            )

    return violations


def _check_all_tf_locations_and_tfvars(
    tf_files: Dict[str, str], infra_dir: str
) -> List[str]:
    """Scans all recursive `.tf` files and optional `terraform.tfvars` for forbidden locations or fail-open overrides.

    Args:
        tf_files: Recursive mapping of relative `.tf` file paths -> contents.
        infra_dir: Path to the root Terraform directory.

    Returns:
        List of policy violation messages (empty when compliant).
    """
    violations: List[str] = []
    if not os.path.isdir(infra_dir) or not tf_files:
        return [f"Missing Terraform files under directory: {infra_dir}"]

    for rel_path, tf_text in tf_files.items():
        for loc_match in re.finditer(
            r'^\s*location\s*=\s*"(?P<loc>[^"]+)"', tf_text, re.MULTILINE
        ):
            loc_val = loc_match.group("loc").strip().lower()
            if loc_val in FORBIDDEN_MULTI_LOCATIONS:
                violations.append(
                    f'infra/terraform/{rel_path} hardcodes non-regional location = "{loc_match.group("loc")}".'
                )

    tfvars_path = os.path.join(infra_dir, "terraform.tfvars")
    if os.path.isfile(tfvars_path):
        with open(tfvars_path, encoding="utf-8") as fh:
            tfvars_text = fh.read()

        region_match = re.search(
            r'^\s*region\s*=\s*"([^"]*)"', tfvars_text, re.MULTILINE
        )
        if region_match:
            tfvars_region = region_match.group(1).strip().lower()
            if not GCP_SINGLE_REGION_RE.match(tfvars_region):
                violations.append(
                    f"infra/terraform/terraform.tfvars sets invalid non-single-region region = {region_match.group(1)!r}."
                )

        fail_closed_match = re.search(
            r"^\s*model_armor_fail_closed\s*=\s*(false|0)\b",
            tfvars_text,
            re.MULTILINE | re.IGNORECASE,
        )
        if fail_closed_match:
            violations.append(
                "infra/terraform/terraform.tfvars disables model_armor_fail_closed; Cloud Run deployments must remain fail-closed."
            )

    return violations


def evaluate_repo_static_policies(repo_root: str) -> Tuple[bool, List[str]]:
    """Evaluates all static residency, security, CMEK, WAF, firewall, auth, and observability policies for `repo_root`.

    Args:
        repo_root: Root directory of the InteractiveRAG repository.

    Returns:
        Tuple `(ok, violations)` where `ok` is `True` iff `violations` is empty.
    """
    tf_subdir = os.path.join(repo_root, "infra", "terraform")
    infra_dir = tf_subdir if os.path.isdir(tf_subdir) else os.path.join(repo_root, "infra")
    tf_files = _load_tf_files(infra_dir)

    violations: List[str] = []
    violations.extend(_check_python_config(repo_root))
    violations.extend(_check_terraform_variables(tf_files, infra_dir))
    violations.extend(_check_cloud_run_tf(tf_files))
    violations.extend(_check_compliance_tf(tf_files))
    violations.extend(_check_observability_tf(tf_files))
    violations.extend(_check_availability_tf(tf_files))
    violations.extend(_check_auth_no_secrets_tf(tf_files))
    violations.extend(_check_storage_cmek_tf(tf_files))
    violations.extend(_check_network_firewalls_tf(tf_files))
    violations.extend(_check_load_balancer_waf_tf(tf_files))
    violations.extend(_check_all_tf_locations_and_tfvars(tf_files, infra_dir))
    return len(violations) == 0, violations


def main() -> int:
    """CLI entrypoint running static compliance and security policy checks against the repository.

    Returns:
        Exit status `0` when all static checks pass, or `1` when any violation is found.
    """
    default_root = os.path.dirname(
        os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    )
    parser = argparse.ArgumentParser(
        description="Verify static single-region residency, fail-closed Model Armor, CMEK, WAF, firewall, auth, and probe policies."
    )
    parser.add_argument(
        "--repo-root",
        default=default_root,
        help="Path to the InteractiveRAG repository root.",
    )
    args = parser.parse_args()

    ok, violations = evaluate_repo_static_policies(args.repo_root)
    if not ok:
        for item in violations:
            print(f"ERROR: {item}", file=sys.stderr)
        return 1

    print(
        "OK: Static policy check passed (single-region residency, secret-free state, CMEK, WAF, firewalls, probes, auth, and SLO alerts verified)."
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
