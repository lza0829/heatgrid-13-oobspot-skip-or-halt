#!/usr/bin/env bash
set -euo pipefail
# 13-oob 专题总自检：
#   1) tests/test_oob_policy.py 纯 Python 裁定（走 build/normal，快速确定性）；
#   2) python -m harness.oob --verify：skip/halt 翻面双档对调、全合法对照、
#      邻场不串、scripts/run_asan_matrix.sh 访存巡检（含抖动重试）。
# 透传参数给 harness.oob --verify，例如：scripts/verify_oob.sh --no-asan
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
for p in /home/node/tc/bin /home/node/tc/x86_64-conda-linux-gnu/bin /opt/conda/bin; do
  if [[ -d "$p" ]]; then export PATH="$p:$PATH"; fi
done
export HEATGRID_ROOT="$ROOT"
export PYTHONPATH="$ROOT${PYTHONPATH:+:$PYTHONPATH}"

python3 -m unittest discover -s "$ROOT/tests" -p "test_*.py" -v
exec python3 -m harness.oob --verify "$@"
