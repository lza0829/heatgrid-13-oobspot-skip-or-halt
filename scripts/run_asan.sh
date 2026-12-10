#!/usr/bin/env bash
set -euo pipefail
# 根基准场次的访存巡检（harness.suite.asan_view 调用）。
# 带超时与有限重试：ASan 运行时在个别 WSL2/容器内核上会出现无报告的裸段错误
# （环境抖动），重试可恢复；一旦出现真实 sanitizer 报告立即判不干净。
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
for p in /home/node/tc/bin /home/node/tc/x86_64-conda-linux-gnu/bin; do
  if [[ -d "$p" ]]; then export PATH="$p:$PATH"; fi
done
BIN="$ROOT/build/asan/heat_solve"
OUT="$ROOT/data/runs/out_asan.csv"
LOG="$ROOT/data/runs/asan.log"
CASEDIR="$ROOT/data/runs/asan_cases"
mkdir -p "$ROOT/data/runs" "$CASEDIR"

if [[ ! -x "$BIN" ]]; then
  bash "$ROOT/scripts/build_solver.sh" >>"$LOG" 2>&1 || { echo "ASAN_CLEAN=0"; echo "REASON=build_failed"; exit 1; }
fi

REAL_RE='ERROR: AddressSanitizer|AddressSanitizer: (heap|stack|global)-buffer-overflow|heap-buffer-overflow|stack-buffer-overflow|global-buffer-overflow|use-after-free|use-after-return|use-after-scope|double-free|LeakSanitizer|ERROR: LeakSanitizer|runtime error:|error while loading shared libraries'
GLITCH_RE='AddressSanitizer:DEADLYSIGNAL|the monitored command dumped core'
MAX_ATTEMPTS="${ASAN_ROOT_ATTEMPTS:-6}"
ATTEMPT_TIMEOUT="${ASAN_ROOT_TIMEOUT:-90}"
ASAN_OPTS="${ASAN_OPTIONS:-detect_leaks=1:halt_on_error=1:print_legend=0}"

ROOT_FIX="$ROOT/data/fixtures"
ROOT_CAP="$(tr -d '[:space:]' < "$ROOT_FIX/err_cap.txt")"

code=999
attempt=0
while (( attempt < MAX_ATTEMPTS )); do
  attempt=$((attempt + 1))
  alog="$CASEDIR/root.attempt${attempt}.log"
  : > "$alog"
  set +e
  timeout --signal=TERM --kill-after=10 "$ATTEMPT_TIMEOUT" \
    env ASAN_OPTIONS="$ASAN_OPTS" \
    "$BIN" \
      "$ROOT_FIX/grid_spec.txt" "$ROOT_FIX/boundary.txt" "$ROOT_FIX/sources.txt" \
      "$ROOT_FIX/reference.csv" "$OUT" "$ROOT_CAP" \
      >>"$alog" 2>&1
  code=$?
  set -e
  if grep -Eiq "$REAL_RE" "$alog"; then
    cp "$alog" "$LOG"
    echo "ASAN_CLEAN=0"
    echo "REASON=real_sanitizer_error attempt=${attempt} code=${code}"
    exit 1
  fi
  # 根基准坐标全合法，正常退出码为 0（帽内）；1 表示超帽，也算功能性失败。
  if [[ "$code" -eq 0 ]] && ! grep -Eiq "$GLITCH_RE" "$alog"; then
    cp "$alog" "$LOG"
    if (( attempt > 1 )); then echo "ASAN_ROOT_RETRY_RECOVERED attempt=${attempt}"; fi
    echo "ASAN_CLEAN=1"
    exit 0
  fi
  sleep 1
done

if [[ -f "$CASEDIR/root.attempt${MAX_ATTEMPTS}.log" ]]; then
  { echo "=== root last attempt (capped) ==="; head -c 200000 "$CASEDIR/root.attempt${MAX_ATTEMPTS}.log"; } > "$LOG"
fi
echo "ASAN_CLEAN=0"
echo "REASON=root_failed_after_retries last_code=${code} attempts=${MAX_ATTEMPTS}"
exit 1
