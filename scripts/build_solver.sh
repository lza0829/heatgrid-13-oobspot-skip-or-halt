#!/usr/bin/env bash
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
# 评测容器里用户态工具链可能装在 micromamba 前缀（g++/cmake/binutils）；
# Docker 与常规系统环境的 PATH 已自带工具，以下探测只在存在时追加。
for p in /home/node/tc/bin /home/node/tc/x86_64-conda-linux-gnu/bin /opt/conda/bin; do
  if [[ -d "$p" ]]; then export PATH="$p:$PATH"; fi
done
BUILD="$ROOT/build"
mkdir -p "$BUILD"
cmake -S "$ROOT/solver" -B "$BUILD/normal" -DHEATGRID_ASAN=OFF
cmake --build "$BUILD/normal" -j
cmake -S "$ROOT/solver" -B "$BUILD/asan" -DHEATGRID_ASAN=ON
cmake --build "$BUILD/asan" -j
echo "built normal=$BUILD/normal/heat_solve asan=$BUILD/asan/heat_solve"
