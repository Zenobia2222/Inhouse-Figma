#!/usr/bin/env bash
# Unified local & CI verification gate for RequirementPlatform (ProtoForge).
# Usage:
#   ./scripts/check.sh --all        # Run backend + frontend gates (default)
#   ./scripts/check.sh --backend    # Run backend gates only
#   ./scripts/check.sh --frontend   # Run frontend gates only

set -euo pipefail

ROOT_DIR="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
MODE="${1:---all}"

run_backend() {
  echo "==> [Backend] uv lock & requirements.txt consistency"
  (
    cd "$ROOT_DIR/backend"
    uv lock --check
    uv sync --locked --python 3.12
    uv export --locked --no-dev --no-emit-project \
      --format requirements-txt --no-header | diff -u requirements.txt -

    echo "==> [Backend] Ruff global + Google Style core checks"
    uv run --locked ruff check app tests scripts
    uv run --locked ruff check app/main.py app/routers app/services app/harness app/deconstruct_manager.py app/deconstruct_codex.py app/llm_gateway.py scripts/run_langfuse_eval.py --select I
    uv run --locked ruff check app/services app/harness app/deconstruct_manager.py app/deconstruct_codex.py app/llm_gateway.py scripts/run_langfuse_eval.py --select B --ignore B008

    echo "==> [Backend] Route contract check"
    if [ -n "${ROUTE_CONTRACT_BASELINE:-}" ] && [ -f "$ROUTE_CONTRACT_BASELINE" ]; then
      PYTHONPATH=. uv run --locked python scripts/check_route_contract.py --compare "$ROUTE_CONTRACT_BASELINE"
    else
      TMP_CONTRACT="$(mktemp /tmp/protoforge-routes-XXXXXX.json)"
      trap 'rm -f "$TMP_CONTRACT"' EXIT
      PYTHONPATH=. uv run --locked python scripts/check_route_contract.py --dump "$TMP_CONTRACT"
      PYTHONPATH=. uv run --locked python scripts/check_route_contract.py --compare "$TMP_CONTRACT"
    fi

    echo "==> [Backend] Core stability, harness, deconstruct & eval pytest suite"
    RUN_TIMEOUT_SECONDS=60 uv run --locked pytest -q -ra \
      tests/test_stability_s1.py \
      tests/test_stability_s2.py \
      tests/test_stability_s3.py \
      tests/test_version_delete.py \
      tests/test_html_routes.py \
      tests/test_v0_visual_rsi.py \
      tests/test_mvp_suite.py \
      tests/test_design_library.py \
      tests/test_codex_adapter.py \
      tests/test_harness_telemetry.py \
      tests/test_harness_profiles.py \
      tests/test_c22_codex_run_manager.py \
      tests/test_c23_sfs_and_direct_llm.py \
      tests/test_c24_settings_system.py \
      tests/test_c31_deconstruct_codex.py \
      tests/test_c32_deconstruct_jobs.py \
      tests/test_c41_langfuse_eval.py
  )
}

run_frontend() {
  echo "==> [Frontend] TypeScript typecheck, ESLint, unit tests & production build"
  (
    cd "$ROOT_DIR/frontend"
    npm run typecheck
    npm run lint
    npm test
    npm run build
  )
}

case "$MODE" in
  --backend)
    run_backend
    ;;
  --frontend)
    run_frontend
    ;;
  --all)
    run_backend
    run_frontend
    ;;
  *)
    echo "Usage: $0 [--all|--backend|--frontend]" >&2
    exit 2
    ;;
esac

echo "==> All requested checks passed!"
