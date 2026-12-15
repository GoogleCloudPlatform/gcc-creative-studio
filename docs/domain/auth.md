# Auth & Session Invariants

Source files:
- `backend/src/auth/auth_guard.py`
- `backend/src/config/config_service.py`
- `backend/src/projects/project_controller.py`
- `backend/src/projects/project_service.py`
- `backend/src/agents/agent_service.py`
- `frontend/src/app/common/services/auth.service.ts`
- `frontend/src/app/auth.interceptor.ts`

## Token Verification & Outage Semantics

- **Header precedence & agent context (`get_current_user`):**
  - Checks `X-User-Authorization` first; when present, sets `is_agent_request.set(True)` and strips any `Bearer ` prefix. Otherwise resets `is_agent_request.set(False)` and reads the `Authorization: Bearer` token via `oauth2_scheme`.
  - Missing tokens immediately fail with `HTTP 401` (`Missing authentication token.`).
- **Token verification paths & outage semantics:**
  - **`ya29.` OAuth access tokens:** Verified synchronously (offloaded via `asyncio.to_thread`) against `https://oauth2.googleapis.com/tokeninfo` using `requests.get(..., params={"access_token": token}, timeout=10)` (never f-string query concatenation). After verifying the response JSON is a `dict` containing `email`, `get_current_user` enforces OAuth client/audience binding against an allowlist built from `config_service.GOOGLE_TOKEN_AUDIENCE` (when non-empty) plus optional comma-separated `GOOGLE_ACCESS_TOKEN_ALLOWED_AUDIENCES` (loaded via `ConfigService` and env); if the allowlist is empty or neither `aud` nor `azp` is a string in the allowlist, auth fails closed with `HTTP 401` (`Invalid Google access token.`). Deployments where Agent Engine / Gemini Enterprise issues `ya29.` tokens from an OAuth client ID different from `GOOGLE_TOKEN_AUDIENCE` must configure `GOOGLE_ACCESS_TOKEN_ALLOWED_AUDIENCES` in the Cloud Run environment. Client rejection (`4xx`, non-dict JSON, or missing `email`) raises `HTTP 401`, whereas upstream outages (`requests.RequestException`, `5xx`, or `429`) fail closed with `HTTP 503` (`Failed to contact Google authentication server.`) — authentication never falls back open and transient outages do not log users out.
  - **`ENVIRONMENT == "local"`:** Verifies via `firebase_admin.auth.verify_id_token`, falling back to `google.oauth2.id_token.verify_oauth2_token` (with `GOOGLE_TOKEN_AUDIENCE`). Preserves Firebase `ExpiredIdTokenError` / `CertificateFetchError` semantics over fallback errors.
  - **Non-local environments:** Verifies Google Identity Platform OIDC ID tokens directly via `google.oauth2.id_token.verify_oauth2_token` with `audience=config_service.GOOGLE_TOKEN_AUDIENCE`.
  - Expired/invalid ID tokens (`ExpiredIdTokenError`, `ValueError`, `GoogleAuthError`, `FirebaseError`) map to `HTTP 401` (`"Authentication token has expired."` vs `"Invalid authentication token."`), while Google cert/transport failures (`CertificateFetchError`, `TransportError`) map to `HTTP 503`. Log sanitization redacts JWT/base64 token segments while retaining diagnostic failure reasons.
- **Identity, allowlists, and JIT provisioning:**
  - Verified tokens lacking an `email` claim fail with `HTTP 403`.
  - If `ALLOWED_EMAILS` or `ALLOWED_ORGS` (`hd` claim) is configured and neither matches, `get_current_user` logs a `WARNING` and raises `HTTP 401`.
  - Valid first-time users are provisioned Just-In-Time via `user_service.create_user_if_not_exists(email=email, name=name, picture=picture)` (missing returned profile raises `HTTP 500`).
- **Post-auth hook boundaries:**
  - `_run_post_auth_hooks` runs **only** for direct user ID tokens — it is explicitly skipped when `X-User-Authorization` is set (`user_auth_header`) or when `token.startswith("ya29.")`.
  - Hook exceptions log warnings and do not fail authentication. Test hooks are cleared before and after each test via `clear_post_auth_hooks()`.

## Storyboard Media & Asset Reference Authorization

- **Reference validation before mutation (`ProjectService.create_storyboard` / `update_storyboard`):**
  - `update_storyboard` parses/validates `SceneDTO` instances **before** authorization, rejecting boolean scene references (`True`/`False`) with `HTTP 422` before Pydantic coercion and verifying all referenced media item IDs (`bg_music_asset_id` as integer ID plus `SceneDTO` `first_frame_media_item_id`, `video_media_item_id`, `voiceover_media_item_id`) and source asset IDs (`*_source_asset_id`) via `ensure_can_reference_inputs(...)` **before** any database mutation (requiring a non-null `user`). `create_storyboard` validates `bg_music_asset_id` (as integer ID) and any `scenes` payload references (rejecting booleans with `HTTP 422` alongside strict numeric parsing) prior to creation.
- **Presigning authorization (`ProjectService._enrich_storyboard`):**
  - `project_controller.get_storyboard` and `update_storyboard`, `list_storyboards_for_user`, and `AgentService` (`get_session_detail`, `_load_authorized_storyboard`) all pass `user=current_user`.
  - Before signing `media_item.gcs_uris[0]`, `_enrich_storyboard` verifies `media_item` is not soft-deleted and verifies read access to `media_item.workspace_id`: when `user` is provided, via `workspace_auth.authorize(workspace_id=media_item.workspace_id, user=user)` (catching `HTTPException` and clearing `scene.first_frame_generated_url = None` if unauthorized); when `user is None`, failing closed unless `storyboard.project_id` resolves a project whose `workspace_id == media_item.workspace_id`.

## Browser Session & Renewal

- **Client persistence & proactive renewal (`AuthSessionStore` / `GisClientAdapter`):**
  - Stores `{token, expiry}` in `localStorage['firebase_session']` and the synced `UserModel` in `USER_DETAILS`. Keeps an expired session at boot so reload or sleep recovery attempts silent GIS renewal (`auto_select`, 5-minute buffer + 0-30 s jitter, `RENEW_RETRY_MS = 60 s` cooldown, `focus`/`visibilitychange`/`online` wake triggers) before redirecting to `/login`.
  - Pure JWT clock-skew (`iat`), symmetric `sub`/`email` identity checks, `returnUrl` sanitization, `AuthRenewalError` (non-enumerable `rejectedToken`), and `markSessionHandled` live in `auth-token.utils.ts`; GIS SDK interfaces live in `gis.types.ts`.
  - `GisClientAdapter` enforces interactive `use_fedcm_for_button: true` fallback (`GisPromptSuppressedError`) and cancels stale prompts via `abortActivePrompt()`.
- **Cross-tab safety, single-flight renewal & sign-out paths (`AuthService`):**
  - Interactive sign-in validates the candidate token against `GET /users/me` (`Authorization: Bearer <token>`) **before** writing `firebase_session` or `USER_DETAILS`, so rejected logins (401/403) never disturb an active session in another tab.
  - Silent renewal is single-flight per tab (`shareReplay`) and cross-tab (`navigator.locks` + storage re-check), syncs `/users/me` asynchronously, and handles cross-tab `storage` account switches without serving stale tokens.
  - **Request retry & error handling (`AuthInterceptor` / `AgentChatService`):** Perform at most one `401` renew-and-retry (skipping org-unauthorized `401`s) and brand terminal renewal errors via `markSessionHandled` so duplicate error toasts never stack.
  - **Two sign-out paths:** Manual `logout()` disables GIS auto-select; automatic `onSessionRenewalFailed()` -> `expireSession()` preserves silent sign-in and deep-link `?returnUrl=...`. Neither clears server-side queued workflows.
