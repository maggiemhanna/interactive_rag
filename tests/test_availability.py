"""Automated offline unit test suite for Layer 3: Availability Design (`infra/terraform/modules/availability`).

Pure standard-library suite (runs under system Python without third-party GCP/ML
dependencies) verifying:
- Hybrid Cloud Monitoring HTTPS Uptime Checks (`frontend` & `agent_api` default, optional
  `ingest_api`, 3 checker regions, 300s period, TLS validation, content matchers).
- Cloud Monitoring Custom Services and Declarative SLOs (`good_total_ratio` availability SLOs
  across all three services + `distribution_cut` latency SLO on `agent_turn_latency_ms`).
- Availability alert policies with dynamic `alignment_period`/`duration`, `select_slo_burn_rate`
  fast burn, and wired `notification_channels`.
- Cloud Run `startup_probe` and `liveness_probe` configurations across all 3 microservices.
- Static pre-deploy policy gate enforcement (`evaluate_repo_static_policies`) against regressions.
- SLI / SLO / Reference SLA hierarchy documentation and mathematical consistency.
"""

import logging
import os
import re
import shutil
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from infra.scripts.check_static_policies import evaluate_repo_static_policies
from tests.policy_helpers import create_synthetic_repo_copy

logger = logging.getLogger("tests.availability")


class TestAvailabilityDesignTerraformAndPolicies(unittest.TestCase):
    """Verifies modular Terraform availability design resources, Cloud Run probes, and static policy gates."""

    def setUp(self) -> None:
        """Loads modular Terraform availability, Cloud Run, observability, variables, and outputs files."""
        self.infra_dir = os.path.join(REPO_ROOT, "infra", "terraform")
        with open(os.path.join(self.infra_dir, "main.tf"), encoding="utf-8") as fh:
            self.root_main_tf = fh.read()
        with open(
            os.path.join(self.infra_dir, "modules", "availability", "main.tf"),
            encoding="utf-8",
        ) as fh:
            self.availability_tf = fh.read()
        with open(
            os.path.join(self.infra_dir, "modules", "cloud_run", "main.tf"),
            encoding="utf-8",
        ) as fh:
            self.cloud_run_tf = fh.read()
        with open(
            os.path.join(self.infra_dir, "modules", "observability", "main.tf"),
            encoding="utf-8",
        ) as fh:
            self.observability_tf = fh.read()
        with open(os.path.join(self.infra_dir, "variables.tf"), encoding="utf-8") as fh:
            self.variables_tf = fh.read()
        with open(os.path.join(self.infra_dir, "outputs.tf"), encoding="utf-8") as fh:
            self.outputs_tf = fh.read()
        with open(
            os.path.join(self.infra_dir, "terraform.tfvars.example"), encoding="utf-8"
        ) as fh:
            self.tfvars_example = fh.read()

    def test_uptime_checks_cover_all_three_services_over_validated_https(self) -> None:
        """Verifies hybrid HTTPS uptime checks, 3-region defaults, 300s period, SSL validation, and matchers."""
        expected_checks = {
            "frontend_health": ("/healthz", "ok", "frontend"),
            "ingest_api_health": ("/api/ingest/health", "ingest-api", "ingest_api"),
            "agent_api_health": ("/api/agent/health", "agent-api", "agent_api"),
        }
        for name, (expected_path, expected_content, svc_key) in expected_checks.items():
            match = re.search(
                rf'resource\s+"google_monitoring_uptime_check_config"\s+"{name}"\s*\{{(?P<body>.*?)\n\}}',
                self.availability_tf,
                re.DOTALL,
            )
            self.assertIsNotNone(match, f"Missing uptime check resource '{name}'.")
            body = match.group("body")
            self.assertIn(
                f'count            = var.enable_uptime_checks && contains(var.uptime_check_services, "{svc_key}") ? 1 : 0',
                body,
            )
            self.assertIn("selected_regions = local.selected_regions_or_null", body)
            self.assertIn(f'path           = "{expected_path}"', body)
            self.assertIn("port           = 443", body)
            self.assertIn("use_ssl        = true", body)
            self.assertIn("validate_ssl   = true", body)
            self.assertIn("host       = var.lb_domain", body)
            self.assertIn(f'content = "{expected_content}"', body)

        self.assertIn('default     = ["frontend", "agent_api"]', self.variables_tf)
        self.assertIn('default     = ["USA_IOWA", "USA_VIRGINIA", "EUROPE"]', self.variables_tf)
        self.assertIn("default     = 300", self.variables_tf)
        self.assertIn('(var.environment == "prod")', self.root_main_tf)

    def test_declarative_monitoring_services_and_slos(self) -> None:
        """Verifies custom services and 4 declarative SLOs (3 availability + 1 latency distribution cut)."""
        for svc_name in ("agent_api", "ingest_api", "frontend"):
            self.assertIn(
                f'resource "google_monitoring_custom_service" "{svc_name}"',
                self.availability_tf,
            )

        for slo_name in (
            "agent_api_availability_slo",
            "ingest_api_availability_slo",
            "frontend_availability_slo",
        ):
            match = re.search(
                rf'resource\s+"google_monitoring_slo"\s+"{slo_name}"\s*\{{(?P<body>.*?)\n\}}',
                self.availability_tf,
                re.DOTALL,
            )
            self.assertIsNotNone(match, f"Missing availability SLO '{slo_name}'.")
            body = match.group("body")
            self.assertIn("rolling_period_days = var.slo_rolling_period_days", body)
            self.assertIn("good_total_ratio", body)
            self.assertIn("bad_service_filter", body)
            self.assertIn("total_service_filter", body)
            self.assertIn('response_code_class=\\"5xx\\"', body)

        latency_match = re.search(
            r'resource\s+"google_monitoring_slo"\s+"agent_api_latency_slo"\s*\{(?P<body>.*?)\n\}',
            self.availability_tf,
            re.DOTALL,
        )
        self.assertIsNotNone(latency_match, "Missing agent_api_latency_slo.")
        latency_body = latency_match.group("body")
        self.assertIn("distribution_cut", latency_body)
        self.assertIn("var.agent_turn_latency_metric_type", latency_body)
        self.assertIn("max = var.slo_agent_latency_threshold_ms", latency_body)

    def test_availability_alert_policies_probes_and_outputs(self) -> None:
        """Verifies dynamic uptime alert alignment, notification channels, Cloud Run probes, variables, and outputs."""
        uptime_alert = re.search(
            r'resource\s+"google_monitoring_alert_policy"\s+"uptime_check_failure_alert"\s*\{(?P<body>.*?)\n\}',
            self.availability_tf,
            re.DOTALL,
        )
        self.assertIsNotNone(uptime_alert, "Missing uptime_check_failure_alert.")
        uptime_body = uptime_alert.group("body")
        self.assertIn("notification_channels = var.notification_channel_ids", uptime_body)
        self.assertIn('dynamic "conditions"', uptime_body)
        self.assertIn("for_each = local.active_uptime_checks", uptime_body)
        self.assertIn("REDUCE_COUNT_FALSE", uptime_body)
        self.assertIn(
            "uptime_alert_alignment_period_seconds = max(60, var.uptime_check_period_seconds)",
            self.availability_tf,
        )
        self.assertIn(
            "uptime_alert_duration_seconds         = max(120, var.uptime_check_period_seconds)",
            self.availability_tf,
        )

        burn_alert = re.search(
            r'resource\s+"google_monitoring_alert_policy"\s+"slo_fast_burn_alert"\s*\{(?P<body>.*?)\n\}',
            self.availability_tf,
            re.DOTALL,
        )
        self.assertIsNotNone(burn_alert, "Missing slo_fast_burn_alert.")
        self.assertIn("notification_channels = var.notification_channel_ids", burn_alert.group("body"))
        self.assertEqual(self.availability_tf.count("select_slo_burn_rate("), 3)

        for svc_name, probe_path in (
            ("ingest_api", "/health"),
            ("agent_api", "/health"),
            ("frontend", "/healthz"),
        ):
            svc_match = re.search(
                rf'resource\s+"google_cloud_run_v2_service"\s+"{svc_name}"\s*\{{(?P<body>.*?)\n\}}',
                self.cloud_run_tf,
                re.DOTALL,
            )
            self.assertIsNotNone(svc_match, f"Missing Cloud Run service '{svc_name}'.")
            svc_body = svc_match.group("body")
            self.assertIn("startup_probe {", svc_body)
            self.assertIn("liveness_probe {", svc_body)
            self.assertIn(f'path = "{probe_path}"', svc_body)

        period_match = re.search(
            r'variable\s+"uptime_check_period_seconds"\s*\{.*?default\s*=\s*([0-9]+)',
            self.variables_tf,
            re.DOTALL,
        )
        self.assertIsNotNone(period_match)
        self.assertEqual(int(period_match.group(1)), 300)

        for var_name in (
            "enable_uptime_checks",
            "uptime_check_services",
            "uptime_check_selected_regions",
            "uptime_check_period_seconds",
            "uptime_check_timeout_seconds",
            "slo_rolling_period_days",
            "slo_agent_availability_goal",
            "slo_agent_latency_goal",
            "slo_agent_latency_threshold_ms",
            "slo_ingest_availability_goal",
            "slo_frontend_availability_goal",
            "slo_fast_burn_rate_threshold",
        ):
            self.assertIn(f'variable "{var_name}"', self.variables_tf)
            self.assertIn(f"{var_name}", self.tfvars_example)

        for out_name in (
            "uptime_check_ids",
            "monitoring_service_ids",
            "slo_ids",
            "availability_alert_policy_ids",
            "notification_channel_ids",
        ):
            self.assertIn(f'output "{out_name}"', self.outputs_tf)

    def test_static_policy_gate_catches_availability_and_probe_regressions(self) -> None:
        """Verifies `evaluate_repo_static_policies` catches disabled SSL, missing SLOs, missing probes, and unwired channels."""
        ok, violations = evaluate_repo_static_policies(REPO_ROOT)
        self.assertTrue(ok, f"Expected static policy check to pass, got: {violations}")

        syn_root = create_synthetic_repo_copy(REPO_ROOT, prefix="avail_static_policy_")
        try:
            avail_path = os.path.join(
                syn_root, "infra", "terraform", "modules", "availability", "main.tf"
            )
            cr_path = os.path.join(
                syn_root, "infra", "terraform", "modules", "cloud_run", "main.tf"
            )
            with open(avail_path, encoding="utf-8") as fh:
                orig_avail = fh.read()
            with open(cr_path, encoding="utf-8") as fh:
                orig_cr = fh.read()

            # Regression 1: Disabling TLS validation on an uptime check
            with open(avail_path, "w", encoding="utf-8") as fh:
                fh.write(
                    orig_avail.replace("validate_ssl   = true", "validate_ssl   = false", 1)
                )
            ok_ssl, v_ssl = evaluate_repo_static_policies(syn_root)
            self.assertFalse(ok_ssl)
            self.assertTrue(any("validate_ssl = true" in m for m in v_ssl), v_ssl)

            # Regression 2: Removing an availability SLO
            with open(avail_path, "w", encoding="utf-8") as fh:
                fh.write(
                    orig_avail.replace(
                        'resource "google_monitoring_slo" "agent_api_availability_slo"',
                        'resource "google_monitoring_slo" "removed_slo"',
                        1,
                    )
                )
            ok_slo, v_slo = evaluate_repo_static_policies(syn_root)
            self.assertFalse(ok_slo)
            self.assertTrue(any("agent_api_availability_slo" in m for m in v_slo), v_slo)

            # Regression 3: Removing notification_channels from an availability alert policy
            with open(avail_path, "w", encoding="utf-8") as fh:
                fh.write(
                    orig_avail.replace(
                        "  notification_channels = var.notification_channel_ids\n",
                        "",
                        1,
                    )
                )
            ok_nc, v_nc = evaluate_repo_static_policies(syn_root)
            self.assertFalse(ok_nc)
            self.assertTrue(any("notification_channels" in m for m in v_nc), v_nc)

            with open(avail_path, "w", encoding="utf-8") as fh:
                fh.write(orig_avail)

            # Regression 4: Removing Cloud Run liveness_probe
            with open(cr_path, "w", encoding="utf-8") as fh:
                fh.write(orig_cr.replace("liveness_probe {", "disabled_probe {", 1))
            ok_probe, v_probe = evaluate_repo_static_policies(syn_root)
            self.assertFalse(ok_probe)
            self.assertTrue(any("liveness_probe" in m for m in v_probe), v_probe)
        finally:
            shutil.rmtree(syn_root, ignore_errors=True)

    def test_sli_slo_sla_hierarchy_documentation_and_defaults(self) -> None:
        """Verifies default SLO goals maintain a strict safety margin above reference SLAs and are documented in README.md."""

        def _default_float(var_name: str) -> float:
            """Extracts the numeric default value for `var_name` from `variables.tf`."""
            m = re.search(
                rf'variable\s+"{var_name}"\s*\{{.*?default\s*=\s*([0-9.]+)',
                self.variables_tf,
                re.DOTALL,
            )
            self.assertIsNotNone(m, f"Could not parse default for {var_name}")
            return float(m.group(1))

        agent_avail_slo = _default_float("slo_agent_availability_goal")
        ingest_avail_slo = _default_float("slo_ingest_availability_goal")
        frontend_avail_slo = _default_float("slo_frontend_availability_goal")
        agent_latency_slo = _default_float("slo_agent_latency_goal")

        self.assertGreater(agent_avail_slo, 0.990)
        self.assertGreater(ingest_avail_slo, 0.990)
        self.assertGreater(frontend_avail_slo, 0.995)
        self.assertGreaterEqual(agent_latency_slo, 0.90)

        with open(os.path.join(REPO_ROOT, "README.md"), encoding="utf-8") as fh:
            readme = fh.read()
        self.assertIn("Cloud Monitoring Uptime Checks", readme)
        self.assertIn("Declarative Cloud Monitoring SLOs", readme)
        self.assertIn("SLI / SLO / Reference SLA Hierarchy", readme)


if __name__ == "__main__":
    logger.info("Running Layer 3 Availability Design unit test suite...")
    unittest.main(verbosity=2)
