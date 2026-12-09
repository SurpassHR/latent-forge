# Latent Forge

[中文](README.md) | **English**

Latent Forge is a local workbench for the complete image-dataset and LoRA-training lifecycle:
**capture / import → human review → SeedVR2 upscale → crop → local captioning → assembly / export → training queue**.
It supports T2I and I2I datasets, bulk triage and merging, Fizgig / Modal training orchestration,
and auditable agent-driven workflows. Captioning can run fully locally with JoyCaption
(llama.cpp GGUF + Metal), without a cloud multimodal API.

## Highlights

- **Local-first workflow:** images, captions, review state, queue state, and generated artifacts stay
  on the machine by default. `data/` and `artifacts/` are gitignored.
- **Human review gates:** capture, crop, caption, and training approval are separate stages. Dangerous
  actions are intentionally explicit instead of being hidden behind one-click automation.
- **Dataset library:** search, stage status, caption coverage, import of existing kohya-style folders
  or ZIP files, merge, rename, rebuild, export, and deletion controls. New raw images are reported as
  `pending_sync` and can be appended without renumbering existing items; exports warn when they still
  have unsynced source images.
- **Review / upscale / crop separation:** Curate only keeps or rejects material. Upscale creates
  `_hr_src/`; Crop writes `_hr/` and never overwrites source images.
- **Virtual review folders:** create, rename, delete, drag into, multi-select move, count, and filter
  review images; the default Unfiled bucket is always present. Grouping lives only in
  `data/review/<dataset>/folders.json`, never as real directories. Deleting a folder only ungroups
  images, and every dataset export stays flat (`0000.<ext> + 0000.txt`). Select all review images to
  download an image-only ZIP or write them to a local directory; directory exports use a new
  timestamped folder, SHA-256 checks, and a `manifest.json` and never overwrite an earlier export.
- **Local captioning:** JoyCaption runs through `llama-server`; the default path uses a 768 px copy of
  `_hr` images while the training images keep their original resolution.
- **Training orchestration:** test-first Fizgig / Modal queues, per-epoch previews, loss/LR/ETA logs,
  checkpoint download, Hugging Face archive links, and safe Modal shutdown when the queue is idle.
  The backend-control page lists every configured Fizgig / Modal / ComfyUI / caption instance with
  its own online state.
- **Pi Agent runtime:** a project-pinned Node sidecar owns an isolated configuration directory at
  `data/agent/runtime/` and exposes only the project MCP tools plus a workspace-scoped `bash` tool.
  Studio copies the non-secret model catalogs once; credentials and defaults are managed in Settings.
- **MCP interface:** the same pipeline is available to external agents through `ldp/mcp_server.py`.
  `ldp_*` tools work against local data; `studio_*` tools drive the running web backend.

## Requirements

- Python 3.11+
- Node.js 22.19+ and npm
- `uv`
- Optional: `ffmpeg`, a local ComfyUI instance, a Modal account, and a Fizgig deployment

## Quick Start

```bash
./start.sh setup   # create .venv, install Python/frontend/Pi runtime deps, build frontend
./start.sh         # start the web UI at http://127.0.0.1:8000
./start.sh web --reload
./start.sh dev     # Vite on 5173 + API on 8000
./start.sh status  # web, caption service, ComfyUI, models, datasets, Pi Agent
```

Useful aliases:

```bash
./start.sh test
./start.sh test-full
./start.sh mcp
./start.sh cli --help
```

## Captioning

The built-in backend is JoyCaption Beta One served by `llama-server`. The model lookup order is:
`$LDS_MODELS_DIR` → `./models` → `../lora-dataset-pipeline/models`. A symlink is often the simplest
way to share a large model directory:

```bash
export LDS_MODELS_DIR=~/Models/joycaption
# or: ln -s /path/to/model-directory ./models
```

The Settings → Caption backend panel can also switch to an OpenAI-compatible vision endpoint.
Its model list is discovered from the selected auxiliary Provider or Base URL (`/models`) instead
of being typed by hand. Captioning can be started manually with `./start.sh caption`; jobs normally start it on demand.

## Data Sources

The source adapters include `danbooru`, `gelbooru`, `rule34xxx`, `bing`, `google`, `x`, and local
imports / frame extraction. Authentication depends on the source:

- public search: no key;
- booru / Google: API key or a local Chrome relay route;
- X: the local Chrome session or a public syndication snapshot;
- local files: drag/drop, folder import, or video frame extraction.

Use placeholders such as `example_character`, `example_creator`, or `example_dataset` when sharing
commands or documentation. Do not publish real collection targets together with private work.

## i2i Datasets

i2i datasets pair `start` and `end` images with a shared pair prefix, for example
`example_pair_start` and `example_pair_end`. The assembled training set uses `end` images and writes
`start` images under `_control/` for Edit-LoRA training. i2i currently expects pre-cropped images with
matching aspect ratios; cropping and geometric normalization are T2I-only stages for now.
For edit training, `studio_i2i_caption(mode="instruction")` writes pair-level imperative
instructions instead of content descriptions; use `analyze=true, dry_run=true` first to inspect pixel
diffs, degenerate pairs, censoring-type suggestions, and oversized images. The build step prefers
those per-pair `.txt` files and copies them to both image_dir and `_control/`.
The caption page shows every pair with start/end thumbnails, both captions or instructions,
resolution, status, and filters for missing text or instruction-only pairs.

## Agent and MCP

The in-app Agent is backed by the pinned `pi_runtime/` sidecar:

- the runtime uses `data/agent/runtime/` rather than `PI_CODING_AGENT_DIR` / `~/.pi/agent`;
  non-secret model catalogs are copied once, while provider auth and API keys are written by
  Settings → Pi Agent into its own `auth.json` (`0600`); Studio can select its own default Agent
  model; the choice is stored in `data/agent_model.json` and only affects new conversations;
- the runtime does not load Pi coding tools, skills, extensions, or themes;
- The assistant's final summary contains only text blocks; thinking is stored as a separate collapsed
  item under execution details;
- Every conversation is persisted. The sidebar `#/agent` page lists saved threads and can search,
  rename, delete, or continue one; Pi runtime snapshots under `data/agent/pi_sessions/` (mode
  `0600`) restore model context after a Studio restart or an idle sidecar exit;
- On `#/agent` the shared floating composer stays expanded as the only input; the page itself has
  no second textarea, and sending from the blank route creates and opens a new conversation;
- Typing `/?` in the floating composer opens a searchable local MCP capability panel; it is not
  sent to the model;
- MCP tools are exposed as `mcp__latent_forge__<tool>`;
- i2i pairing from two existing collections is available through `studio_i2i_from_collections`,
  followed by `studio_i2i_finalize`, `studio_i2i_caption` (content or instruction mode), and
  `studio_i2i_build`;
- `bash` runs in `data/agent/workspaces/<session>/`, with workspace/TMPDIR writes and no network by
  default on macOS;
- dataset mutations must go through the `latent-forge` MCP server.

For an external MCP client:

```json
{
  "mcpServers": {
    "latent-forge": {
      "command": "/absolute/path/to/latent-forge/.venv/bin/python",
      "args": ["-m", "ldp.mcp_server"],
      "env": { "LDP_STUDIO_URL": "http://127.0.0.1:8000" }
    }
  }
}
```

See [docs/mcp.md](docs/mcp.md) for the full tool list and safety gates.

## Project Layout

```text
latent-forge/
├── server.py              # FastAPI backend
├── frontend/              # React 19 + TypeScript + Vite UI
├── ldp/                   # pipeline engine, CLI, MCP server
├── pi_runtime/            # pinned Pi Agent Node sidecar
├── docs/                  # design, API, workflow, and operational notes
├── data/                  # local datasets, exports, queues, agent state (gitignored)
├── artifacts/             # disposable experiment outputs (gitignored)
└── modal/seedvr2/         # optional Modal SeedVR2 deployment
```

See the Chinese README for the detailed directory tree and environment-specific notes.

## Privacy and Local Data

This public README deliberately uses placeholders. It does not list real dataset names, trigger
words, queue IDs, training outputs, directory sizes, server addresses, or credentials.

- `data/` and `artifacts/` are ignored by Git. Keep provenance in local manifests,
  `dataset_info.json`, and `items.json`.
- Never commit API keys, tokens, cookies, review contact sheets, training samples, LoRA weights, or
  private server addresses.
- Credential-bearing configurations must be `0600`. Rotate any token that may have been exposed.
- Before publishing a branch, scan the diff for private names and paths and run the archive audit
  process described in [AGENTS.md](AGENTS.md).

## Testing

```bash
./start.sh test       # backend pytest + frontend/UI Vitest
./start.sh test-full  # visual regression, package smoke tests, and Playwright E2E
```

Backend tests cover capture, validation, parallel fetching, assembly, dataset APIs, review/crop
gates, settings, MCP tools, caption service, startup scripts, Modal lifecycle, Pi Agent sessions, and
archive/config migration. Frontend tests cover stages, workflow graph, crop geometry, selection,
settings, and the task assistant.

## API

The backend exposes REST endpoints for datasets, jobs, review, crop, captioning, export, training
queues, workflows, settings, and the Pi Agent. A few important groups:

- `GET /api/server`, `GET /api/version` — service status
- `GET /api/datasets`, `GET /api/datasets/{name}` — dataset inventory and detail
- `POST /api/jobs`, `GET /api/jobs/{id}/review` — capture and review gates
- `POST /api/jobs/{id}/review/{file}/duplicate`, `POST /api/datasets/{name}/items/{file}/duplicate`
  — copy an active image and its caption into the next numbered item; rejected review files must
  be restored first, and i2i datasets require duplicating the whole pair
- `GET/POST /api/review/{name}/folders`, `PATCH/DELETE /api/review/{name}/folders/{id}`,
  `POST /api/review/{name}/folders/move` — metadata-only virtual folders with atomic writes and
  degraded empty state on corrupt JSON; folder paths never enter exports
- `POST /api/review/{name}/export.zip`, `POST /api/review/{name}/export` — image-only review
  exports as a flat ZIP or into a new timestamped local folder with a hash manifest; directory
  writes are loopback-only and never overwrite an existing export
- `GET /api/agent/status`, `GET /api/agent/models`, `PUT/DELETE /api/agent/model`,
  `GET/PUT /api/agent/auth`, `DELETE /api/agent/auth/{provider_id}`,
  `GET /api/agent/mcp`,
  `GET/POST /api/agent/sessions`, `GET/PATCH/DELETE /api/agent/sessions/{id}`,
  `POST /api/agent/sessions/.../messages` — Pi Agent
- `GET /api/model-settings`, `GET /api/model-providers` — auxiliary models
- `GET /api/workflows`, `GET /api/train/queue` — workflow and training state

Read [docs/mcp.md](docs/mcp.md), [docs/workflows.md](docs/workflows.md), and the Chinese README for
the detailed endpoint list and examples.

## Troubleshooting

- Run `./start.sh status` first: it checks the web process, caption service, ComfyUI, model directory,
  dataset count, and Pi Agent runtime.
- If the Agent is unavailable, open Settings → Pi Agent and configure the provider API key or import
  an OAuth credential. Terminal diagnostics should pass `--agent-dir data/agent/runtime` explicitly.
- If shell tools are disabled, verify that macOS `sandbox-exec` is available; the runtime fails closed
  rather than running an unsandboxed shell.
- If the frontend looks stale after source changes, run `./start.sh restart` or use `./start.sh dev`.
