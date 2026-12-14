#!/bin/bash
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

if ! command -v docker >/dev/null 2>&1; then
  echo "pre-commit: skipping containerized hook (docker CLI not found; CI will enforce; run 'docker compose run --rm pre-commit run' once Docker is available)." >&2
  exit 0
fi

if [ -z "${DOCKER_HOST:-}" ]; then
  _docker_ctx="${DOCKER_CONTEXT:-}"
  if [ -z "${_docker_ctx}" ]; then
    _docker_ctx="$(docker context show 2>/dev/null || true)"
  fi
  if [ -z "${_docker_ctx}" ] || [ "${_docker_ctx}" = "default" ]; then
    if [ ! -S /var/run/docker.sock ] || [ ! -r /var/run/docker.sock ] || [ ! -w /var/run/docker.sock ]; then
      echo "pre-commit: skipping containerized hook (/var/run/docker.sock unavailable; CI will enforce; run 'docker compose run --rm pre-commit run' once Docker is available)." >&2
      exit 0
    fi
  fi
elif [[ "${DOCKER_HOST}" == unix://* ]]; then
  _docker_sock="${DOCKER_HOST#unix://}"
  if [ ! -S "${_docker_sock}" ] || [ ! -r "${_docker_sock}" ] || [ ! -w "${_docker_sock}" ]; then
    echo "pre-commit: skipping containerized hook (${_docker_sock} unavailable; CI will enforce; run 'docker compose run --rm pre-commit run' once Docker is available)." >&2
    exit 0
  fi
fi

if [ "$#" -gt 0 ]; then
  docker compose run -T --rm pre-commit run --files "$@"
else
  docker compose run -T --rm pre-commit run
fi

