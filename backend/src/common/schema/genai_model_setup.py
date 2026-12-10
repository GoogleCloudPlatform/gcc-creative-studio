# Copyright 2025 Google LLC
#
# Licensed under the Apache License, Version 2.0 (the "License");
# you may not use this file except in compliance with the License.
# You may
# obtain a copy of the License at
#
#     http://www.apache.org/licenses/LICENSE-2.0
#
# Unless required by applicable law or agreed to in writing, software
# distributed under the License is distributed on an "AS IS" BASIS,
# WITHOUT WARRANTIES OR CONDITIONS OF ANY KIND, either express or implied.
# See the License for the specific language governing permissions and
# limitations under the License.

import importlib.metadata
import logging
import threading

from google.genai import Client

from src.config.config_service import config_service
from src.common.request_context import is_agent_request

logger = logging.getLogger(__name__)


try:
    VERSION = importlib.metadata.version("creative-studio")
except importlib.metadata.PackageNotFoundError:
    VERSION = "0.1.0"


class GenAIModelSetup:
    """A base class to handle the initialization of a shared Google GenAI client.
    This uses a singleton pattern to ensure the client is only created once.
    """

    _client: Client | None = None
    _agent_client: Client | None = None
    _client_lock = threading.Lock()
    _global_client: Client | None = None
    _regional_clients: dict[tuple[str, bool], Client] = {}
    _omni_client: Client | None = None

    @classmethod
    def get_client(cls) -> Client:
        """Initializes and returns a shared GenAI client instance for Vertex AI."""
        is_agent = is_agent_request.get()
        if is_agent:
            logger.info("Agent request: using Izumi agent...")
            if cls._agent_client is None:
                with cls._client_lock:
                    if cls._agent_client is None:
                        cls._agent_client = cls._create_client(is_agent=True)
            return cls._agent_client
        else:
            logger.info("Frontend request: using with frontend...")
            if cls._client is None:
                with cls._client_lock:
                    if cls._client is None:
                        cls._client = cls._create_client(is_agent=False)
            return cls._client

    @classmethod
    def _create_client(cls, is_agent: bool) -> Client:
        try:
            config = config_service
            project_id = config.PROJECT_ID
            location = config.LOCATION
            if None in [project_id, location]:
                raise ValueError("All parameters must be set.")

            logger.info(
                f"Initializing shared GenAI client for project '{project_id}' in location '{location}' (is_agent={is_agent})",
            )

            user_agent_prefix = (
                "creative-studio/izumi" if is_agent else "creative-studio"
            )

            return Client(
                project=project_id,
                location=location,
                vertexai=config.INIT_VERTEX,
                http_options={
                    "headers": {
                        "user-agent": f"{user_agent_prefix}/{VERSION} (+https://github.com/GoogleCloudPlatform/gcc-creative-studio)"
                    }
                },
            )
        except Exception as e:
            logger.error("Failed to initialize GenAI client: %s", e)
            raise

    _omni_agent_client: Client | None = None
    _omni_client_lock = threading.Lock()

    @classmethod
    def get_global_client(cls) -> Client:
        """Initializes and returns a shared global GenAI client instance for Gemini models."""
        if cls._global_client is None:
            with cls._client_lock:
                if cls._global_client is None:
                    try:
                        config = config_service
                        project_id = config.PROJECT_ID
                        if project_id is None:
                            raise ValueError("Project ID must be set.")

                        logger.info(
                            f"Initializing shared global GenAI client for project '{project_id}' in location 'global'",
                        )

                        cls._global_client = Client(
                            vertexai=config.INIT_VERTEX,
                            project=project_id,
                            location="global",
                            http_options={
                                "headers": {
                                    "user-agent": f"creative-studio/{VERSION} (+https://github.com/GoogleCloudPlatform/gcc-creative-studio)"
                                }
                            },
                        )
                    except Exception as e:
                        logger.error(
                            "Failed to initialize global GenAI client: %s", e
                        )
                        raise
        return cls._global_client

    @classmethod
    def resolve_regional_location(cls, location: str | None = None) -> str:
        """Resolves the effective regional Vertex AI location."""
        candidate = (
            location if location is not None else config_service.LOCATION
        ) or ""
        candidate = candidate.strip()
        if candidate and candidate.lower() != "global":
            return candidate
        return "us-central1"

    @classmethod
    def get_regional_client(cls, location: str | None = None) -> Client:
        """Initializes and returns a cached regional GenAI client for regional models (e.g. Imagen, Veo, VTO)."""
        loc = cls.resolve_regional_location(location)
        is_agent = is_agent_request.get()
        cache_key = (loc, is_agent)
        cached = cls._regional_clients.get(cache_key)
        if cached is not None:
            return cached

        with cls._client_lock:
            cached = cls._regional_clients.get(cache_key)
            if cached is not None:
                return cached
            try:
                config = config_service
                project_id = config.PROJECT_ID
                if not project_id:
                    raise ValueError("Project ID must be set.")

                user_agent_prefix = (
                    "creative-studio/izumi" if is_agent else "creative-studio"
                )
                logger.info(
                    "Initializing shared regional GenAI client for project "
                    "'%s' in location '%s' (is_agent=%s)",
                    project_id,
                    loc,
                    is_agent,
                )
                client = Client(
                    vertexai=config.INIT_VERTEX,
                    project=project_id,
                    location=loc,
                    http_options={
                        "headers": {
                            "user-agent": (
                                f"{user_agent_prefix}/{VERSION} "
                                "(+https://github.com/GoogleCloudPlatform/gcc-creative-studio)"
                            )
                        }
                    },
                )
                cls._regional_clients[cache_key] = client
                return client
            except Exception as e:
                logger.error(
                    "Failed to initialize regional GenAI client: %s", e
                )
                raise

    @classmethod
    def get_omni_client(cls) -> Client:
        """Initializes and returns a shared Omni GenAI client instance for Vertex AI."""
        is_agent = is_agent_request.get()
        if is_agent:
            if cls._omni_agent_client is None:
                with cls._omni_client_lock:
                    if cls._omni_agent_client is None:
                        cls._omni_agent_client = cls._create_omni_client(
                            is_agent=True
                        )
            return cls._omni_agent_client
        else:
            if cls._omni_client is None:
                with cls._omni_client_lock:
                    if cls._omni_client is None:
                        cls._omni_client = cls._create_omni_client(
                            is_agent=False
                        )
            return cls._omni_client

    @classmethod
    def _create_omni_client(cls, is_agent: bool) -> Client:
        try:
            config = config_service
            project_id = config.PROJECT_ID
            if project_id is None:
                raise ValueError("Project ID must be set.")

            logger.info(
                f"Initializing shared Gemini Omni GenAI client for project '{project_id}' in location 'global' (is_agent={is_agent})",
            )

            user_agent_prefix = (
                "creative-studio/izumi" if is_agent else "creative-studio"
            )

            return Client(
                vertexai=True,
                project=project_id,
                location="global",
                http_options={
                    "base_url": "https://aiplatform.googleapis.com",
                    "headers": {
                        "user-agent": f"{user_agent_prefix}/{VERSION} (+https://github.com/GoogleCloudPlatform/gcc-creative-studio)"
                    },
                },
            )
        except Exception as e:
            logger.error("Failed to initialize Gemini Omni GenAI client: %s", e)
            raise

    @staticmethod
    def init() -> Client:
        """Returns the shared client instance."""
        return GenAIModelSetup.get_client()
