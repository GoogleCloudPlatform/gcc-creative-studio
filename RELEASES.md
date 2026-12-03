# Creative Studio Release Notes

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
