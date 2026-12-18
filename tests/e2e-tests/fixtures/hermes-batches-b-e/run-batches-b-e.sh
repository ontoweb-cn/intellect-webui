#!/usr/bin/env bash
# Hermes 批次 B–E 回归口令（单进程串行；禁止与其他 pytest 进程并发，见 R6-04）
set -euo pipefail
cd "$(dirname "$0")/../../../.."
export PYTHONPATH="/Users/simon/workspace/intellect-toolkit:/Users/simon/workspace/intellect-team${PYTHONPATH:+:$PYTHONPATH}"
python3 -m pytest -q --tb=short \
  tests/test_hermes_batch_b_e_review_fixes.py \
  tests/test_hermes_batch_b_chat_idempotency.py \
  tests/test_hermes_batch_b_search_jump.py \
  tests/test_hermes_batch_b_ops1_shutdown.py \
  tests/test_hermes_batch_c_sec2_csp.py \
  tests/test_hermes_batch_c_sec3_passkeys.py \
  tests/test_hermes_batch_c_perf1_journal.py \
  tests/test_hermes_batch_c_perf2_sidebar.py \
  tests/test_hermes_batch_d_insights.py \
  tests/test_hermes_batch_d_quota1.py \
  tests/test_hermes_batch_d_proj1.py \
  tests/test_hermes_batch_d_mem1.py \
  tests/test_hermes_batch_d_mod1.py \
  tests/test_hermes_batch_d_ux.py \
  tests/test_hermes_batch_e_kanban_ops2_dock1.py \
  tests/test_run_journal.py \
  tests/test_inflight_send_start_race.py \
  tests/test_issue1897_profile_switch_agent_cache.py \
  tests/test_issue2965_streaming_sessiondb_profile_home.py \
  tests/test_issue1909_csp_report_only.py \
  tests/test_issue2901_csp_connect_extra.py \
  tests/test_issue1112_csp_google_fonts.py \
  tests/test_pwa_manifest_csp.py \
  tests/test_live_models_ttl_cache.py \
  tests/test_insights.py \
  "$@"
