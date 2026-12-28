# AGENTS.md — ProtoForge / RequirementPlatform Agentic Coding Guide

> Canonical operating manual for AI coding agents (Gemini, Codex, Claude) and engineers working in this repository. Keep this file authoritative and concise; detailed specs live in [`docs/ARCHITECTURE.md`](./docs/ARCHITECTURE.md) and [`docs/CODING_STANDARDS.md`](./docs/CODING_STANDARDS.md).

---

## 1. Repository Map

| Path | Ownership & Responsibility |
| --- | --- |
| `backend/app/main.py` | Thin FastAPI assembly: MIME setup, lifespan, middleware, ordered router mounts, SPA catch-all |
| `backend/app/routers/` | Domain HTTP routers (`auth`, `system`, `settings`, `elements`, `projects`, `pages`, `designs`, `versions`, `runs`, `sfs`, `mastergo`, `deconstruct`) + shared `deps.py`, `serializers.py` |
| `backend/app/services/` | Domain services (`version_write_service.py`, `design_library_service.py`) — no reverse imports from `routers/` |
| `backend/app/harness/` | Slim single-Codex Harness (`codex_adapter.py`, `profiles.py`, `settings.py`, fail-open Langfuse v3 `telemetry.py`) |
| `backend/app/llm_gateway.py` | Shared lightweight direct LLM gateway (Visual Critic, probe, commit suggester, interaction doc, layer review) |
| `backend/app/run_manager.py`, `sfs_manager.py`, `deconstruct_manager.py` | Single-worker async orchestration (prototype/RSI, SFS, async deconstruct jobs), slot limits, SSE event bus, crash recovery |
| `backend/app/deconstruct.py`, `deconstruct_codex.py` | Deterministic deconstruct post-processing (`source_pixels` contract) & Codex tool-use deconstruct runner |
| `backend/app/design_library_routes.py`, `html_routes.py` | Standalone mounted routers (kept in place for compatibility; `html_routes` is dual-mounted under projects & pages) |
| `backend/app/layers/`, `matching/`, `rendering/`, `interaction/` | Visual reconstruction & calibration pipelines (`static_geometry.py`; do not mass-reformat without visual baselines) |
| `backend/tests/` | pytest regression suite with session-isolated runtime (`conftest.py`) & `fixtures/` (Codex JSONL + 11-category eval dataset) |
| `backend/scripts/` | `check_route_contract.py` (OpenAPI + ordered HTTP route contract) & `run_langfuse_eval.py` (offline eval + Langfuse scores) |
| `frontend/src/` | React 19 + Vite 6 + TypeScript 5.7 (`App.tsx`, `api.ts`, `types.ts`, `hooks/`, `utils/`, `components/`) |
| `plugins/`, `.claude/skills/`, `deploy/` | Read-only generation plugins, SFS reverse-engineering skills, production Docker/Nginx & standalone `docker-compose.langfuse.yml` |

---

## 2. Hard Invariants & Concurrency Contracts (DO NOT VIOLATE)

### Backend Lock Order & Version Consistency
1. **Strict lock hierarchy**: Always acquire `project_rw_lock(project_id).shared()` **before** `page_version_write_lock(page_id)`. Only `delete_project` acquires `project_rw_lock(project_id).exclusive()`. Never invert lock order or re-acquire a non-reentrant lock in the same call chain.
2. **Re-read inside locks**: Ownership checks done before waiting on a lock are stale. Always refresh ORM objects (`populate_existing=True`) and re-verify `is_running` / row existence inside the lock.
3. **Unified version writes**: All version body writes (HTML import, HTML Studio folder/upload, visual-patch, AI generation, redesign) MUST go through `version_write()` in `backend/app/services/version_write_service.py` (DB reservation before NAS publish, unique immutable snapshot dir `v{num}_{uuid}` / `v1_r{uuid}`, shielded commit verification).
4. **Snapshot path truth**: Always resolve snapshot files via `ProjectVersion.nas_path` and `get_nas_version_root(...)` — never reconstruct new snapshot paths as `v{num}/index.html` or infer modular `src/` from `entry.parent`.
5. **Soft-deleted versions (`is_deleted`)**:
   - Every user-visible read/preview/export/Studio/SFS/Run baseline query MUST filter `ProjectVersion.is_deleted.is_(False)`.
   - Logical version number allocation (`MAX(version_num)`) MUST include soft-deleted rows so deleted numbers are never reused.
6. **Primary screen mirroring**: Only the primary `screen` page mirrors `current_version`, `baseline_version`, `session_id`, and `pending_revert_note` onto `Project`. Recompute when deleting the primary screen.
7. **Run/SFS/Deconstruct lifecycle, Harness & SSE**:
   - All agentic CLI execution goes through `CodexAdapter` (`backend/app/harness/codex_adapter.py`) with strict env allowlist (`build_safe_subprocess_env`), `workspace-write` sandbox, isolated `CODEX_HOME`, and explicit `turn.completed` verification.
   - `commit_version()` is the irreversible success boundary; post-commit notification or Langfuse telemetry errors must never mark a run `failed` or roll back the workspace (`telemetry.py` is strictly fail-open + redacted).
   - SSE endpoints (`runs`, `sfs-runs`, `deconstruct/jobs`) MUST release their DB session before returning `EventSourceResponse` (0 idle DB connections held during streaming).
   - Single-worker deployment (`--workers 1`) is required for in-process locks, SSE bus, and subprocess handles.

### Frontend State & Async Safety
8. **Page session & deconstruct job guards**: Every page-scoped async callback (submit, retry, upload, commit-message, HTML import, visual patch, `HtmlStudioHost`, SSE events) MUST guard UI mutations with `pageSession` (`frontend/src/utils/pageSession.ts`) and `createRequestCounter()`. Async deconstruct jobs MUST guard with `createDeconstructJobController` (`open`, `requestId`, `projectId`, `sourceHash`, `jobId`, `localEditVersion`) so late jobs never clobber newer jobs or manual canvas boxes.
9. **Per-page monotonic merge**: Never replace a whole `Project` object from a single-page API response. Always use `mergeProjectPageUpdate(...)` so sibling pages keep live `is_running` / `current_version` and late V4 responses cannot overwrite V5 (pass `{ monotonicVersion: false }` only for explicit version deletion).
10. **Strict TypeScript**: Keep `0 any`, `0 @ts-ignore` / `@ts-expect-error`, and `noUnusedLocals` / `noUnusedParameters` passing.

### Dependency, Routing & Config Single Sources
11. **Dependencies**: `backend/pyproject.toml` + `backend/uv.lock` are the sole source of truth. Never hand-edit `backend/requirements.txt`; regenerate via `uv export --locked --no-dev --no-emit-project --format requirements-txt --no-header -o requirements.txt`.
12. **Env config**: Use repository-root `.env` / `.env.dev` / `.env.prod` only (never `backend/.env`).
13. **Route order & compatibility**: Preserve FastAPI router mount order and existing query parameter aliases (e.g. `afterSeq`). SPA catch-all `/{full_path:path}` MUST stay registered last in `main.py`, and `design_library_routes` `{image_hash}.png` MUST precede `{asset_id}`.

---

## 3. Coding Standards (Summary)

Full guide: [`docs/CODING_STANDARDS.md`](./docs/CODING_STANDARDS.md).
- **Python (Google Python Style Guide)**: 4-space indent, `from __future__ import annotations`, stdlib → third-party → `app.*` import grouping (`ruff --select I`), Google-style docstrings for public modules/services, explicit exception chaining (`raise ... from exc`), no cross-module `_private` imports.
- **TypeScript / React 19 (Google TS Style + React Best Practices)**: 2-space indent, `strict: true`, `===` (`eqeqeq`), inline `import type`, `react-hooks/rules-of-hooks: error`, `reportUnusedDisableDirectives: error`.

---

## 4. Verification Gates (Run Before Every Commit)

```bash
# Full backend + frontend gate
./scripts/check.sh --all

# Scoped gates
./scripts/check.sh --backend
./scripts/check.sh --frontend

# Route contract verification (dump BEFORE editing routes, compare AFTER)
cd backend
PYTHONPATH=. uv run --locked python scripts/check_route_contract.py --dump /tmp/route_baseline.json
PYTHONPATH=. uv run --locked python scripts/check_route_contract.py --compare /tmp/route_baseline.json
```

---

## 5. Multi-Worktree & Common Pitfalls

- **Isolated `.venv` per worktree**: Always run `cd backend && uv sync --locked --python 3.12` inside the active worktree. Never share another worktree's `.venv`.
- **Never import `app.*` before `conftest.py`**: `backend/tests/conftest.py` isolates DB/storage env vars before `app.config` loads.
- **Do not blind-run `ruff --fix` on `F401`**: Some tests intentionally import `setup_test_env` as a pytest `autouse=True` fixture (`from test_mvp_suite import setup_test_env as setup_test_env`).
- **`.gitignore` ignores `docs/*` by default**: Any new tracked doc under `docs/` MUST be explicitly whitelisted with `!docs/<name>.md` in `.gitignore`.
- **Container SFS skills path**: `Dockerfile` copies `.claude/skills` to `/app/.claude/skills`; `sfs_manager.py` probes both container (`parents[1]`) and repo root (`parents[2]`).
- **`codex` CLI PATH**: When running locally with nvm, ensure the nvm Node 22 `codex` binary (`@openai/codex`, container pinned to `0.180.0`) precedes other installations in `PATH`.
