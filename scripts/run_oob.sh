#!/usr/bin/env bash
set -euo pipefail
# 越界听边矩阵入口：
#   scripts/run_oob.sh                # 按 harness/policies/active.txt / 环境变量解析听边
#   scripts/run_oob.sh oob_skip       # 显式「越界：仍交场」
#   scripts/run_oob.sh oob_halt       # 显式「整场拒」（也接受中文轴名）
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
for p in /home/node/tc/bin /home/node/tc/x86_64-conda-linux-gnu/bin /opt/conda/bin; do
  if [[ -d "$p" ]]; then export PATH="$p:$PATH"; fi
done
export HEATGRID_ROOT="$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"
if [[ $# -ge 1 && -n "${1:-}" ]]; then
  exec python3 -m harness.oob --policy "$1"
fi
exec python3 -m harness.oob
