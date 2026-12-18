# ⚡ Workflows Module

Welcome to the **Workflows** module! A workflow lets you chain multiple AI generation steps together into a reusable, automated pipeline.

---

## 1. How a Workflow Works

A workflow is a chain of connected **Steps** (nodes). Each step can use outputs from previous steps as its inputs.

```text
[ User Input ] ───► [ Text ] ────► [ Image ] ────► [ Video ]
   (prompt)      (script/idea)   (keyframe img)  (final video)
```

### Lifecycle of a Run
When you click **Run**, your workflow doesn't just fire blindly—it goes through a **Fair Queue**:

```text
[ QUEUED ] ──► [ RUNNING ] ──► [ COMPLETED ]
                    │
                    ├──► (Transient error) ──► [ STEP_FAILED (Auto-Retrying) ] ──┐
                    │                                                            ▼
                    └──► (Needs user fix)  ──► [ NEEDS_ATTENTION (Paused) ] ──► Resume!
```

1. **Build:** Add steps (`user_input`, `generate_text`, `image`, `crop_image`, `generate_video`, `generate_audio`, `loop`) and link their inputs/outputs in the **Workflow Editor**. A brand-new workflow must be **saved once** before **Run** is enabled (the button shows a "Save the workflow before running it" tooltip until then); after that, Run auto-saves any pending edits before starting.
2. **Queue (`QUEUED`):** Submitted runs enter a fair round-robin queue across users so no single user hogs capacity.
3. **Execute (`RUNNING`):** Steps run in order. The UI polls run progress and updates each step's state live.
4. **Finish (`COMPLETED`):** All generated media and text outputs are saved and viewable in **Execution History**.

### Text

#### Google Search

The Text step has a **"Google search"** checkbox (persisted as `settings.google_search`).

- **What it does:** when checked, the step's Gemini call enables the Google Search grounding tool, so the model can answer with up-to-date web information. The output is still only `generated_text` (no citations or grounding metadata).
- **Off by default:** new steps, predefined templates and older workflows without the key all behave exactly as before (`google_search: false`).
- **Data egress:** when enabled, the model may send queries derived from your prompt to public Google Search. Avoid enabling it for prompts containing PII or secrets.
- **Cost & latency:** grounded requests are billed separately by Vertex AI and add some latency to each call (the normal step timeout still applies).
- **Restricted environments:** grounding may be unavailable under VPC Service Controls or data-residency restrictions; the step then fails like any other generation error.

---

## 2. How Step Retry & Resume Works

AI generation (especially video and image) can take time or hit temporary hiccups. Workflows use a **3-Layer Safety Net** so **completed steps are never lost or re-billed**:

```text
Step 1: Text (✅ Saved) ──► Step 2: Image (✅ Saved) ──► Step 3: Video (❌ Safety Block)
                                                               │
                                                   Run pauses in NEEDS_ATTENTION
                                                               │
                                                User edits prompt & clicks "Resume"
                                                               │
Step 1: (⏭️ Skipped)    ──► Step 2: (⏭️ Skipped)     ──► Step 3: Video (🔄 Runs & ✅ Completes!)
```

### The 3 Layers
* **Layer 1 – Instant Retry (In-Process):** Quick network blips or momentary rate limits are retried automatically in a few seconds.
* **Layer 2 – Step Polling & Auto-Retry:** Long-running steps (like Veo video generation) save their in-flight `job_id`. If a step takes longer than a single HTTP window (~270s) or hits a temporary outage, the orchestrator automatically retries the step and **re-attaches to the existing `job_id`** instead of starting a new generation.
* **Layer 3 – Checkpoint & Manual Resume (`NEEDS_ATTENTION`):**
  * Every time a step finishes, its output is **checkpointed**.
  * If a step fails with something only you can fix (e.g., `SAFETY_BLOCK`, `INVALID_INPUT`, or exhausted quota/retries), the run pauses in **`NEEDS_ATTENTION`**.
  * Open the run in **Execution History**, adjust the input in the **Resume** form, and click **Resume**. Already-completed steps are skipped automatically!

---

## 3. How Batch Execution Works

Need to run the same workflow 50 times with different prompts or parameters? **Batch Execution** lets you do it in one upload via a `.csv` file.

```text
   📄 inputs.csv
┌────────────────────────┐
│ Row 1: "Red sneaker"   │ ──► Run #101 [ QUEUED ] ──► [ RUNNING ] ──► [ COMPLETED ]
│ Row 2: "Blue jacket"   │ ──► Run #102 [ QUEUED ] ──► [ RUNNING ] ──► [ COMPLETED ]
│ Row 3: "Gold watch"    │ ──► Run #103 [ QUEUED ] ──► [ NEEDS_ATTENTION ] (Resume anytime)
└────────────────────────┘
```

### Step-by-Step
1. **Prepare a CSV:** Create a `.csv` file where the column headers match your workflow's **User Input** field names (e.g., `prompt`, `brand_name` — case and spaces are normalized automatically).
2. **Upload & Preview:** Open **Execution History → Batch Execute** and select your CSV. The modal validates that all required inputs are present and previews the first 5 rows.
3. **Submit Batch:** Clicking **Run Batch** creates a separate **Workflow Run** for each row (`POST /workflows/{id}/batch-execute`).
4. **Fair Dispatch & Independent Tracking:**
   * All rows are queued at once and dispatched smoothly as capacity opens up.
   * Each row runs independently—if Row 3 hits a safety block (`NEEDS_ATTENTION`), Rows 1 and 2 still finish normally, and you can resume Row 3 on its own.

### Single workflows vs. Batches (Execution History)
A toggle above the filters switches the run list between two views (the choice is kept in the URL, so refresh, the browser Back button and shared links work):
* **Single workflows** (default, `?view` absent): today's run list, minus every run launched from a batch (`GET /workflows/{id}/runs?mode=single`). Runs created before batch tracking shipped have no batch link and stay here.
* **Batches** (`?view=batches`): one row per batch with its run count, per-status counts and submit time (`GET /workflows/{id}/batches`). Only runs that actually queued count: rows rejected at submit time never become runs, so a batch whose rows all failed is not listed.
* **Opening a batch** (`?view=batches&batch=<id>`): shows the normal run list, with the same status filter, limited to that batch (`GET /workflows/{id}/runs?batch_id=<id>`), under a header with **Back to batches** and the batch info (`GET /workflows/{id}/batches/{batch_id}`). Live polling is scoped to the view on screen.

Every run queued by one `batch-execute` request shares a `batch_id` (returned as `batchId` in the batch response); single runs keep it empty. Batch lists use the same scoping as the run list: only the caller's runs in the requested workspace.

### Folder Columns
A **Folder** parameter column holds a Media Gallery folder **path** of the active workspace, e.g. `Campaign / Shoes`.
* **Preview:** each folder cell shows ✅ with the full path, or ⚠️ when it can't be resolved. Click any folder cell to pick a folder instead. Rows with a ⚠️ are always listed (even past the first 5, with their `#` row number), and **Run Batch** stays disabled until every folder cell is ✅.
* **Sent as ids:** the batch request carries each folder as a numeric id, never the path.
* **Backend re-check:** every row is checked again before it is queued. The user must have access to the workspace (`Workspace not found or not accessible.`), and the folder must exist, not deleted, in that workspace (`Folder not found for '<param>'.`, the same message for a missing, deleted or foreign folder). A failing row is not queued: no run is created for it, and the batch response returns it with `status: "FAILED"` and the error message. The other rows still run. A folder column left out of the CSV is not checked; an empty value fails the row.

---

## 4. How Multi-User Execution Works (Round-Robin Fair Queue)

To prevent one user's huge batch from blocking everyone else, the system uses a **Global Cap** (`MAX_RUNNING_WORKFLOWS`, default `20`) paired with **Round-Robin Scheduling across users**.

```text
👤 Alice (Batch of 50):  [ A1 ] [ A2 ] [ A3 ] [ A4 ] ...
👤 Bob   (Single run):   [ B1 ]
👤 Carol (Batch of 3):   [ C1 ] [ C2 ] [ C3 ]
                            │
                            ▼  (Round-Robin Dispatcher)
🚀 Execution Slots:      [ A1 ] ──► [ B1 ] ──► [ C1 ] ──► [ A2 ] ──► [ C2 ] ──► [ A3 ] ...
```

### How It stays Fair & Fast
* **Turn-Taking Across Users:** Whenever execution slots open up, the dispatcher picks **1 oldest queued run from each waiting user in turns** (starting with the user who was dispatched least recently).
* **No Head-of-Line Blocking:** If Alice queues 50 runs and Bob submits 1 run a second later, Bob doesn't wait behind all 50 of Alice's runs—Bob gets the very next turn!
* **No Idle Capacity (No Per-User Cap):** If Alice is the *only* active user, she can use all `20` concurrent slots at once. As soon as Bob or Carol submits a run, the next freed slots automatically rotate to them.

---

## 5. How the Loop Node Works

Need to run the same steps for every image in a folder or every word in a list? The **Loop** node repeats its body once per item—inside a single run.

```text
[ Loop ] ──current_item──► [ Text ] ──► [ Image ]
    ▲       (1 per iteration)               │
    └──────────── loop_ending ◄─────────────┘
```

### Step-by-Step
1. **Pick a Source (`mode`):**
   * **Media Gallery Folder (`folder`):** Choose a folder and an `item_type` (`image`, `video`, `audio`). Each matching item (generated or uploaded) becomes one iteration, oldest first. The folder is an **input** (`inputs.folder`), required in this mode only.
     * **Fixed:** the folder select shows the current folder (full path on hover) plus a **Choose folder…** action. It opens the Media Gallery in folder mode, previewing items of the selected `item_type`. Browse to a folder and click **Use this folder** (the root "All Media" can't be selected).
     * **Linked:** wire it to a **Folder** parameter of the User Input step (port type `FLD`, which only connects to other `FLD` ports); the folder is then chosen in the run dialog. Leaving folder mode clears a linked folder (a Fixed one is kept).
   * **Text Input (`text_input`):** Provide comma-separated text (`"cat, dog, bird"`), fixed or linked from an upstream text output. Each trimmed value becomes one iteration.
2. **Wire the Body:** Connect `current_item` to the first body step. Connect the last body step's **Loop Ending** port back to the Loop's `loop_ending` input.
   * The **Loop Ending** output port only appears on steps inside a Loop body (downstream of the Loop). A step outside any body keeps showing it only while its Loop Ending is still wired, so the stale wire can be removed.
   * `current_item` is a **single value**, like the media step outputs: a generated media item ID (`101`) or an uploaded asset reference (`{"sourceAssetId": 7, "previewUrl": ""}`) in folder mode, a string in text mode. The Loop's `items` output lists them (e.g. `[101, {"sourceAssetId": 7, "previewUrl": ""}, 103]`).
   * Wired directly to an input, the body step receives the item itself (`"input_images": 101`); wired as one entry of a multi-media input list, it receives a list (`"input_images": [101]`).
3. **Run:** Items are resolved once and snapshotted, so retries/resumes always loop over the same items. Each iteration is checkpointed independently—resuming skips completed iterations.

### Rules & Limits
* **Max 100 loops (`MAX_LOOP_ITEMS`):** Extra items are dropped (not failed); the sidebar shows `"Found X items, only the first 100 will be processed"`.
* **Empty source:** 0 items → loop body is skipped, the run does **not** fail.
* **Missing folder:** In the editor, a saved folder that no longer exists (or isn't accessible) shows as `Folder #<id>` with a warning icon; the id is kept until you choose another folder. At run time it pauses the run in `NEEDS_ATTENTION`.
* **No post-loop steps & no nested loops:** The loop-ending step terminates its branch, and a Loop cannot live inside another Loop's body.

---

## 6. How Step History Works (`history`)

Every step in a run (loop or not) exposes its data through a single **`history`** array—one entry per completed iteration.

```json
{
  "step_id": "gen_image",
  "state": "STATE_IN_PROGRESS",
  "total_iterations": 3,
  "history": [
    { "step_inputs": { "input_images": [101] }, "step_outputs": { "generated_image": [501] } },
    { "step_inputs": { "input_images": [102] }, "step_outputs": { "generated_image": [502] } }
  ]
}
```

* **Single Source of Truth:** `step_inputs` / `step_outputs` live **only** inside `history[]` (no top-level fields). Regular steps have 1 entry; not-yet-completed steps have `history: []`.
* **Progress:** Loop and loop-body steps include `total_iterations`, so the UI can show `2 / 3`.
* **History Sidebar:** Clicking a step opens a sidebar. With more than 1 entry, a left column lists `Iteration 1`, `Iteration 2`, ...; the right column shows collapsible **Inputs** (collapsed) and **Outputs** (expanded).
* **Node Card Preview:** Cards only preview the **latest** entry (`history.at(-1)`), and only when none of the step's outputs are linked.

---

## 7. Output Folder (Image, Video, Audio)

The **Output folder** input (`inputs.output_folder`) picks the Media Gallery folder where the node saves what it generates. Like any input it is **Fixed** or **Linked** to a **Folder** parameter of the User Input step. The old `settings.output_folder_id` (and the Loop `settings.folder_id`) were removed without migration: a saved value there is ignored, so pick the folder again.

* **Default = root:** `null` always means the root, shown as **All Media (root)**. The predefined value is save into the root. While a folder is selected, the select still offers **All Media (root)** to go back. The input is never required.
* **Choosing a folder (Fixed):** **Choose folder…** opens the same folder picker as the Loop node (full path on hover). The picker never returns the root; use the **All Media (root)** option for that.
* **Folder parameters (Linked):** a User Input parameter of type **Folder** has the `FLD` port type and only links to folder inputs (Loop folder, Output folder). The run dialog (**Browse** / **Change**) and the resume form (folder button showing the path or **Choose folder…**) open the folder picker of the active workspace, and the run sends the folder id as a number. Execution details show the folder path (or `Folder #<id>` when it can't be resolved), looked up in the run's workspace.
* **Changing a parameter's type** removes its links to inputs that no longer accept it (e.g. Text → Folder unlinks a Prompt); compatible links are kept. Undo restores them.
* **Strict ids:** the backend only accepts a positive integer folder id (or a link); `"42"`, `true`, `0` or negative numbers are rejected.
* **Same workspace only:** the folder must belong to the workspace the run executes in. Any workspace member may save into any folder of that workspace (same rule as moving items into a folder).
* **Missing folder:** in the editor, a deleted, foreign or inaccessible folder shows as `Folder #<id>` with a warning icon. At run time the step fails with `INVALID_INPUT` before generating anything and the run pauses in `NEEDS_ATTENTION`. If the folder comes from a linked **Folder** parameter, choose another folder in the Resume form and resume (the root can't be chosen there). If it is a Fixed folder, fix it in the editor (choose another folder or **All Media (root)**), save and start a new run.
* **Folder names in the editor:** the folder tree is loaded lazily (only when a node has a folder or its select is opened), once per workspace, and shared by every node of the editor. It is refreshed after the folder picker closes; folders changed elsewhere (another tab or user) show after reloading the editor.

