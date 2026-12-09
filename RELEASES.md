# Creative Studio Release Notes

## v26.12.08 - Nano Banana 3, 8K Clean Upscale, Brand Color Swatches & Read-Only Workflows

Creative Studio **v26.12.08** introduces **Nano Banana 3** as the default image generation model with native **8K Clean Upscale**, a **Brand Color Swatch Picker**, streamlined studio toolbars, and **read-only execution inspection** across **Visual Workflows**.

### Highlights

#### Image Generation & Clean Upscale
- **Nano Banana 3 Default Image Model & Studio Controls:** **Nano Banana 3** is now the default model in **Image Studio** (keeping `1K` as the default resolution and migrating saved `Nano Banana 2 Lite` sessions once automatically). Creators can generate from `1K` up to `8K` (with `8K` scoped to single-image runs), enable **Google Search** and **Image Search** grounding, tune **Thinking Level** (`Default` through `High`), choose **Output Format** (`Auto`, `PNG`, `JPEG`), toggle **Transparent Background** on PNGs, turn on **Ultra-High Reference Detail** across up to 14 reference images, and see concise top-right snackbar alerts if a generation fails.
- **Nano Banana 3 Clean Upscale (2K / 4K / 8K):** Upscale images cleanly to `2K`, `4K`, or `8K` with **Nano Banana 3** across dedicated upscaling and **Visual Workflows** Image steps, with input bounds checks and preserved EXIF orientation.
- **Preserved Label Typography in Image-to-Image Edits:** Gemini image-to-image generation now preserves visible product labels, packaging text, and logos accurately when placing reference products into new scenes.

#### Brand Guidelines & Studio Toolbars
- **Brand Color Swatch Picker:** Click the palette icon inside the shared prompt bar to browse extracted brand guideline swatches or insert exact hex colors straight into image and video prompts.
- **Streamlined Video & Prompt Toolbars:** Removes five legacy prompt-modifier menus and the legacy Rewrite trigger across studios in favor of **Enhance Prompt** and **Brand Guidelines**, and scopes cached brand guidelines strictly by workspace and signed-in user identity.

#### Media Gallery & Templates
- **Nano Banana 3 Filters, Alpha Lightbox & Template Pickers:** Filter **Media Gallery** items by **Nano Banana 3**, switch between batch outputs and inspect transparent PNGs over a checkerboard canvas in the lightbox, view NB3 generation parameters with one-click **Remix** in Asset Detail, and select **Nano Banana 3** in **Fun Templates** and **Admin Media Templates**.

#### Visual Workflows
- **Nano Banana 3 & Clean Upscale Workflow Steps:** Configure full **Nano Banana 3** generation options and native `2K`, `4K`, or `8K` **Clean Upscale** targets directly inside Workflow Image steps and starter blueprints.
- **Read-Only Execution Run View & Canvas Panning:** Opening a past workflow run locks step inputs, ports, and edits into read-only mode and alerts you if the live workflow definition changed since that run. Step card dragging now uses the card header so you can pan large graphs from anywhere else on a card.
- **Markdown Output Toggle & Sidebar Scrolling:** Switch long step inputs and outputs between rendered **Markdown** and raw **Text** with one-click copy, expand or collapse long node previews with **Show more / Show less**, and scroll smoothly through the step history sidebar.

### Fixes
- **Private Workspace Invites for New Teammates:** Workspace owners and admins can invite colleagues to Private workspaces before their first Creative Studio sign-in, with allowlist checks, disabled-user blocking, case-insensitive email indexing, and display-name backfill on first login.
- **Global & Regional Vertex AI Routing & Error Guidance:** Routes global-only Vertex models (such as Gemini image, TTS, and text models) and regional models (such as Veo and VTO) through matching regional or global clients, clamps invalid resolutions per model, cleans up legacy custom Audio Studio voice entries, and displays clear remediation hints on Vertex `404` / `403` errors.
- **Deployment & Test Reliability:** Adds Firebase CLI vs. `gcloud` account alignment checks and Cloud Build trigger diagnostics to `bootstrap.sh`, documents Cloud SQL/Cloud Run idle-cost controls in the Deployment Guide, and hardens the frontend Karma test suite.

### Admin Upgrade Steps
- **Database migrations required (2 Alembic revisions):** Back up Cloud SQL first, then run `bootstrap.sh` migrations (or the database migration job) to add the case-insensitive `users.email` lookup index (`ix_users_email_lower`) and the 8 Nano Banana 3 columns (`batch_id`, `background_mode`, `output_format`, `thinking_level`, `ultra_high_reference_detail`, `image_search`, `url_context`, `has_alpha`) plus the updated `unified_gallery_view` (`b3d9f7e2a1c6` and `d4f9a2b7c1e3`).
- **Infrastructure & Bootstrap:** No Terraform infrastructure changes are required. Teams running `bootstrap.sh` automatically receive the updated Firebase account check, Cloud Build diagnostics, and frontend build status polling.

## v26.12.03 - Personal Workspaces, Revision Stacks, Cross-Modal Lineage, Workbench Projects & Multimodal Lyria 3 Audio (2026-12-03)

Creative Studio **v26.12.03** ships a major creative-workflow and enterprise-governance milestone across **Workspaces**, **Media Gallery**, **Visual Workflows**, **Audio Studio**, and **Izumi Workbench**, alongside **Gemini 4** text models and comprehensive security hardening.

### Highlights

#### Personal Workspaces, Role Parity & Cross-Workspace Promotions
Every user now gets a dedicated **My Workspace** for private experimentation. When you generate from a shared workspace context, drafts route cleanly to **My Workspace** first so teams can review and polish iterations before using **Promote to Workspace** to publish finished assets into shared campaign workspaces with full lineage fold-back and consistent Viewer, Editor, and Owner permissions.

#### Revision Stacks & Revision History Strip
Iterative edits now stack neatly together in the **Media Gallery** instead of cluttering the grid. Open any stacked asset to browse and compare every version directly from the **Revision History Strip**.

#### Unified Cross-Modal Item Lineage & Iteration History
Open any image, video, or audio item in **Media Gallery** to trace its complete creative lineage across modalities, from original reference inputs through edits, upscales, and downstream video or audio derivations.

#### Redesigned Audio Studio: Multimodal Lyria 3, Decoded Waveforms & Lyrics Parser
**Audio Studio** introduces a streamlined dark prompt bar built around **Lyria 3** multimodal music generation, iterative audio references, musical profiles, a structured lyrics parser, and **decoded interactive audio waveforms** in the gallery, with one-click switching to **Chirp** and **Gemini 3.1 Flash TTS** for voiceovers.

#### Workbench Projects & Read-Only Viewer Mode
Save and organize related Izumi agent chats, storyboards, and timeline cuts into reusable **Workbench Projects** using the new **Projects** switcher inside Izumi Workbench. Workspace viewers can inspect shared projects safely in read-only mode without accidental edits.

#### Media Gallery Folder Inputs & Smoother Visual Workflows
Attach any Media Gallery folder directly inside **Workflow Parameters** (`Type: Folder`) and wire it into **Loop** or generation nodes to process entire campaign folders in one workflow run. Large workflow graphs also drag smoothly in Safari with zero canvas lag.

#### Admin System Version Check & Update Banner
Global administrators now see the live deployed Creative Studio version inside the **Admin Console**, along with a **Check now** button and automatic update banner whenever a newer release ships on [Creative Studio on GitHub](https://github.com/GoogleCloudPlatform/gcc-creative-studio).

### Models, Performance & Security Improvements

- **Gemini 4 Argon & Hydrogen Upgrade:** Replaces retired Gemini 2.5 text models with **Gemini 4 Argon** and **Gemini 4 Hydrogen** across prompt rewriting, workflows, and asset metadata. **Brand Guidelines** now apply reliably even when **Enhance Prompt** is toggled off, and Gemini image selection automatically skips intermediate thought image parts.
- **Faster Media Gallery & Fresh SPA Loads:** Database search pushdown and 6-hour signed preview caching speed up gallery browsing, while disabled stale HTML caching ensures users always load the newest release immediately after deploy.
- **Silent Session Renewal & End-to-End Security Hardening:** Expiring Google sign-in tokens refresh quietly in the background during long sessions; expired tokens, disabled accounts, and temporary identity cert outages return clear `401` / `403` / `503` responses; streamed chunks and auth tokens are redacted before logging; strict workspace, bucket, and filename containment is enforced across Upscale, Workflows, Brand Guidelines, Source Assets, and Agent sessions; and backend/frontend dependency security updates are included.

### Admin Upgrade Steps

- **Database migrations required (6 Alembic files / 5 schema revisions + merge head):** Back up Cloud SQL, then run the database migration job via `bootstrap.sh` to apply the new schemas for Personal Workspaces, Revision Stacks & Promotions, Cross-Modal Item Lineage, Workbench Projects & Agent Sessions, and Gallery Performance Indexes.
- **Infrastructure:** No Terraform infrastructure changes are required for this release.

## v0.1.0 (Initial Release) - May 8, 2025

### Features

First major release

➡️ 🚀

### Fixes

### Dependencies
