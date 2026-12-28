# Coding Standards (ProtoForge / RequirementPlatform)

This document defines the pragmatic, enforceable coding standards for this repository—grounded in the **Google Python Style Guide** for the backend and **Google TypeScript Style Guide + React 19 Best Practices** for the frontend.

---

## 1. Backend — Python (Google Python Style Guide)

### 1.1 Formatting & Tooling
- **Python version**: 3.12 (`requires-python = ">=3.12,<3.13"`).
- **Indentation & whitespace**: 4 spaces, UTF-8, LF line endings (enforced by `.editorconfig` and Ruff `W`).
- **Linter**: `uv run --locked ruff check app tests scripts` (`E9`, `F`, `W` globally).
  - Core architectural directories (`app/main.py`, `app/routers/`, `app/services/`) additionally enforce **import sorting (`I`)**.
  - Service layer (`app/services/`) additionally enforces **flake8-bugbear (`B`)**.
  - Legacy algorithmic subpackages (`layers/`, `matching/`, `rendering/`, `interaction/`) should not be mass-reformatted without visual regression baselines.

### 1.2 Imports
- Always place `from __future__ import annotations` at the top of new modules.
- Group imports per Google Style (and Ruff `isort` with `known-first-party = ["app"]`):
  1. Standard library
  2. Third-party packages
  3. Local `app.*` modules
- **No cross-module private imports**: Never write `from app.foo import _bar`. Promote shared helpers to public names without leading underscores.
- **Keep imports at module top** unless avoiding a proven circular dependency.

### 1.3 Naming & Typing
- Modules & packages: `lower_with_under.py`
- Classes & exceptions: `CapWords`
- Functions, methods, variables: `lower_with_under`
- Constants: `CAPS_WITH_UNDER`
- All new public functions/services and FastAPI handlers must declare explicit parameter and return type annotations. Prefer modern Python 3.12 union syntax (`X | None`, `list[str]`, `dict[str, Any]`) in new files.

### 1.4 Docstrings (Google Format)
- Every module in `app/main.py`, `app/routers/`, and `app/services/` should begin with a concise 1–3 line module docstring describing its responsibility.
- Public service functions with non-obvious invariants (locks, transaction boundaries, error semantics) should use Google-style docstrings (`Args:`, `Returns:`, `Raises:`). Avoid redundant docstrings on trivial one-liners.

### 1.5 Error Handling & Transactions
- Never use bare `except:`. Catch the narrowest expected exception type.
- When translating a low-level exception into `HTTPException` or a domain error, preserve or explicitly suppress the cause (`raise HTTPException(...) from exc` or `from None`).
- Never hold a DB session open across long-lived `yield` / SSE streams.
- Respect the global lock order documented in [`AGENTS.md`](../AGENTS.md): `project_rw_lock(project_id).shared()` → `page_version_write_lock(page_id)`.

### 1.6 Testing
- Rely on `backend/tests/conftest.py` for isolated temp DB and storage directories; never import `app.*` before test env initialization.
- Preserve explicit `autouse` fixture imports (e.g. `from test_mvp_suite import setup_test_env as setup_test_env`) rather than letting `ruff --fix` strip them.
- New concurrency or lifecycle fixes should follow TDD: reproduce with a deterministic test first, then fix.

---

## 2. Frontend — TypeScript & React 19 (Google TS Style + React Best Practices)

### 2.1 TypeScript Strictness
- `tsconfig.json` enforces `"strict": true`, `"noUnusedLocals": true`, `"noUnusedParameters": true`, `"noFallthroughCasesInSwitch": true`.
- **Zero `any` / Zero `@ts-ignore`**: Define explicit interfaces in `frontend/src/types.ts` (all API payloads use `*Out` / `*Request` naming rather than inline anonymous object types in `api.ts`).
- Use `import type` for type-only imports (`@typescript-eslint/consistent-type-imports`).
- Always use strict equality (`===` / `!==`; `== null` is allowed only for nullish checks per `eqeqeq`).

### 2.2 React 19 & Hooks Hygiene
- ESLint Flat Config (`frontend/eslint.config.js`) enforces:
  - `react-hooks/rules-of-hooks: error`
  - `react-hooks/exhaustive-deps: warn`
  - `linterOptions.reportUnusedDisableDirectives: error`
- **Prefer primitive dependencies**: Destructure primitive fields (`activePage?.id`, `bundle?.state`) before `useEffect` instead of depending on unstable wrapper objects.
- **Prefer pure helpers / `useCallback`**: Hoist pure math/format helpers to module scope so effects can list callbacks cleanly.
- **No silent blanket disables**: If an effect intentionally omits a dependency (e.g. "initialize modal draft only when `open` flips to `true`"), add a one-line comment explaining *why* directly above `// eslint-disable-next-line react-hooks/exhaustive-deps`.

### 2.3 Async State & Page Isolation
- All page-scoped async requests (submit, retry, delete version, upload, import, visual patch, SSE) must guard state writes via `pageSession` and `createRequestCounter()` (`frontend/src/utils/pageSession.ts`).
- Never overwrite an entire `Project` object in `projects` state from a single-page API response; use `mergeProjectPageUpdate(...)` (with `{ monotonicVersion: false }` only for explicit version deletion).

### 2.4 Styling & Directory Boundaries
- Keep domain state logic in `frontend/src/hooks/`, pure deterministic logic in `frontend/src/utils/`, and UI presentation in `frontend/src/components/`.
- Prefer Tailwind utility classes and `clsx` / `tailwind-merge` over ad-hoc inline styles unless dynamically computed (e.g. canvas coordinates, split ratio).
