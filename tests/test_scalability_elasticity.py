"""Automated offline unit test suite for Layer 6: Scalability & Elasticity.

Verifies:
- Modular 4-package backend split (`src.ingest`, `src.manage`, `src.query`, `src.agent`).
- 2-service Cloud Run route isolation (`ingest-api` vs `agent-api`) and shared in-container rate limiting.
- Configurable `/tmp` LRU cache quotas (`CHROMA_TMP_MAX_BYTES`, `CHROMA_TMP_MIN_FREE_BYTES`).
- Incremental MD5 delta synchronization to GCS (`storage.gcs_push` uploaded/skipped/deleted counts).
- Terraform per-service concurrency, dedicated `/24` subnets, and horizontal scaling alerts/widgets.
"""

from __future__ import annotations

import asyncio
import inspect
import json
import os
import shutil
import tempfile
import threading
import time
from typing import Dict
import unittest
from unittest.mock import patch

from fastapi.testclient import TestClient
import httpx

from infra.scripts.check_static_policies import evaluate_repo_static_policies
import src.agent
from src.agent import app as agent_app_module
from src.agent import graph as agent_graph_module
from src.core import config as config_module
from src.core.compliance.policy import reset_rate_limiters
from src.core.context import (
    RequestContext,
    bind_request_context,
    get_request_id,
    reset_request_context,
)
from src.core.logger import setup_logging
from src.core.observability import get_recorded_spans
from src.core.storage import chroma as chroma_module
from src.core.storage import evict_tmp_cache, gcs_sync as gcs_sync_module, user_write_lock
import src.ingest
from src.ingest import app as ingest_app_module
from src.ingest import routes as ingest_routes_module
from src.ingest import upload_parser as upload_parser_module
import src.manage
import src.query
from tests.helpers import (
    DeterministicFakeEmbeddings,
    FakeGCSBucket,
    GroundedCitingChatModel,
    REPO_ROOT,
    cleanup_chroma_tmpdir,
    make_test_pdf,
    reset_memory_saver,
)

logger = setup_logging(name="tests.scalability_elasticity")


class TestModularPackageSplitAndTwoServiceIsolation(unittest.TestCase):
    """Verifies the 4-package modular split (`src/ingest`, `src/manage`, `src/query`, `src/agent`) and 2-service backend isolation."""

    def setUp(self) -> None:
        self.chroma_tmp = tempfile.mkdtemp(prefix="scale_chroma_")
        self.uploads_tmp = tempfile.mkdtemp(prefix="scale_uploads_")
        self.fake_bucket = FakeGCSBucket("interactive-rag-scale-bucket")
        reset_memory_saver()
        reset_rate_limiters()

        self.ingest_client = TestClient(ingest_app_module.app)
        self.agent_client = TestClient(agent_app_module.app)

    def tearDown(self) -> None:
        cleanup_chroma_tmpdir(self.chroma_tmp)
        shutil.rmtree(self.uploads_tmp, ignore_errors=True)
        reset_memory_saver()
        reset_rate_limiters()

    def _env(self, **overrides: str) -> Dict[str, str]:
        env = {
            "AUTH_DISABLED": "true",
            "K_SERVICE": "",
            "DEV_USER_ID": "scale_user",
            "GOOGLE_CLOUD_PROJECT": "interactive-rag",
            "GOOGLE_CLOUD_LOCATION": "us-central1",
            "ALLOWED_LLM_MODELS": "gemini-2.5-flash,gemini-2.5-pro,gemini-2.5-flash-lite",
            "ALLOWED_EMBEDDING_MODELS": "gemini-embedding-001,text-embedding-005",
            "LOCAL_CHROMA_ROOT": self.chroma_tmp,
            "UPLOAD_TMP_ROOT": self.uploads_tmp,
            "GCS_BUCKET_NAME": self.fake_bucket.name,
            "ARCHIVE_UPLOADS_TO_GCS": "false",
            "MODEL_ARMOR_TEMPLATE_ID": "",
            "MODEL_ARMOR_FAIL_CLOSED": "false",
        }
        env.update(overrides)
        return env

    def test_four_modular_packages_and_nonblocking_ingest(self) -> None:
        """Verifies `src/ingest`, `src/manage`, `src/query`, and `src/agent` exist cleanly and `POST /ingest` offloads blocking work via `asyncio.to_thread`."""
        self.assertTrue(hasattr(src.ingest, "ingest_router"))
        self.assertTrue(hasattr(src.manage, "collections_router"))
        self.assertTrue(hasattr(src.manage, "compliance_router"))
        self.assertTrue(hasattr(src.manage, "manage_router"))
        self.assertTrue(hasattr(src.query, "query_router"))
        self.assertTrue(hasattr(src.agent, "agent_router"))
        self.assertTrue(hasattr(src.agent, "app"))

        self.assertFalse(os.path.exists(os.path.join(REPO_ROOT, "src", "ingestion")))

        self.assertTrue(inspect.iscoroutinefunction(ingest_routes_module.ingest))
        routes_source = inspect.getsource(ingest_routes_module)
        self.assertNotIn("run_in_threadpool", routes_source)
        self.assertIn("asyncio.to_thread", routes_source)
        self.assertIn("asyncio.to_thread", inspect.getsource(upload_parser_module))

    def test_ingest_does_not_block_event_loop_for_health_checks(self) -> None:
        """Verifies concurrent `GET /health` responds on the same event loop while `POST /ingest` is blocked in PDF splitting or vector indexing, and that `RequestContext` propagates to worker threads."""
        entered_split = threading.Event()
        release_split = threading.Event()
        entered_ingest = threading.Event()
        release_ingest = threading.Event()
        observed_request_ids: Dict[str, str] = {}

        real_split_pdfs = upload_parser_module.split_pdfs
        real_ingest_documents = ingest_routes_module.ingest_documents

        def gated_split_pdfs(*args, **kwargs):
            observed_request_ids["split_pdfs"] = get_request_id()
            entered_split.set()
            self.assertTrue(release_split.wait(timeout=5.0))
            return real_split_pdfs(*args, **kwargs)

        def gated_ingest_documents(*args, **kwargs):
            observed_request_ids["ingest_documents"] = get_request_id()
            entered_ingest.set()
            self.assertTrue(release_ingest.wait(timeout=5.0))
            return real_ingest_documents(*args, **kwargs)

        async def _exercise() -> None:
            transport = httpx.ASGITransport(app=ingest_app_module.app)
            async with httpx.AsyncClient(transport=transport, base_url="http://testserver") as client:
                ingest_task = asyncio.create_task(
                    client.post(
                        "/ingest",
                        headers={"X-Request-Id": "req-nonblocking-test"},
                        data={"collection_name": "nonblocking_col"},
                        files=[("files", ("doc.pdf", make_test_pdf("Non-blocking ingest"), "application/pdf"))],
                    )
                )

                try:
                    # 1. Verify GET /health succeeds while split_pdfs is blocked on a worker thread
                    self.assertTrue(
                        await asyncio.wait_for(asyncio.to_thread(entered_split.wait, 5.0), timeout=5.0)
                    )
                    health_during_split = await asyncio.wait_for(client.get("/health"), timeout=2.0)
                    self.assertEqual(health_during_split.status_code, 200)
                    self.assertEqual(health_during_split.json()["service"], "ingest-api")
                finally:
                    release_split.set()

                try:
                    # 2. Verify GET /health succeeds while ingest_documents is blocked on a worker thread
                    self.assertTrue(
                        await asyncio.wait_for(asyncio.to_thread(entered_ingest.wait, 5.0), timeout=5.0)
                    )
                    health_during_ingest = await asyncio.wait_for(client.get("/health"), timeout=2.0)
                    self.assertEqual(health_during_ingest.status_code, 200)
                    self.assertEqual(health_during_ingest.json()["service"], "ingest-api")
                finally:
                    release_ingest.set()

                ingest_response = await asyncio.wait_for(ingest_task, timeout=10.0)
                self.assertEqual(ingest_response.status_code, 200)
                self.assertEqual(ingest_response.headers.get("X-Request-Id"), "req-nonblocking-test")

        with patch.dict(
            os.environ,
            self._env(),
            clear=False,
        ), patch.object(
            gcs_sync_module, "_get_bucket", return_value=self.fake_bucket
        ), patch.object(
            chroma_module,
            "GoogleGenerativeAIEmbeddings",
            return_value=DeterministicFakeEmbeddings(),
        ), patch.object(
            upload_parser_module, "split_pdfs", side_effect=gated_split_pdfs
        ), patch.object(
            ingest_routes_module, "ingest_documents", side_effect=gated_ingest_documents
        ):
            asyncio.run(_exercise())

        self.assertEqual(observed_request_ids.get("split_pdfs"), "req-nonblocking-test")
        self.assertEqual(observed_request_ids.get("ingest_documents"), "req-nonblocking-test")

    def test_two_service_route_isolation_and_shared_agent_cache_and_rate_limiter(self) -> None:
        """Verifies `ingest-api` mounts only `/ingest` + `/health`, while `agent-api` mounts `/query`, `/collections`, `/compliance/my-data`, `/agent`, `/agent/stream` + `/health`."""
        ingest_paths = set(ingest_app_module.app.openapi()["paths"].keys())
        agent_paths = set(agent_app_module.app.openapi()["paths"].keys())

        self.assertEqual(ingest_paths, {"/ingest", "/health"})
        for forbidden_on_ingest in (
            "/query",
            "/collections",
            "/collections/{collection_name}",
            "/compliance/my-data",
            "/agent",
            "/agent/stream",
        ):
            self.assertNotIn(forbidden_on_ingest, ingest_paths)

        for required_on_agent in (
            "/query",
            "/collections",
            "/collections/{collection_name}",
            "/compliance/my-data",
            "/agent",
            "/agent/stream",
            "/health",
        ):
            self.assertIn(required_on_agent, agent_paths)
        self.assertNotIn("/ingest", agent_paths)

        with patch.dict(
            os.environ,
            self._env(RATE_LIMIT_QUERY_PER_MINUTE="2"),
            clear=False,
        ), patch.object(
            gcs_sync_module, "_get_bucket", return_value=self.fake_bucket
        ), patch.object(
            chroma_module,
            "GoogleGenerativeAIEmbeddings",
            return_value=DeterministicFakeEmbeddings(),
        ), patch.object(
            agent_graph_module,
            "ChatGoogleGenerativeAI",
            side_effect=GroundedCitingChatModel,
        ):
            self.assertEqual(self.ingest_client.get("/collections").status_code, 404)
            self.assertEqual(
                self.ingest_client.post("/query", json={"query": "hi", "collection_name": "c"}).status_code,
                404,
            )
            self.assertEqual(self.ingest_client.get("/compliance/my-data").status_code, 404)
            self.assertEqual(
                self.agent_client.post("/ingest", json={"pdf_paths": ["a.pdf"], "collection_name": "c"}).status_code,
                404,
            )

            r_ing = self.ingest_client.post(
                "/ingest",
                data={"collection_name": "shared_col"},
                files=[("files", ("doc.pdf", make_test_pdf("Shared cache test"), "application/pdf"))],
            )
            self.assertEqual(r_ing.status_code, 200)

            r_q1 = self.agent_client.post(
                "/query",
                json={"query": "Shared cache", "collection_name": "shared_col"},
            )
            self.assertEqual(r_q1.status_code, 200)

            r_a2 = self.agent_client.post(
                "/agent",
                json={"query": "Shared cache", "collection_name": "shared_col", "stream": False},
            )
            self.assertEqual(r_a2.status_code, 200)

            r_q3 = self.agent_client.post(
                "/query",
                json={"query": "Shared cache", "collection_name": "shared_col"},
            )
            self.assertEqual(r_q3.status_code, 429)


class TestStorageCacheBoundsAndIncrementalMD5Sync(unittest.TestCase):
    """Verifies configurable `/tmp` LRU cache bounds and incremental MD5 delta sync to GCS."""

    def setUp(self) -> None:
        self.tmp_root = tempfile.mkdtemp(prefix="scale_cache_sync_")
        self.fake_bucket = FakeGCSBucket("interactive-rag-delta-bucket")

    def tearDown(self) -> None:
        cleanup_chroma_tmpdir(self.tmp_root)

    def test_configurable_chroma_tmp_cache_quotas_and_lru_eviction(self) -> None:
        """Verifies `CHROMA_TMP_MAX_BYTES` and `CHROMA_TMP_MIN_FREE_BYTES` getters and LRU eviction."""
        with patch.dict(os.environ, {}, clear=False):
            os.environ.pop("CHROMA_TMP_MAX_BYTES", None)
            os.environ.pop("CHROMA_TMP_MIN_FREE_BYTES", None)
            self.assertEqual(config_module.get_chroma_tmp_max_bytes(), 536870912)
            self.assertEqual(config_module.get_chroma_tmp_min_free_bytes(), 268435456)

        with patch.dict(
            os.environ,
            {"CHROMA_TMP_MAX_BYTES": "1024", "CHROMA_TMP_MIN_FREE_BYTES": "0"},
            clear=False,
        ):
            self.assertEqual(config_module.get_chroma_tmp_max_bytes(), 1024)
            self.assertEqual(config_module.get_chroma_tmp_min_free_bytes(), 0)

            u_old = os.path.join(self.tmp_root, "tenant_old")
            u_new = os.path.join(self.tmp_root, "tenant_new")
            os.makedirs(u_old, exist_ok=True)
            os.makedirs(u_new, exist_ok=True)
            with open(os.path.join(u_old, "segment.bin"), "wb") as fh:
                fh.write(b"x" * 700)
            with open(os.path.join(u_new, "segment.bin"), "wb") as fh:
                fh.write(b"y" * 700)

            now = time.time()
            os.utime(u_old, (now - 120, now - 120))
            os.utime(u_new, (now, now))

            with patch.dict(
                os.environ,
                {
                    "LOCAL_CHROMA_ROOT": self.tmp_root,
                    "GCS_BUCKET_NAME": self.fake_bucket.name,
                },
                clear=False,
            ):
                evict_tmp_cache(exclude_uid="tenant_new")

            self.assertFalse(os.path.exists(u_old))
            self.assertTrue(os.path.exists(u_new))

    def test_incremental_md5_delta_push_skips_unchanged_blobs_and_deletes_stale_blobs(self) -> None:
        """Verifies `_push_user_dir_to_gcs` skips unchanged files via MD5 comparison and records span attributes."""
        uid = "delta_tenant"
        env = {
            "GCS_BUCKET_NAME": self.fake_bucket.name,
            "LOCAL_CHROMA_ROOT": self.tmp_root,
        }

        ctx1 = RequestContext(
            request_id="req-delta-1",
            trace_id="105445aa7843bc8bf206b12000100000",
            service_name="ingest-api",
            uid=uid,
        )
        # Seed an archived PDF under users/{uid}/uploads/ to ensure snapshot push never touches uploads/
        upload_blob_name = f"users/{uid}/uploads/20261124T000000Z_abc123_report.pdf"
        self.fake_bucket.blob(upload_blob_name).upload_from_string(b"%PDF-1.4 archived")

        t1 = bind_request_context(ctx1)
        try:
            with patch.dict(os.environ, env, clear=False), patch.object(
                gcs_sync_module, "_get_bucket", return_value=self.fake_bucket
            ):
                with user_write_lock(uid) as user_dir:
                    chroma_dir = os.path.join(user_dir, "chroma")
                    seg_dir = os.path.join(chroma_dir, "hnsw_segment_01")
                    fts_dir = os.path.join(user_dir, "fts")
                    os.makedirs(seg_dir, exist_ok=True)
                    os.makedirs(fts_dir, exist_ok=True)
                    sqlite_file = os.path.join(chroma_dir, "chroma.sqlite3")
                    hnsw_data = os.path.join(seg_dir, "data_level0.bin")
                    hnsw_header = os.path.join(seg_dir, "header.bin")
                    fts_file = os.path.join(fts_dir, "financial_reports.sqlite3")

                    with open(sqlite_file, "wb") as fh:
                        fh.write(b"sqlite-v1-content")
                    with open(hnsw_data, "wb") as fh:
                        fh.write(b"hnsw-graph-vectors-unchanged" * 50)
                    with open(hnsw_header, "wb") as fh:
                        fh.write(b"hnsw-header-unchanged")
                    with open(fts_file, "wb") as fh:
                        fh.write(b"fts5-index-unchanged")

                spans_1 = [s for s in get_recorded_spans() if s["name"] == "storage.gcs_push"]
                self.assertEqual(len(spans_1), 1)
                self.assertEqual(spans_1[0]["attributes"]["uploaded_files"], 4)
                self.assertEqual(spans_1[0]["attributes"]["skipped_files"], 0)
                self.assertEqual(spans_1[0]["attributes"]["deleted_files"], 0)
        finally:
            reset_request_context(t1)

        gen_data_before = self.fake_bucket.blob(
            f"users/{uid}/chroma/hnsw_segment_01/data_level0.bin"
        ).generation
        gen_header_before = self.fake_bucket.blob(
            f"users/{uid}/chroma/hnsw_segment_01/header.bin"
        ).generation
        gen_fts_before = self.fake_bucket.blob(
            f"users/{uid}/fts/financial_reports.sqlite3"
        ).generation

        ctx2 = RequestContext(
            request_id="req-delta-2",
            trace_id="205445aa7843bc8bf206b12000100000",
            service_name="ingest-api",
            uid=uid,
        )
        t2 = bind_request_context(ctx2)
        try:
            with patch.dict(os.environ, env, clear=False), patch.object(
                gcs_sync_module, "_get_bucket", return_value=self.fake_bucket
            ):
                with user_write_lock(uid) as user_dir:
                    sqlite_file = os.path.join(user_dir, "chroma", "chroma.sqlite3")
                    hnsw_header = os.path.join(user_dir, "chroma", "hnsw_segment_01", "header.bin")
                    with open(sqlite_file, "wb") as fh:
                        fh.write(b"sqlite-v2-modified-content")
                    os.remove(hnsw_header)

                spans_2 = [s for s in get_recorded_spans() if s["name"] == "storage.gcs_push"]
                self.assertEqual(len(spans_2), 1)
                self.assertEqual(spans_2[0]["attributes"]["uploaded_files"], 1)
                self.assertEqual(spans_2[0]["attributes"]["skipped_files"], 2)
                self.assertEqual(spans_2[0]["attributes"]["deleted_files"], 1)
        finally:
            reset_request_context(t2)

        gen_data_after = self.fake_bucket.blob(
            f"users/{uid}/chroma/hnsw_segment_01/data_level0.bin"
        ).generation
        gen_fts_after = self.fake_bucket.blob(
            f"users/{uid}/fts/financial_reports.sqlite3"
        ).generation
        self.assertEqual(gen_data_before, gen_data_after)
        self.assertEqual(gen_fts_before, gen_fts_after)
        self.assertIsNotNone(gen_header_before)
        self.assertFalse(
            self.fake_bucket.blob(f"users/{uid}/chroma/hnsw_segment_01/header.bin").exists()
        )
        self.assertTrue(
            self.fake_bucket.blob(upload_blob_name).exists(),
            "Snapshot push must never delete archived PDFs under users/{uid}/uploads/",
        )
        version_doc = json.loads(
            self.fake_bucket.blob(f"users/{uid}/version.json").download_as_text()
        )
        self.assertIn("version", version_doc)


class TestTerraformAndStaticScalingPolicies(unittest.TestCase):
    """Verifies Terraform scaling, concurrency, subnet, and monitoring definitions."""

    def test_terraform_scaling_concurrency_subnet_and_monitoring_definitions(self) -> None:
        """Verifies static policy compliance and Terraform scaling/concurrency/alerting definitions in `infra/`."""
        ok, violations = evaluate_repo_static_policies(REPO_ROOT)
        self.assertTrue(ok, f"Expected static policy check to pass, got: {violations}")
        self.assertEqual(violations, [])

        infra_dir = os.path.join(REPO_ROOT, "infra", "terraform")
        with open(os.path.join(infra_dir, "variables.tf"), encoding="utf-8") as fh:
            vars_tf = fh.read()
        for var_name in (
            "ingest_concurrency",
            "agent_concurrency",
            "frontend_concurrency",
            "chroma_tmp_max_bytes",
            "chroma_tmp_min_free_bytes",
        ):
            self.assertIn(f'variable "{var_name}"', vars_tf)

        with open(
            os.path.join(infra_dir, "modules", "cloud_run", "main.tf"),
            encoding="utf-8",
        ) as fh:
            cr_tf = fh.read()
        self.assertIn("max_instance_request_concurrency = var.ingest_concurrency", cr_tf)
        self.assertIn("max_instance_request_concurrency = var.agent_concurrency", cr_tf)
        self.assertIn("max_instance_request_concurrency = var.frontend_concurrency", cr_tf)
        self.assertEqual(cr_tf.count('name  = "CHROMA_TMP_MAX_BYTES"'), 2)
        self.assertEqual(cr_tf.count('name  = "CHROMA_TMP_MIN_FREE_BYTES"'), 2)

        with open(
            os.path.join(infra_dir, "modules", "observability", "main.tf"),
            encoding="utf-8",
        ) as fh:
            obs_tf = fh.read()
        for alert_name in (
            "agent_high_latency_alert",
            "cloud_run_memory_saturation_alert",
            "cloud_run_5xx_error_rate_alert",
        ):
            self.assertIn(f'resource "google_monitoring_alert_policy" "{alert_name}"', obs_tf)
        for widget_title in (
            "9. Cloud Run Active Container Instances by Service (Horizontal Scaling)",
            "10. Cloud Run CPU & Memory (+ /tmp tmpfs) Utilization (p95)",
            "11. Cloud Run Max Concurrent Requests per Instance (p95)",
            "12. Cloud Run End-to-End Request Latencies by Service (p50 / p95)",
        ):
            self.assertIn(widget_title, obs_tf)


if __name__ == "__main__":
    logger.info("Running Layer 6 Scalability & Elasticity unit test suite...")
    unittest.main(verbosity=2)
