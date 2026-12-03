#!/usr/bin/env bash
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

# Offline unit tests for bootstrap.sh diagnostics:
# - Firebase CLI vs gcloud multi-account alignment warnings
# - Cloud Build trigger stderr surfacing and BE_BUILD_ID / FE_BUILD_ID exports
# - Frontend Cloud Build polling (verify_frontend_build)

set -euo pipefail

SCRIPT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")" && pwd)"
REPO_ROOT="$(cd "${SCRIPT_DIR}/../.." && pwd)"
BOOTSTRAP_SCRIPT="${REPO_ROOT}/bootstrap.sh"

if [ ! -f "${BOOTSTRAP_SCRIPT}" ]; then
    echo "[FAIL] Could not find bootstrap.sh at ${BOOTSTRAP_SCRIPT}" >&2
    exit 1
fi

TEST_ROOT="$(mktemp -d /tmp/cstudio_bootstrap_diag_XXXXXX)"
export HOME="${TEST_ROOT}/home"
mkdir -p "${HOME}"
cleanup() {
    rm -rf "${TEST_ROOT}"
}
trap cleanup EXIT INT TERM

PASS_COUNT=0
FAIL_COUNT=0

pass() {
    PASS_COUNT=$((PASS_COUNT + 1))
    echo "[PASS] $1"
}

fail_test() {
    FAIL_COUNT=$((FAIL_COUNT + 1))
    echo "[FAIL] $1" >&2
    if [ -n "${2:-}" ]; then
        echo "       Output:" >&2
        echo "$2" | sed 's/^/         /' >&2
    fi
}

# Prepare a sourceable path to bootstrap.sh without modifying the original.
# If bootstrap.sh guards main() on BASH_SOURCE, source it directly.
SOURCEABLE_BOOTSTRAP="${BOOTSTRAP_SCRIPT}"
if tail -n 1 "${BOOTSTRAP_SCRIPT}" | grep -qx 'main "\$@"'; then
    SOURCEABLE_BOOTSTRAP="${TEST_ROOT}/bootstrap_sourceable.sh"
    sed '$s/^main "\$@"$/: # skipped for unit test/' "${BOOTSTRAP_SCRIPT}" > "${SOURCEABLE_BOOTSTRAP}"
fi

setup_mock_env() {
    local case_dir="$1"
    mkdir -p "${case_dir}/bin" "${case_dir}/repo"

    local real_sleep
    real_sleep="$(type -P sleep || echo /bin/sleep)"
    cat << EOF > "${case_dir}/bin/sleep"
#!/usr/bin/env bash
if [ "\${1:-}" = "0.1" ]; then
    exec "${real_sleep}" 0.05
fi
exit 0
EOF
    chmod +x "${case_dir}/bin/sleep"

    cat << 'EOF' > "${case_dir}/bin/git"
#!/usr/bin/env bash
if [[ "$*" == *"branch --show-current"* ]]; then
    echo "main"
    exit 0
fi
exit 0
EOF
    chmod +x "${case_dir}/bin/git"

    cat << 'EOF' > "${case_dir}/bin/jq"
#!/usr/bin/env bash
exit 0
EOF
    chmod +x "${case_dir}/bin/jq"

    cat << 'EOF' > "${case_dir}/bin/uv"
#!/usr/bin/env bash
exit 0
EOF
    chmod +x "${case_dir}/bin/uv"
}

write_gcloud_mock() {
    local case_dir="$1"
    local body="$2"
    printf '#!/usr/bin/env bash\n%s\n' "${body}" > "${case_dir}/bin/gcloud"
    chmod +x "${case_dir}/bin/gcloud"
}

write_firebase_mock() {
    local case_dir="$1"
    local body="$2"
    printf '#!/usr/bin/env bash\n%s\n' "${body}" > "${case_dir}/bin/firebase"
    chmod +x "${case_dir}/bin/firebase"
}

run_case() {
    local name="$1"
    local rc=0
    "$name" || rc=$?
    if [ "$rc" -ne 0 ]; then
        fail_test "${name} (unexpected exit status ${rc})"
    fi
}

# --- Test 1: Firebase account matches active gcloud account ---
test_firebase_account_match() {
    local d="${TEST_ROOT}/t1"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"config get-value account"* ]]; then
    echo "dev@example.com"
    exit 0
fi
exit 0'
    write_firebase_mock "$d" '
if [[ "$*" == *"login:list"* ]]; then
    echo "Logged in as dev@example.com"
    exit 0
fi
exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" CLOUD_SHELL="" bash -c '
            source "$1"
            check_prerequisites
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    if [ "$rc" -eq 0 ] \
        && echo "$out" | grep -qi "Firebase CLI account matches active gcloud account (dev@example.com)" \
        && ! echo "$out" | grep -qi "does not match"; then
        pass "test_firebase_account_match"
    else
        fail_test "test_firebase_account_match (rc=${rc})" "$out"
    fi
}

# --- Test 2: Firebase multi-account mismatch where gcloud account IS already logged in ---
test_firebase_account_mismatch_available() {
    local d="${TEST_ROOT}/t2"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"config get-value account"* ]]; then
    echo "Dev@Example.com"
    exit 0
fi
exit 0'
    write_firebase_mock "$d" '
if [[ "$*" == *"login:list"* ]]; then
    printf "Logged in as other@example.com\n\nOther available accounts:\n- dev@example.com\n"
    exit 0
fi
exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" CLOUD_SHELL="" bash -c '
            source "$1"
            check_prerequisites
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    if [ "$rc" -eq 0 ] \
        && echo "$out" | grep -qi "other@example.com" \
        && echo "$out" | grep -qi "does not match" \
        && echo "$out" | grep -qi "Multiple Firebase accounts detected" \
        && echo "$out" | grep -q "firebase login --reauth" \
        && echo "$out" | grep -q "firebase logout other@example.com"; then
        pass "test_firebase_account_mismatch_available"
    else
        fail_test "test_firebase_account_mismatch_available (rc=${rc})" "$out"
    fi
}

# --- Test 3: Firebase mismatch where gcloud account is NOT in firebase login:list ---
test_firebase_account_mismatch_missing() {
    local d="${TEST_ROOT}/t3"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"config get-value account"* ]]; then
    echo "dev@example.com"
    exit 0
fi
exit 0'
    write_firebase_mock "$d" '
if [[ "$*" == *"login:list"* ]]; then
    printf "\033[1mLogged in as other@example.com (active)\033[0m\n"
    exit 0
fi
exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" CLOUD_SHELL="" bash -c '
            source "$1"
            check_prerequisites
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    if [ "$rc" -eq 0 ] \
        && echo "$out" | grep -qi "other@example.com" \
        && echo "$out" | grep -qi "does not match" \
        && echo "$out" | grep -qi "Authenticate Firebase CLI as dev@example.com" \
        && echo "$out" | grep -q "firebase login --reauth"; then
        pass "test_firebase_account_mismatch_missing"
    else
        fail_test "test_firebase_account_mismatch_missing (rc=${rc})" "$out"
    fi
}

# --- Test 4: Firebase logged out on workstation vs Cloud Shell ---
test_firebase_account_logged_out() {
    local d="${TEST_ROOT}/t4"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"config get-value account"* ]]; then
    echo "dev@example.com"
    exit 0
fi
exit 0'
    write_firebase_mock "$d" '
if [[ "$*" == *"login:list"* ]]; then
    echo "No authorized accounts, run '\''firebase login'\'' to add one."
    exit 0
fi
exit 0'

    local out_ws rc_ws=0
    out_ws=$(
        PATH="${d}/bin:${PATH}" CLOUD_SHELL="" bash -c '
            source "$1"
            check_prerequisites
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc_ws=$?

    local out_cs rc_cs=0
    out_cs=$(
        PATH="${d}/bin:${PATH}" CLOUD_SHELL="true" bash -c '
            source "$1"
            check_prerequisites
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc_cs=$?

    if [ "$rc_ws" -eq 0 ] \
        && echo "$out_ws" | grep -qi "firebase login" \
        && [ "$rc_cs" -eq 0 ] \
        && echo "$out_cs" | grep -qi "Cloud Shell"; then
        pass "test_firebase_account_logged_out"
    else
        fail_test "test_firebase_account_logged_out (rc_ws=${rc_ws}, rc_cs=${rc_cs})" "WS:\n${out_ws}\nCS:\n${out_cs}"
    fi
}

# --- Test 5: Backend trigger failure surfaces stderr directly ---
test_trigger_builds_surfaces_backend_stderr() {
    local d="${TEST_ROOT}/t5"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"builds triggers run"* ]]; then
    echo "ERROR: (gcloud.builds.triggers.run) NOT_FOUND: trigger cs-dev-backend-trigger not found" >&2
    exit 1
fi
exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            REPO_ROOT="$2"
            GCP_PROJECT_ID="demo-project"
            DEPLOY_REGION="europe-west1"
            BE_SERVICE_NAME="cs-dev-backend"
            FE_SERVICE_NAME="cs-dev-frontend"
            CLI_SKIP_BUILDS="false"
            CLI_FORCE_BUILDS="true"
            trigger_builds
        ' _ "${SOURCEABLE_BOOTSTRAP}" "${d}/repo" 2>&1
    ) || rc=$?

    if [ "$rc" -ne 0 ] \
        && echo "$out" | grep -q "NOT_FOUND: trigger cs-dev-backend-trigger not found" \
        && ! echo "$out" | grep -q "Could not parse ID"; then
        pass "test_trigger_builds_surfaces_backend_stderr"
    else
        fail_test "test_trigger_builds_surfaces_backend_stderr (rc=${rc})" "$out"
    fi
}

# --- Test 6: Frontend trigger failure surfaces stderr directly ---
test_trigger_builds_surfaces_frontend_stderr() {
    local d="${TEST_ROOT}/t6"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"builds triggers run cs-dev-backend-trigger"* ]]; then
    echo "be-build-111"
    exit 0
elif [[ "$*" == *"builds triggers run cs-dev-frontend-trigger"* ]]; then
    echo "ERROR: (gcloud.builds.triggers.run) PERMISSION_DENIED: missing cloudbuild.builds.create" >&2
    exit 1
fi
exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            REPO_ROOT="$2"
            GCP_PROJECT_ID="demo-project"
            DEPLOY_REGION="europe-west1"
            BE_SERVICE_NAME="cs-dev-backend"
            FE_SERVICE_NAME="cs-dev-frontend"
            CLI_SKIP_BUILDS="false"
            CLI_FORCE_BUILDS="true"
            trigger_builds
        ' _ "${SOURCEABLE_BOOTSTRAP}" "${d}/repo" 2>&1
    ) || rc=$?

    if [ "$rc" -ne 0 ] \
        && echo "$out" | grep -q "PERMISSION_DENIED: missing cloudbuild.builds.create" \
        && ! echo "$out" | grep -q "Could not parse ID"; then
        pass "test_trigger_builds_surfaces_frontend_stderr"
    else
        fail_test "test_trigger_builds_surfaces_frontend_stderr (rc=${rc})" "$out"
    fi
}

# --- Test 7: Successful trigger_builds exports both BE_BUILD_ID and FE_BUILD_ID ---
test_trigger_builds_exports_both_ids() {
    local d="${TEST_ROOT}/t7"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"builds triggers run cs-dev-backend-trigger"* ]]; then
    echo "Created [https://cloudbuild.googleapis.com/v1/projects/demo-project/builds/be-build-111]." >&2
    echo "be-build-111"
    exit 0
elif [[ "$*" == *"builds triggers run cs-dev-frontend-trigger"* ]]; then
    echo "Created [https://cloudbuild.googleapis.com/v1/projects/demo-project/builds/fe-build-222]." >&2
    echo "fe-build-222"
    exit 0
fi
exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            REPO_ROOT="$2"
            GCP_PROJECT_ID="demo-project"
            DEPLOY_REGION="europe-west1"
            BE_SERVICE_NAME="cs-dev-backend"
            FE_SERVICE_NAME="cs-dev-frontend"
            CLI_SKIP_BUILDS="false"
            CLI_FORCE_BUILDS="true"
            trigger_builds
            env | grep -E "^(BE_BUILD_ID|FE_BUILD_ID)="
        ' _ "${SOURCEABLE_BOOTSTRAP}" "${d}/repo" 2>&1
    ) || rc=$?

    if [ "$rc" -eq 0 ] \
        && echo "$out" | grep -qx "BE_BUILD_ID=be-build-111" \
        && echo "$out" | grep -qx "FE_BUILD_ID=fe-build-222"; then
        pass "test_trigger_builds_exports_both_ids"
    else
        fail_test "test_trigger_builds_exports_both_ids (rc=${rc})" "$out"
    fi
}

# --- Test 8: Skipping builds clears both BE_BUILD_ID and FE_BUILD_ID ---
test_trigger_builds_skip_resets_both_ids() {
    local d="${TEST_ROOT}/t8"
    setup_mock_env "$d"
    write_gcloud_mock "$d" 'exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            REPO_ROOT="$2"
            BE_BUILD_ID="stale-be"
            FE_BUILD_ID="stale-fe"
            CLI_SKIP_BUILDS="true"
            CLI_FORCE_BUILDS="false"
            trigger_builds
            printf "BE=[%s] FE=[%s]\n" "${BE_BUILD_ID}" "${FE_BUILD_ID}"
        ' _ "${SOURCEABLE_BOOTSTRAP}" "${d}/repo" 2>&1
    ) || rc=$?

    if [ "$rc" -eq 0 ] && echo "$out" | grep -qx "BE=\[\] FE=\[\]"; then
        pass "test_trigger_builds_skip_resets_both_ids"
    else
        fail_test "test_trigger_builds_skip_resets_both_ids (rc=${rc})" "$out"
    fi
}

# --- Test 9: verify_frontend_build polls WORKING -> SUCCESS ---
test_verify_frontend_build_success() {
    local d="${TEST_ROOT}/t9"
    setup_mock_env "$d"
    local counter_file="${d}/poll_count"
    echo "0" > "${counter_file}"

    write_gcloud_mock "$d" "
if [[ \"\$*\" == *\"builds describe fe-build-222\"* ]]; then
    count=\$(cat \"${counter_file}\")
    count=\$((count + 1))
    echo \"\${count}\" > \"${counter_file}\"
    if [ \"\${count}\" -eq 1 ]; then
        echo \"WORKING\"
    else
        echo \"SUCCESS\"
    fi
    exit 0
fi
exit 0"
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            GCP_PROJECT_ID="demo-project"
            DEPLOY_REGION="europe-west1"
            FE_BUILD_ID="fe-build-222"
            verify_frontend_build
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    local polls
    polls=$(cat "${counter_file}")
    if [ "$rc" -eq 0 ] \
        && [ "$polls" -eq 2 ] \
        && echo "$out" | grep -qi "Frontend build.*completed successfully"; then
        pass "test_verify_frontend_build_success"
    else
        fail_test "test_verify_frontend_build_success (rc=${rc}, polls=${polls})" "$out"
    fi
}

# --- Test 10: verify_frontend_build fails cleanly with status and logUrl ---
test_verify_frontend_build_failure() {
    local d="${TEST_ROOT}/t10"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"builds describe fe-build-bad"* && "$*" == *"value(status)"* ]]; then
    echo "FAILURE"
    exit 0
elif [[ "$*" == *"builds describe fe-build-bad"* && "$*" == *"value(logUrl)"* ]]; then
    echo "https://console.cloud.google.com/cloud-build/builds;region=europe-west1/fe-build-bad?project=demo-project"
    exit 0
fi
exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            GCP_PROJECT_ID="demo-project"
            DEPLOY_REGION="europe-west1"
            FE_BUILD_ID="fe-build-bad"
            verify_frontend_build
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    if [ "$rc" -ne 0 ] \
        && echo "$out" | grep -q "FAILURE" \
        && echo "$out" | grep -q "https://console.cloud.google.com/cloud-build/builds;region=europe-west1/fe-build-bad?project=demo-project"; then
        pass "test_verify_frontend_build_failure"
    else
        fail_test "test_verify_frontend_build_failure (rc=${rc})" "$out"
    fi
}

# --- Test 11: verify_frontend_build with empty FE_BUILD_ID emits explicit skip message ---
test_verify_frontend_build_empty_skips_visibly() {
    local d="${TEST_ROOT}/t11"
    setup_mock_env "$d"
    write_gcloud_mock "$d" 'exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            GCP_PROJECT_ID="demo-project"
            DEPLOY_REGION="europe-west1"
            FE_BUILD_ID=""
            verify_frontend_build
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    if [ "$rc" -eq 0 ] && echo "$out" | grep -qi "skipping frontend build verification"; then
        pass "test_verify_frontend_build_empty_skips_visibly"
    else
        fail_test "test_verify_frontend_build_empty_skips_visibly (rc=${rc})" "$out"
    fi
}

# --- Test 12: verify_frontend_build is wired into main() steps_to_run ---
test_verify_frontend_build_wired_in_main() {
    if awk '/declare -a steps_to_run=\(/,/\)/' "${BOOTSTRAP_SCRIPT}" | grep -q '"verify_frontend_build"'; then
        pass "test_verify_frontend_build_wired_in_main"
    else
        fail_test "test_verify_frontend_build_wired_in_main" "verify_frontend_build not found in main() steps_to_run"
    fi
}

# --- Test 13: gcloud account (unset) emits clear warning without failing ---
test_firebase_account_unset_gcloud() {
    local d="${TEST_ROOT}/t13"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"config get-value account"* ]]; then
    echo "(unset)"
    exit 0
fi
exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            check_firebase_account_alignment
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    if [ "$rc" -eq 0 ] && echo "$out" | grep -qi "No active gcloud account"; then
        pass "test_firebase_account_unset_gcloud"
    else
        fail_test "test_firebase_account_unset_gcloud (rc=${rc})" "$out"
    fi
}

# --- Test 14: Trigger exit 0 with empty stdout surfaces stderr diagnostics ---
test_trigger_builds_empty_id_surfaces_stderr() {
    local d="${TEST_ROOT}/t14"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"builds triggers run"* ]]; then
    echo "WARNING: build queued without metadata.build.id" >&2
    exit 0
fi
exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            GCP_PROJECT_ID="demo-project"
            DEPLOY_REGION="europe-west1"
            run_cloud_build_trigger "Frontend" "cs-dev-frontend-trigger" "main" "FE_BUILD_ID"
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    if [ "$rc" -eq 0 ] \
        && echo "$out" | grep -q "WARNING: build queued without metadata.build.id" \
        && echo "$out" | grep -qi "no build ID was returned"; then
        pass "test_trigger_builds_empty_id_surfaces_stderr"
    else
        fail_test "test_trigger_builds_empty_id_surfaces_stderr (rc=${rc})" "$out"
    fi
}

# --- Test 15: verify_frontend_build aborts after 5 consecutive describe errors ---
test_verify_frontend_build_consecutive_describe_errors() {
    local d="${TEST_ROOT}/t15"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"builds describe fe-build-err"* ]]; then
    echo "ERROR: (gcloud.builds.describe) PERMISSION_DENIED: missing cloudbuild.builds.get" >&2
    exit 1
fi
exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            GCP_PROJECT_ID="demo-project"
            DEPLOY_REGION="europe-west1"
            FE_BUILD_ID="fe-build-err"
            verify_frontend_build
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    if [ "$rc" -ne 0 ] \
        && echo "$out" | grep -q "PERMISSION_DENIED: missing cloudbuild.builds.get" \
        && echo "$out" | grep -qi "5 consecutive attempts"; then
        pass "test_verify_frontend_build_consecutive_describe_errors"
    else
        fail_test "test_verify_frontend_build_consecutive_describe_errors (rc=${rc})" "$out"
    fi
}

# --- Test 16: Stdin ('curl | bash') invocation still executes main() ---
test_stdin_pipe_still_invokes_main() {
    local d="${TEST_ROOT}/t16"
    mkdir -p "${d}/empty_bin"
    # Provide only core external binaries needed before check_prerequisites fails on missing gcloud
    for tool in basename dirname mkdir; do
        local tool_path
        tool_path="$(type -P "$tool" || true)"
        if [ -n "$tool_path" ]; then
            ln -s "$tool_path" "${d}/empty_bin/${tool}"
        fi
    done

    local bash_bin
    bash_bin="$(type -P bash)"
    local out rc=0
    out=$(
        HOME="${d}" PATH="${d}/empty_bin" "${bash_bin}" -s < "${BOOTSTRAP_SCRIPT}" 2>&1
    ) || rc=$?

    if [ "$rc" -ne 0 ] && echo "$out" | grep -qi "gcloud CLI not found"; then
        pass "test_stdin_pipe_still_invokes_main"
    else
        fail_test "test_stdin_pipe_still_invokes_main (rc=${rc})" "$out"
    fi
}

# --- Test 17: verify_frontend_build falls back to regional console URL if logUrl is empty ---
test_verify_frontend_build_fallback_console_url() {
    local d="${TEST_ROOT}/t17"
    setup_mock_env "$d"
    write_gcloud_mock "$d" '
if [[ "$*" == *"builds describe fe-build-timeout"* && "$*" == *"value(status)"* ]]; then
    echo "TIMEOUT"
    exit 0
elif [[ "$*" == *"builds describe fe-build-timeout"* && "$*" == *"value(logUrl)"* ]]; then
    exit 0
fi
exit 0'
    write_firebase_mock "$d" 'exit 0'

    local out rc=0
    out=$(
        PATH="${d}/bin:${PATH}" bash -c '
            source "$1"
            GCP_PROJECT_ID="demo-project"
            DEPLOY_REGION="europe-west1"
            FE_BUILD_ID="fe-build-timeout"
            verify_frontend_build
        ' _ "${SOURCEABLE_BOOTSTRAP}" 2>&1
    ) || rc=$?

    if [ "$rc" -ne 0 ] \
        && echo "$out" | grep -q "TIMEOUT" \
        && echo "$out" | grep -q "https://console.cloud.google.com/cloud-build/builds;region=europe-west1/fe-build-timeout?project=demo-project"; then
        pass "test_verify_frontend_build_fallback_console_url"
    else
        fail_test "test_verify_frontend_build_fallback_console_url (rc=${rc})" "$out"
    fi
}

run_case test_firebase_account_match
run_case test_firebase_account_mismatch_available
run_case test_firebase_account_mismatch_missing
run_case test_firebase_account_logged_out
run_case test_trigger_builds_surfaces_backend_stderr
run_case test_trigger_builds_surfaces_frontend_stderr
run_case test_trigger_builds_exports_both_ids
run_case test_trigger_builds_skip_resets_both_ids
run_case test_verify_frontend_build_success
run_case test_verify_frontend_build_failure
run_case test_verify_frontend_build_empty_skips_visibly
run_case test_verify_frontend_build_wired_in_main
run_case test_firebase_account_unset_gcloud
run_case test_trigger_builds_empty_id_surfaces_stderr
run_case test_verify_frontend_build_consecutive_describe_errors
run_case test_stdin_pipe_still_invokes_main
run_case test_verify_frontend_build_fallback_console_url

echo ""
echo "Summary: ${PASS_COUNT} passed, ${FAIL_COUNT} failed"
if [ "${FAIL_COUNT}" -gt 0 ]; then
    exit 1
fi
exit 0
