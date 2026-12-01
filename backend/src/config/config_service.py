# Copyright 2025 Google LLC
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

from typing import Any

import google.auth
from google.auth.exceptions import DefaultCredentialsError
from pydantic import Field, computed_field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from src.version import DEFAULT_GITHUB_RELEASE_REPO


class ConfigService(BaseSettings):
    """Manages application configuration using Pydantic.
    It automatically reads from environment variables, provides type safety,
    and fails fast if critical settings are missing.
    """

    # This tells Pydantic to look for a .env file for local development.
    # In production (e.g., Cloud Run), where this file doesn't exist,
    # Pydantic will automatically and correctly fall back to using
    # system environment variables.
    # The path is relative to this file's location (src/config/).
    model_config = SettingsConfigDict(
        case_sensitive=True,
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- Core Project Settings ---
    PROJECT_ID: str = ""
    REGION: str = "us-central1"
    LOCATION: str = "global"
    ENVIRONMENT: str = "development"
    FRONTEND_URL: str = "http://localhost:4200"
    BACKEND_URL: str = "http://localhost:8080"
    IZUMI_AGENT_URL: str = "http://izumi-agent:8080"
    LOG_LEVEL: str = "INFO"
    INIT_VERTEX: bool = True
    GITHUB_RELEASE_REPO: str = DEFAULT_GITHUB_RELEASE_REPO
    GITHUB_TOKEN: str = ""

    # --- Google Identity ---
    GOOGLE_TOKEN_AUDIENCE: str = ""
    ALLOWED_ORGS_STR: str = Field(
        default="", alias="IDENTITY_PLATFORM_ALLOWED_ORGS"
    )
    ALLOWED_EMAILS_STR: str = Field(default="", alias="ALLOWED_EMAILS")

    # --- Storage ---
    # The defaults will be set in the validator below to prevent recursion.
    GENMEDIA_BUCKET: str = ""

    # --- Gemini ---
    GEMINI_MODEL_ID: str = "gemini-4-argon"
    GEMINI_AUDIO_ANALYSIS_MODEL_ID: str = "gemini-4-argon"
    GEMINI_AUDIO_REWRITER_MODEL_ID: str = "gemini-3.1-pro-preview"

    # --- Database Configuration ---
    INSTANCE_CONNECTION_NAME: str = ""
    DB_USER: str = "postgres"
    DB_PASS: str = "password"
    DB_NAME: str = "creative_studio"
    USE_CLOUD_SQL_AUTH_PROXY: bool = False
    DB_HOST: str = "localhost"
    DB_PORT: str = "5432"

    # --- Veo ---
    VEO_MODEL_ID: str = "veo-3.1-generate-001"

    # --- VTO ---
    VTO_MODEL_ID: str = "virtual-try-on-001"

    # --- Lyria ---
    LYRIA_MODEL_VERSION: str = "lyria-002"
    LYRIA_PROJECT_ID: str = ""

    # --- Audio Stems (ONNX CPU / Cloud Run Job) ---
    AUDIO_STEM_MODEL_URL: str = (
        "https://huggingface.co/StemSplitio/htdemucs-6s-onnx/resolve/"
        "49df9b6989cf2150840ea65b0bef77a2e471b678/"
        "htdemucs_6s_fp16weights.onnx"
    )
    AUDIO_STEM_MODEL_SHA256: str = (
        "7ce55792e2231c93fbf92de95f5fd5b3a5e6c89f7db690dfd693e8f1dce56869"
    )
    AUDIO_STEM_MODEL_CACHE_DIR: str = "/tmp/creative_studio_models"
    AUDIO_STEM_ORT_THREADS: int = Field(default=2, ge=1)
    AUDIO_STEM_JOB_NAME: str = "creative-studio-stems-job"
    AUDIO_STEM_JOB_REGION: str = ""
    # Run stem separation via a local background OS subprocess (`python -m
    # src.audios.stem_job_runner`) instead of triggering a Cloud Run Job.
    # Leave unset to derive from ENVIRONMENT ("local" => subprocess; non-local =>
    # Cloud Run Job with automatic subprocess fallback if the job is absent).
    USE_LOCAL_STEM_RUNNER: bool | None = None

    @property
    def IS_LOCAL_STEM_RUNNER(self) -> bool:
        """True when stem jobs should run strictly via a local OS subprocess."""
        if self.USE_LOCAL_STEM_RUNNER is not None:
            return self.USE_LOCAL_STEM_RUNNER
        if self.ENVIRONMENT.strip().lower() == "local":
            return True
        return not bool(self.AUDIO_STEM_JOB_NAME.strip())

    # --- Imagen ---
    MODEL_IMAGEN_PRODUCT_RECONTEXT: str = (
        "imagen-product-recontext-preview-06-30"
    )
    IMAGEN_GENERATED_SUBFOLDER: str = "generated_images"
    IMAGEN_EDITED_SUBFOLDER: str = "edited_images"
    IMAGEN_RECONTEXT_SUBFOLDER: str = "recontext_images"

    # --- Email Service ---
    SENDER_EMAIL: str = (
        ""  # The email address to send from (e.g., no-reply@your-domain.com)
    )
    ADMIN_USER_EMAIL: str = "system"

    # --- Agent Auth ---
    AGENT_ENGINE_RESOURCE_NAME: str = ""
    AGENT_LOCATION: str = "us-central1"
    AGENT_ENGINE_USER_AUTH_TOKEN_KEY: str = "user_auth_token"
    # Talk to a local Izumi (ADK api_server) container at IZUMI_AGENT_URL
    # instead of Vertex AI Agent Engine. Leave unset to derive it from
    # ENVIRONMENT ("local" => local container); set explicitly to force it.
    USE_LOCAL_IZUMI_AGENT: bool | None = None

    @property
    def IS_LOCAL_IZUMI_AGENT(self) -> bool:
        """True when the agent chat should target the local Izumi container."""
        if self.USE_LOCAL_IZUMI_AGENT is not None:
            return self.USE_LOCAL_IZUMI_AGENT
        return self.ENVIRONMENT.strip().lower() == "local"

    # --- Workflows ---
    WORKFLOWS_LOCATION: str = "us-central1"
    WORKFLOWS_EXECUTOR_URL: str = (
        "http://localhost:8080"  # This service could be deployed alone in the future
    )
    BACKEND_SERVICE_ACCOUNT_EMAIL: str = ""

    # --- Workflow queue, retries and checkpoints ---
    # Global cap of concurrently RUNNING runs (no per-user cap).
    MAX_RUNNING_WORKFLOWS: int = Field(default=8, ge=1)
    # Failure-driven L3 re-queues per step (continuations excluded).
    WORKFLOW_MAX_STEP_ATTEMPTS: int = Field(default=5, ge=1)
    # Wall time of one step across in-progress continuations.
    WORKFLOW_MAX_STEP_DURATION_SECONDS: int = Field(default=1800, ge=1)
    # Failure-driven GCP executions per run.
    WORKFLOW_MAX_RUN_EXECUTIONS: int = Field(default=10, ge=1)
    # Run age cap, excluding the time spent waiting for a session.
    WORKFLOW_MAX_RUN_AGE_HOURS: int = Field(default=24, ge=1)
    WORKFLOW_MAX_SESSION_WAIT_DAYS: int = Field(default=7, ge=1)
    # L3 backoff (exponential with jitter, capped).
    WORKFLOW_RETRY_BASE_SECONDS: int = Field(default=30, ge=1)
    WORKFLOW_RETRY_MAX_SECONDS: int = Field(default=900, ge=1)
    # YAML http.post timeout; equals the Cloud Run request limit.
    WORKFLOW_STEP_HTTP_TIMEOUT_SECONDS: int = Field(default=300, ge=1)
    # Executor poll budget per request; STEP_IN_PROGRESS once exceeded.
    WORKFLOW_GEN_POLL_TIMEOUT_SECONDS: int = Field(default=270, ge=1)
    WORKFLOW_DISPATCH_TICK_MIN_INTERVAL_SECONDS: int = Field(default=10, ge=0)
    # Fernet key (or comma-separated MultiFernet keys) for short-lived token storage.
    WORKFLOW_TOKEN_ENCRYPTION_KEY: str = ""

    @model_validator(mode="before")
    @classmethod
    def get_default_project_id(cls, values: Any) -> Any:
        """Sets the default PROJECT_ID from ADC if not provided in the environment."""
        if not values.get("PROJECT_ID"):
            try:
                _, project_id = google.auth.default()
                if project_id:
                    values["PROJECT_ID"] = project_id
            except DefaultCredentialsError:
                pass  # Fail gracefully, let required fields catch this if needed.
        return values

    @field_validator("ENVIRONMENT", mode="before")
    @classmethod
    def default_environment_if_empty(cls, v: Any) -> Any:
        """Sets ENVIRONMENT to default 'development' if empty or whitespace."""
        if v is None or not str(v).strip():
            return "development"
        return str(v).strip()

    # <<< FIX 2: New validator to handle dependent default values >>>
    @model_validator(mode="after")
    def set_dependent_defaults(self) -> "ConfigService":
        """Sets default values for fields that depend on other fields (like PROJECT_ID),
        after the initial values have been loaded and validated.
        """
        if not self.PROJECT_ID:
            raise ValueError(
                "PROJECT_ID could not be determined. Please set it via environment variable.",
            )

        # If these fields were not set by environment variables, set their default now.
        if not self.GENMEDIA_BUCKET:
            self.GENMEDIA_BUCKET = f"{self.PROJECT_ID}-assets"
        if not self.AUDIO_STEM_JOB_REGION:
            self.AUDIO_STEM_JOB_REGION = self.REGION or "us-central1"

        return self

    # This computed field cleanly separates the raw string from the processed set.
    @computed_field
    @property
    def ALLOWED_ORGS(self) -> set[str]:
        return set(
            org.strip()
            for org in self.ALLOWED_ORGS_STR.split(",")
            if org.strip()
        )

    @computed_field
    @property
    def ALLOWED_EMAILS(self) -> set[str]:
        return set(
            email.strip()
            for email in self.ALLOWED_EMAILS_STR.split(",")
            if email.strip()
        )

    @computed_field
    @property
    def VIDEO_BUCKET(self) -> str:
        return f"{self.GENMEDIA_BUCKET}/videos"

    @computed_field
    @property
    def IMAGE_BUCKET(self) -> str:
        return f"{self.GENMEDIA_BUCKET}/images"


# Create a single, cached instance of the settings to be used throughout the app.
config_service = ConfigService()
