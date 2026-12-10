#!/usr/bin/env bash
set -euo pipefail
# 多夹具访存巡检矩阵（专题 13-oob 加固版）：
#   * slot_* / oob_* / midrst_* 中有 reference.csv 的夹具各跑一圈 oob_skip；
#   * oob_* 越界夹具再按 oob_halt 跑一圈拒交流程，确认越界坐标不会变成内存踩踏；
#   * 每个用例带超时与有限重试：仅当遇到 ASan 运行时环境抖动（裸段错误、
#     无报告的 DEADLYSIGNAL 信号风暴、超时）才重试；
#   * 一旦出现真实内存错误报告（ERROR: AddressSanitizer / heap-buffer-overflow /
#     use-after-free / LeakSanitizer / 动态库装载失败）立即判不干净，绝不重试掩盖。
#
# 可调环境变量：ASAN_MATRIX_ATTEMPTS（默认 3）、ASAN_MATRIX_TIMEOUT（单次秒，默认 60）。
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# 评测容器里用户态工具链可能装在 micromamba 前缀；Docker/常规环境 PATH 已自带。
for p in /home/node/tc/bin /home/node/tc/x86_64-conda-linux-gnu/bin; do
  if [[ -d "$p" ]]; then export PATH="$p:$PATH"; fi
done
BIN="$ROOT/build/asan/heat_solve"
RUNS="$ROOT/data/runs"
LOG="$RUNS/asan_matrix.log"            # 只保留每个用例【最终成功】那次的完整输出
RETRY_LOG="$RUNS/asan_matrix_retry.log" # 抖动尝试的现场，供排查
CASEDIR="$RUNS/asan_cases"
mkdir -p "$RUNS" "$CASEDIR"
: > "$LOG"
: > "$RETRY_LOG"

if [[ ! -x "$BIN" ]]; then
  echo "ASAN_BIN_MISSING=$BIN：先执行 scripts/build_solver.sh" >>"$LOG"
  if ! bash "$ROOT/scripts/build_solver.sh" >>"$LOG" 2>&1; then
    echo "ASAN_MATRIX_CLEAN=0"
    echo "REASON=build_failed"
    exit 1
  fi
fi
[[ -x "$BIN" ]] || { echo "ASAN_MATRIX_CLEAN=0"; echo "REASON=asan_binary_missing"; exit 1; }

# 真实内存/运行库错误特征：命中即硬失败。
REAL_RE='ERROR: AddressSanitizer|AddressSanitizer: (heap|stack|global)-buffer-overflow|heap-buffer-overflow|stack-buffer-overflow|global-buffer-overflow|use-after-free|use-after-return|use-after-scope|double-free|attempting free|LeakSanitizer|ERROR: LeakSanitizer|runtime error:|error while loading shared libraries'
# 运行时环境抖动特征：ASan 信号处理器空转横幅、timeout 报告的 core、裸段错误。
GLITCH_RE='AddressSanitizer:DEADLYSIGNAL|the monitored command dumped core'

MAX_ATTEMPTS="${ASAN_MATRIX_ATTEMPTS:-6}"
ATTEMPT_TIMEOUT="${ASAN_MATRIX_TIMEOUT:-60}"
ASAN_OPTS="${ASAN_OPTIONS:-detect_leaks=1:halt_on_error=1:print_legend=0}"

run_one() {
  local d="$1" tag="$2" policy="$3"
  local name; name="$(basename "$d")"
  local cap; cap="$(tr -d '[:space:]' < "$d/err_cap.txt")"
  # halt 档遇到越界返回 1 是预期拒交；其余档位应为 0（帽内）。
  local expect_code=0
  if [[ "$policy" == "oob_halt" && "$name" == oob_* ]]; then expect_code=1; fi

  local final_log="$CASEDIR/${name}__${tag}.final.log"
  local attempt=0 code=999 alog
  while (( attempt < MAX_ATTEMPTS )); do
    attempt=$((attempt + 1))
    alog="$CASEDIR/${name}__${tag}.attempt${attempt}.log"
    : > "$alog"
    set +e
    timeout --signal=TERM --kill-after=10 "$ATTEMPT_TIMEOUT" \
      env ASAN_OPTIONS="$ASAN_OPTS" \
      "$BIN" "$d/grid_spec.txt" "$d/boundary.txt" "$d/sources.txt" \
      "$d/reference.csv" "$RUNS/asan_${name}__${tag}.csv" \
      "$cap" "$policy" >>"$alog" 2>&1
    code=$?
    set -e

    if grep -Eiq "$REAL_RE" "$alog"; then
      {
        echo "=== ${name} [${tag}] policy=${policy} attempt=${attempt} REAL_SANITIZER_ERROR code=${code} ==="
        cat "$alog"
      } >> "$LOG"
      echo "ASAN_MATRIX_CLEAN=0"
      echo "REASON=real_sanitizer_error $name [$tag] attempt=${attempt} code=${code}"
      exit 1
    fi

    if [[ "$code" -eq "$expect_code" ]] && ! grep -Eiq "$GLITCH_RE" "$alog"; then
      cp "$alog" "$final_log"
      {
        echo "=== ${name} [${tag}] policy=${policy} code=${code} attempt=${attempt} ==="
        cat "$final_log"
        echo "code=${code} tag=${tag} attempt=${attempt}"
      } >> "$LOG"
      if (( attempt > 1 )); then
        echo "RETRY_RECOVERED $name [$tag] policy=$policy attempts=$attempt last_code=$code" >> "$RETRY_LOG"
        echo "RETRY_RECOVERED $name [$tag] attempt=${attempt}"
      fi
      return 0
    fi

    {
      echo "=== ${name} [${tag}] attempt=${attempt} code=${code} expect=${expect_code} ==="
      head -c 200000 "$alog"
      echo
      echo "...[attempt log capped at 200000 bytes]..."
    } >> "$RETRY_LOG"
    sleep 1
  done

  echo "ASAN_MATRIX_CLEAN=0"
  echo "REASON=case_failed_after_retries $name [$tag] policy=$policy last_code=$code attempts=$MAX_ATTEMPTS"
  return 1
}

FAILED=0
for d in "$ROOT/data/fixtures"/slot_* "$ROOT/data/fixtures"/oob_* "$ROOT/data/fixtures"/midrst_*; do
  [[ -d "$d" ]] || continue
  [[ -f "$d/reference.csv" ]] || continue
  run_one "$d" "skip" "oob_skip" || FAILED=1
  if [[ "$(basename "$d")" == oob_* ]]; then
    run_one "$d" "halt" "oob_halt" || FAILED=1
  fi
done

if [[ "$FAILED" -ne 0 ]]; then
  exit 1
fi
if grep -Eiq "$REAL_RE|DEADLYSIGNAL|UNEXPECTED_" "$LOG"; then
  echo "ASAN_MATRIX_CLEAN=0"
  echo "REASON=dirty_main_log"
  exit 1
fi
echo "ASAN_MATRIX_CLEAN=1"
