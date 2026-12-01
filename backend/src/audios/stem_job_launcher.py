# Copyright 2026 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.
"""Launchers for executing audio stem separation as a Cloud Run Job or local subprocess."""

import asyncio
from dataclasses import dataclass, field
import json
import logging
import os
from pathlib import Path
import re
import sys
import tempfile
import time
from typing import Any, Literal, Protocol
import uuid

import google.auth
from google.auth.transport.requests import Request as GoogleAuthRequest
import httpx

from src.config.config_service import config_service

logger = logging.getLogger(__name__)

_CLOUD_RUN_API_BASE = "https://run.googleapis.com/v2"
_CLOUD_PLATFORM_SCOPE = "https://www.googleapis.com/auth/cloud-platform"
_LOCAL_TRACKING_TTL_SECONDS = 1800.0
_MAX_TRACKED_LOCAL_JOBS = 128
_LOCAL_CROSS_WORKER_POLL_SECONDS = 0.5
_DEFAULT_LOCAL_STATE_DIR = (
    Path(tempfile.gettempdir()) / "creative_studio_stem_runs"
)
_SAFE_LOCAL_REF_RE = re.compile(r"^local:[A-Za-z0-9:_-]{1,128}$")

ExecutionStatusLiteral = Literal["running", "succeeded", "failed", "unknown"]


@dataclass(frozen=True)
class ExecutionState:
    """Live execution status reported by Cloud Run Jobs or the local runner."""

    state: ExecutionStatusLiteral
    error_message: str | None = None


class StemJobLauncher(Protocol):
    """Interface for triggering and inspecting isolated stem separation jobs."""

    async def start_job(self, source_gcs_uri: str, cache_key: str) -> str:
        """Starts an isolated stem job and returns an execution reference."""

    async def get_execution_state(self, execution_ref: str) -> ExecutionState:
        """Returns the current lifecycle state of ``execution_ref``."""

    async def wait_for_completion(
        self,
        execution_ref: str,
        timeout_seconds: float,
    ) -> None:
        """Holds up to ``timeout_seconds`` if waiting keeps local CPU active."""


@dataclass
class _LocalRunEntry:
    """Tracked isolated OS subprocess running stem separation."""

    process: asyncio.subprocess.Process
    created_at: float
    done_event: asyncio.Event = field(default_factory=asyncio.Event)
    stderr_tail: str = ""
    finished_at: float | None = None


_LOCAL_RUNS: dict[str, _LocalRunEntry] = {}
_BACKGROUND_TASKS: set[asyncio.Task[None]] = set()


def _prune_local_runs() -> None:
    """Removes expired completed subprocess records so memory stays bounded."""
    now = time.monotonic()
    expired = [
        ref
        for ref, entry in _LOCAL_RUNS.items()
        if entry.finished_at is not None
        and (now - entry.finished_at) > _LOCAL_TRACKING_TTL_SECONDS
    ]
    for ref in expired:
        _LOCAL_RUNS.pop(ref, None)

    if len(_LOCAL_RUNS) > _MAX_TRACKED_LOCAL_JOBS:
        completed_refs = sorted(
            (
                ref
                for ref, entry in _LOCAL_RUNS.items()
                if entry.finished_at is not None
            ),
            key=lambda r: _LOCAL_RUNS[r].finished_at or 0.0,
        )
        for ref in completed_refs[: len(_LOCAL_RUNS) - _MAX_TRACKED_LOCAL_JOBS]:
            _LOCAL_RUNS.pop(ref, None)


def _state_file_path(state_dir: Path, execution_ref: str) -> Path | None:
    """Returns a safe shared-disk state path for ``local:*`` execution refs."""
    clean_ref = (execution_ref or "").strip()
    if not _SAFE_LOCAL_REF_RE.match(clean_ref):
        return None
    safe_name = clean_ref.replace(":", "_") + ".json"
    return state_dir / safe_name


def _write_local_run_state(
    state_dir: Path,
    execution_ref: str,
    payload: dict[str, Any],
) -> None:
    """Atomically writes local subprocess state so any Gunicorn worker can read it."""
    target = _state_file_path(state_dir, execution_ref)
    if target is None:
        return
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        tmp_path = target.with_name(
            f".{target.name}.{os.getpid()}.{uuid.uuid4().hex[:6]}.tmp"
        )
        tmp_path.write_text(json.dumps(payload), encoding="utf-8")
        os.replace(tmp_path, target)
    except OSError as exc:
        logger.warning(
            "Failed to persist local stem run state for %s: %s",
            execution_ref,
            exc,
        )


def _read_local_run_state(
    state_dir: Path,
    execution_ref: str,
) -> dict[str, Any] | None:
    """Reads persisted local subprocess state written by any worker."""
    target = _state_file_path(state_dir, execution_ref)
    if target is None or not target.is_file():
        return None
    try:
        data = json.loads(target.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else None
    except (OSError, ValueError):
        return None


def _local_run_gcs_blob_path(execution_ref: str) -> str | None:
    """Returns the GCS object path for a persisted ``local:*`` run state."""
    clean_ref = (execution_ref or "").strip()
    if not _SAFE_LOCAL_REF_RE.match(clean_ref):
        return None
    safe_name = clean_ref.replace(":", "_") + ".json"
    return f"audio_stems_cache/_local_runs/{safe_name}"


def _get_container_instance_id(state_dir: Path) -> str:
    """Returns a stable random UUID shared across Gunicorn workers in one container."""
    id_file = state_dir / ".instance_id"
    try:
        state_dir.mkdir(parents=True, exist_ok=True)
        try:
            fd = os.open(
                str(id_file),
                os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                0o600,
            )
            generated = uuid.uuid4().hex
            try:
                os.write(fd, generated.encode("utf-8"))
            finally:
                os.close(fd)
            return generated
        except FileExistsError:
            existing = id_file.read_text(encoding="utf-8").strip()
            if existing:
                return existing
    except OSError:
        pass
    return uuid.uuid4().hex


def _write_local_run_state_gcs_sync(
    gcs_service: Any,
    execution_ref: str,
    payload: dict[str, Any],
) -> None:
    """Persists ``local:*`` run state to GCS so all Cloud Run instances see it."""
    if gcs_service is None:
        return
    blob_path = _local_run_gcs_blob_path(execution_ref)
    if blob_path is None:
        return
    try:
        gcs_service.upload_bytes_to_gcs(
            json.dumps(payload).encode("utf-8"),
            blob_path,
            "application/json",
        )
    except Exception as exc:
        logger.warning(
            "Failed to persist local stem run state to GCS for %s: %s",
            execution_ref,
            exc,
        )


def _read_local_run_state_gcs_sync(
    gcs_service: Any,
    execution_ref: str,
) -> dict[str, Any] | None:
    """Reads ``local:*`` run state from GCS written by any Cloud Run instance."""
    if gcs_service is None:
        return None
    blob_path = _local_run_gcs_blob_path(execution_ref)
    if blob_path is None:
        return None
    try:
        blob = gcs_service.bucket.blob(blob_path)
        if not blob.exists():
            return None
        data = json.loads(blob.download_as_bytes().decode("utf-8"))
        return data if isinstance(data, dict) else None
    except Exception as exc:
        logger.warning(
            "Failed to read local stem run state from GCS for %s: %s",
            execution_ref,
            exc,
        )
        return None


def _is_pid_alive(pid: int) -> bool:
    """Returns True if ``pid`` still exists in the OS process table."""
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def _prune_local_state_files(state_dir: Path) -> None:
    """Removes expired shared-disk state files so /tmp stays bounded."""
    if not state_dir.is_dir():
        return
    now = time.time()
    try:
        for path in state_dir.glob("local_*.json"):
            try:
                data = json.loads(path.read_text(encoding="utf-8"))
            except (OSError, ValueError):
                continue
            finished_at = data.get("finished_at")
            created_at = data.get("created_at")
            if (
                isinstance(finished_at, (int, float))
                and (now - float(finished_at)) > _LOCAL_TRACKING_TTL_SECONDS
            ):
                path.unlink(missing_ok=True)
            elif (
                finished_at is None
                and isinstance(created_at, (int, float))
                and (now - float(created_at)) > _LOCAL_TRACKING_TTL_SECONDS
            ):
                pid = int(data.get("pid") or 0)
                owner_pid = int(data.get("owner_pid") or 0)
                if not _is_pid_alive(pid) and not _is_pid_alive(owner_pid):
                    path.unlink(missing_ok=True)
    except OSError:
        return


async def _monitor_local_process(
    ref: str,
    entry: _LocalRunEntry,
    *,
    state_dir: Path,
    gcs_service: Any,
    instance_id: str,
    owner_pid: int,
    cache_key: str,
    created_wall_ts: float,
) -> None:
    """Drains child pipes to prevent blocking and records terminal exit state."""
    try:
        _, stderr_bytes = await entry.process.communicate()
        stderr_text = (
            (stderr_bytes or b"").decode("utf-8", errors="replace").strip()
        )
        if stderr_text:
            lines = [
                ln.strip() for ln in stderr_text.splitlines() if ln.strip()
            ]
            entry.stderr_tail = lines[-1][:400] if lines else ""
        if entry.process.returncode not in (0, None):
            logger.warning(
                "Local stem runner subprocess %s exited with code %s: %s",
                ref,
                entry.process.returncode,
                entry.stderr_tail,
            )
    except Exception as exc:
        logger.warning(
            "Error monitoring local stem subprocess %s: %s", ref, exc
        )
    finally:
        entry.finished_at = time.monotonic()
        ret = entry.process.returncode
        terminal_payload = {
            "execution_ref": ref,
            "cache_key": cache_key,
            "pid": entry.process.pid,
            "owner_pid": owner_pid,
            "instance_id": instance_id,
            "status": "succeeded" if ret == 0 else "failed",
            "returncode": ret,
            "stderr_tail": entry.stderr_tail,
            "created_at": created_wall_ts,
            "finished_at": time.time(),
        }
        _write_local_run_state(state_dir, ref, terminal_payload)
        await asyncio.to_thread(
            _write_local_run_state_gcs_sync,
            gcs_service,
            ref,
            terminal_payload,
        )
        entry.done_event.set()


class LocalSubprocessStemJobLauncher:
    """Runs ``python -m src.audios.stem_job_runner`` in an isolated OS process."""

    def __init__(
        self,
        state_dir: str | Path | None = None,
        gcs_service: Any = None,
        *,
        instance_id: str | None = None,
    ):
        self.state_dir = (
            Path(state_dir)
            if state_dir is not None
            else _DEFAULT_LOCAL_STATE_DIR
        )
        self.gcs_service = gcs_service
        self.instance_id = (
            instance_id
            if instance_id is not None
            else _get_container_instance_id(self.state_dir)
        )

    def bind_gcs_service(self, gcs_service: Any) -> None:
        """Attaches ``GcsService`` so local run state syncs across instances."""
        if self.gcs_service is None and gcs_service is not None:
            self.gcs_service = gcs_service

    async def start_job(self, source_gcs_uri: str, cache_key: str) -> str:
        _prune_local_runs()
        _prune_local_state_files(self.state_dir)
        child_env = {
            **os.environ,
            "STEM_SOURCE_GCS_URI": source_gcs_uri,
            "STEM_CACHE_KEY": cache_key,
        }
        proc = await asyncio.create_subprocess_exec(
            sys.executable,
            "-m",
            "src.audios.stem_job_runner",
            env=child_env,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
        ref = f"local:{proc.pid}:{uuid.uuid4().hex[:8]}"
        created_wall_ts = time.time()
        owner_pid = os.getpid()
        entry = _LocalRunEntry(process=proc, created_at=time.monotonic())
        _LOCAL_RUNS[ref] = entry
        initial_payload = {
            "execution_ref": ref,
            "cache_key": cache_key,
            "pid": proc.pid,
            "owner_pid": owner_pid,
            "instance_id": self.instance_id,
            "status": "running",
            "returncode": None,
            "stderr_tail": "",
            "created_at": created_wall_ts,
            "finished_at": None,
        }
        # Write #1 completes durably before the monitor task is scheduled so
        # Write #1 (running) and Write #2 (terminal) are strictly sequential.
        _write_local_run_state(self.state_dir, ref, initial_payload)
        await asyncio.to_thread(
            _write_local_run_state_gcs_sync,
            self.gcs_service,
            ref,
            initial_payload,
        )

        monitor_task = asyncio.create_task(
            _monitor_local_process(
                ref,
                entry,
                state_dir=self.state_dir,
                gcs_service=self.gcs_service,
                instance_id=self.instance_id,
                owner_pid=owner_pid,
                cache_key=cache_key,
                created_wall_ts=created_wall_ts,
            )
        )
        _BACKGROUND_TASKS.add(monitor_task)
        monitor_task.add_done_callback(_BACKGROUND_TASKS.discard)

        logger.info(
            "Spawned local stem runner subprocess %s for cache_key=%s",
            ref,
            cache_key,
        )
        return ref

    async def _interpret_persisted_state(
        self,
        execution_ref: str,
        persisted: dict[str, Any],
        *,
        from_local_disk: bool,
    ) -> ExecutionState:
        status_val = str(persisted.get("status") or "")
        if status_val == "succeeded":
            return ExecutionState(state="succeeded")
        if status_val == "failed":
            return ExecutionState(
                state="failed",
                error_message=str(persisted.get("stderr_tail") or "").strip()
                or "Local stem job exited with an error.",
            )
        if status_val != "running":
            return ExecutionState(state="unknown")

        record_instance_id = str(persisted.get("instance_id") or "").strip()
        is_same_instance = from_local_disk or (
            bool(record_instance_id) and record_instance_id == self.instance_id
        )
        if not is_same_instance:
            # Owned by another Cloud Run instance; never probe its PID locally.
            return ExecutionState(state="running")

        owner_pid = int(persisted.get("owner_pid") or 0)
        if owner_pid > 0 and _is_pid_alive(owner_pid):
            # Spawning Gunicorn worker is alive and owns recording exit status.
            return ExecutionState(state="running")

        # Spawning worker died (or legacy record without owner_pid): re-read
        # once before checking child PID so we never race a final exit write.
        refreshed = _read_local_run_state(self.state_dir, execution_ref)
        if refreshed is None or str(refreshed.get("status") or "") == "running":
            gcs_refreshed = await asyncio.to_thread(
                _read_local_run_state_gcs_sync,
                self.gcs_service,
                execution_ref,
            )
            if isinstance(gcs_refreshed, dict) and (
                str(gcs_refreshed.get("status") or "") != "running"
            ):
                refreshed = gcs_refreshed
        if isinstance(refreshed, dict):
            refreshed_status = str(refreshed.get("status") or "")
            if refreshed_status == "succeeded":
                return ExecutionState(state="succeeded")
            if refreshed_status == "failed":
                return ExecutionState(
                    state="failed",
                    error_message=str(
                        refreshed.get("stderr_tail") or ""
                    ).strip()
                    or "Local stem job exited with an error.",
                )

        child_pid = int(persisted.get("pid") or 0)
        if _is_pid_alive(child_pid):
            return ExecutionState(state="running")

        return ExecutionState(
            state="failed",
            error_message=(
                "Local stem runner subprocess exited unexpectedly "
                "(possibly out of memory)."
            ),
        )

    async def get_execution_state(self, execution_ref: str) -> ExecutionState:
        _prune_local_runs()
        # Tier 1: In-process fast path on the spawning worker.
        entry = _LOCAL_RUNS.get(execution_ref or "")
        if entry is not None:
            ret = entry.process.returncode
            if ret is None:
                return ExecutionState(state="running")
            if ret == 0:
                return ExecutionState(state="succeeded")
            return ExecutionState(
                state="failed",
                error_message=entry.stderr_tail
                or "Local stem job exited with an error.",
            )

        # Tier 2: Same-container shared disk fast path.
        local_persisted = _read_local_run_state(self.state_dir, execution_ref)
        if local_persisted is not None:
            return await self._interpret_persisted_state(
                execution_ref,
                local_persisted,
                from_local_disk=True,
            )

        # Tier 3: Cross-instance GCS state.
        gcs_persisted = await asyncio.to_thread(
            _read_local_run_state_gcs_sync,
            self.gcs_service,
            execution_ref,
        )
        if gcs_persisted is not None:
            return await self._interpret_persisted_state(
                execution_ref,
                gcs_persisted,
                from_local_disk=False,
            )

        return ExecutionState(state="unknown")

    async def wait_for_completion(
        self,
        execution_ref: str,
        timeout_seconds: float,
    ) -> None:
        if timeout_seconds <= 0:
            return
        # Tier 1: Spawning worker awaits done_event directly.
        entry = _LOCAL_RUNS.get(execution_ref or "")
        if entry is not None:
            if entry.done_event.is_set():
                return
            try:
                await asyncio.wait_for(
                    entry.done_event.wait(),
                    timeout=timeout_seconds,
                )
            except TimeoutError:
                return
            return

        # Tier 2: Only hold on the same container (where an active HTTP request
        # keeps this container's CPU allocated). Remote instances return right
        # away so client polls can hit the owning instance.
        if _read_local_run_state(self.state_dir, execution_ref) is None:
            return

        deadline = time.monotonic() + timeout_seconds
        while True:
            state = await self.get_execution_state(execution_ref)
            if state.state != "running":
                return
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                return
            await asyncio.sleep(
                min(_LOCAL_CROSS_WORKER_POLL_SECONDS, remaining)
            )


def _fetch_cloud_platform_bearer_token_sync() -> str:
    """Obtains an ADC OAuth2 access token for the Cloud Run Admin v2 API."""
    creds, _ = google.auth.default(scopes=[_CLOUD_PLATFORM_SCOPE])
    creds.refresh(GoogleAuthRequest())
    if not creds.token:
        raise RuntimeError(
            "Failed to obtain Google Cloud access token for Cloud Run Jobs API."
        )
    return str(creds.token)


def _parse_cloud_run_resource_state(payload: dict[str, Any]) -> ExecutionState:
    """Translates a Cloud Run v2 ``Execution`` or LRO ``Operation`` JSON payload."""
    # Unwrap google.longrunning.Operation if an operation name was polled.
    if "done" in payload and "taskCount" not in payload:
        if not payload.get("done"):
            return ExecutionState(state="running")
        op_err = payload.get("error")
        if isinstance(op_err, dict):
            return ExecutionState(
                state="failed",
                error_message=str(
                    op_err.get("message") or "Cloud Run Job operation failed."
                ),
            )
        inner = payload.get("response")
        if isinstance(inner, dict):
            payload = inner
        else:
            return ExecutionState(state="succeeded")

    conditions = payload.get("conditions")
    completed_msg: str | None = None
    if isinstance(conditions, list):
        for cond in conditions:
            if isinstance(cond, dict) and cond.get("type") == "Completed":
                cond_state = cond.get("state")
                cond_msg = str(cond.get("message") or "").strip() or None
                if cond_state == "CONDITION_SUCCEEDED":
                    return ExecutionState(state="succeeded")
                if cond_state == "CONDITION_FAILED":
                    return ExecutionState(
                        state="failed",
                        error_message=(
                            cond_msg or "Cloud Run stem separation job failed."
                        ),
                    )
                completed_msg = cond_msg

    failed_count = int(payload.get("failedCount") or 0)
    cancelled_count = int(payload.get("cancelledCount") or 0)
    if failed_count > 0 or cancelled_count > 0 or payload.get("cancelled"):
        return ExecutionState(
            state="failed",
            error_message=(
                completed_msg or "Cloud Run stem separation job failed."
            ),
        )

    succeeded_count = int(payload.get("succeededCount") or 0)
    if payload.get("completionTime") and succeeded_count > 0:
        return ExecutionState(state="succeeded")

    return ExecutionState(state="running")


class CloudRunStemJobLauncher:
    """Triggers and polls the dedicated ``google_cloud_run_v2_job`` via REST."""

    def __init__(
        self,
        project_id: str | None = None,
        region: str | None = None,
        job_name: str | None = None,
        *,
        allow_local_fallback: bool = False,
        gcs_service: Any = None,
    ):
        self.project_id = (
            project_id if project_id is not None else config_service.PROJECT_ID
        ).strip()
        self.region = (
            region
            if region is not None
            else (
                config_service.AUDIO_STEM_JOB_REGION
                or config_service.REGION
                or os.getenv("REGION", "")
                or config_service.WORKFLOWS_LOCATION
            )
        ).strip()
        self.job_name = (
            job_name
            if job_name is not None
            else config_service.AUDIO_STEM_JOB_NAME
        ).strip()
        self.allow_local_fallback = allow_local_fallback
        self._fallback_launcher = LocalSubprocessStemJobLauncher(
            gcs_service=gcs_service
        )

    def bind_gcs_service(self, gcs_service: Any) -> None:
        """Forwards ``GcsService`` binding to the local fallback launcher."""
        self._fallback_launcher.bind_gcs_service(gcs_service)

    async def start_job(self, source_gcs_uri: str, cache_key: str) -> str:
        if not self.project_id or not self.region or not self.job_name:
            raise RuntimeError(
                "Cloud Run stem job is not configured "
                "(PROJECT_ID, AUDIO_STEM_JOB_REGION, and AUDIO_STEM_JOB_NAME "
                "are required)."
            )

        token = await asyncio.to_thread(_fetch_cloud_platform_bearer_token_sync)
        url = (
            f"{_CLOUD_RUN_API_BASE}/projects/{self.project_id}"
            f"/locations/{self.region}/jobs/{self.job_name}:run"
        )
        env_overrides = [
            {
                "name": "STEM_SOURCE_GCS_URI",
                "value": source_gcs_uri,
            },
            {
                "name": "STEM_CACHE_KEY",
                "value": cache_key,
            },
        ]
        if config_service.GENMEDIA_BUCKET:
            env_overrides.append(
                {
                    "name": "GENMEDIA_BUCKET",
                    "value": config_service.GENMEDIA_BUCKET,
                }
            )
        body = {
            "overrides": {
                "containerOverrides": [
                    {
                        "env": env_overrides,
                    }
                ]
            }
        }
        async with httpx.AsyncClient(timeout=30.0) as client:
            resp = await client.post(
                url,
                headers={"Authorization": f"Bearer {token}"},
                json=body,
            )

        if resp.status_code in (403, 404) and self.allow_local_fallback:
            logger.warning(
                "Cloud Run stem job '%s' (%s) unavailable (HTTP %s); "
                "falling back to isolated local subprocess runner.",
                self.job_name,
                self.region,
                resp.status_code,
            )
            return await self._fallback_launcher.start_job(
                source_gcs_uri, cache_key
            )

        if resp.status_code >= 400:
            logger.error(
                "Cloud Run Jobs :run failed (%s) for job %s in %s: %s",
                resp.status_code,
                self.job_name,
                self.region,
                resp.text[:500],
            )
            raise RuntimeError(
                f"Failed to launch Cloud Run stem job '{self.job_name}' "
                f"in '{self.region}' (HTTP {resp.status_code})."
            )

        data = resp.json()
        meta = data.get("metadata") if isinstance(data, dict) else None
        inner = data.get("response") if isinstance(data, dict) else None
        execution_ref = str(
            (meta.get("name") if isinstance(meta, dict) else "")
            or (inner.get("name") if isinstance(inner, dict) else "")
            or (data.get("name") if isinstance(data, dict) else "")
        ).strip()
        logger.info(
            "Triggered Cloud Run stem job '%s' -> %s (cache_key=%s)",
            self.job_name,
            execution_ref,
            cache_key,
        )
        return execution_ref

    async def get_execution_state(self, execution_ref: str) -> ExecutionState:
        raw_ref = (execution_ref or "").strip()
        if raw_ref.startswith("local:"):
            return await self._fallback_launcher.get_execution_state(raw_ref)
        clean_ref = raw_ref.lstrip("/")
        if not clean_ref:
            return ExecutionState(state="unknown")

        try:
            token = await asyncio.to_thread(
                _fetch_cloud_platform_bearer_token_sync
            )
            url = f"{_CLOUD_RUN_API_BASE}/{clean_ref}"
            async with httpx.AsyncClient(timeout=20.0) as client:
                resp = await client.get(
                    url,
                    headers={"Authorization": f"Bearer {token}"},
                )
        except Exception as exc:
            logger.warning(
                "Transient error querying Cloud Run execution %s: %s",
                clean_ref,
                exc,
            )
            return ExecutionState(state="unknown")

        if resp.status_code == 404:
            return ExecutionState(state="unknown")
        if resp.status_code >= 400:
            logger.warning(
                "Unexpected HTTP %s querying Cloud Run execution %s: %s",
                resp.status_code,
                clean_ref,
                resp.text[:300],
            )
            return ExecutionState(state="unknown")

        data = resp.json()
        if not isinstance(data, dict):
            return ExecutionState(state="unknown")
        return _parse_cloud_run_resource_state(data)

    async def wait_for_completion(
        self,
        execution_ref: str,
        timeout_seconds: float,
    ) -> None:
        if (execution_ref or "").strip().startswith("local:"):
            await self._fallback_launcher.wait_for_completion(
                execution_ref, timeout_seconds
            )


def get_default_stem_job_launcher() -> StemJobLauncher:
    """FastAPI dependency returning the environment-appropriate stem job launcher."""
    if config_service.IS_LOCAL_STEM_RUNNER:
        return LocalSubprocessStemJobLauncher()
    return CloudRunStemJobLauncher(
        allow_local_fallback=config_service.USE_LOCAL_STEM_RUNNER is None,
    )
