#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
越界听边专题（13-oob）夹具接线器。

为 oob_one_legal / oob_both / slot_a_baseline / slot_b_neighbor 写入
sources.txt，并用与 solver/src/main_solve.cpp + stepper.cpp + boundary.cpp
完全相同的 FTCS 推进次序生成 reference.csv：

  1. 初场零值后先施加一次边壁；
  2. 每步：内部 FTCS -> 边格拷贝 -> 对【坐标合法】热斑叠加 power*dt
     （越界坐标不进场，等价于 oob_skip 剔除）-> 再施加边壁 -> 交换；
  3. 参考表按 %.10f 写出，与 scripts/gen_fixtures.py 同格式。

oob_both 两处皆越界 => 有效热斑集合为空 => 参考场就是该格网/边壁下的
无热斑推进终场。重复运行幂等。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "data" / "fixtures"

# 每个接线场次：(目录名, [(i, j, power, name), ...], 说明)
SCENARIOS = {
    "oob_one_legal": (
        [
            (8, 8, 0.40, "合法中格热斑"),
            (16, 5, 0.30, "东界外热斑"),  # nx=16：i=16 已在格网外
        ],
        "一合法一越界：oob_skip 只剔除 (16,5)，终场等于仅 (8,8) 推进；"
        "oob_halt 见越界即整场拒交、无终场。",
    ),
    "oob_both": (
        [
            (-1, 7, 0.35, "西界外热斑"),  # i=-1 越西界
            (7, 16, 0.25, "北界外热斑"),  # ny=16：j=16 越北界
        ],
        "两处皆越界：oob_skip 有效集合为空，仍交出与无热斑推进一致的终场；"
        "oob_halt 整场拒交、无终场。",
    ),
    "slot_a_baseline": (
        [(5, 6, 0.50, "槽甲热斑")],
        "邻签双槽·槽甲基准场：与槽乙坐标/功率不同，输出不得串槽。",
    ),
    "slot_b_neighbor": (
        [(11, 10, 0.35, "槽乙热斑"), (3, 12, 0.20, "槽乙次斑")],
        "邻签双槽·槽乙邻场：两处合法热斑，截面须与槽甲互证不串。",
    ),
}


def parse_spec(path: Path) -> dict[str, float | int]:
    spec: dict[str, float | int] = {
        "nx": 16, "ny": 16, "dx": 1.0, "dy": 1.0,
        "alpha": 0.2, "dt": 0.1, "steps": 20,
    }
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) >= 2 and parts[0] in spec:
            key = parts[0]
            val = float(parts[1])
            spec[key] = int(val) if key in ("nx", "ny", "steps") else val
    return spec


def parse_boundary(path: Path) -> dict[str, tuple[int, float]]:
    bc = {edge: (0, 0.0) for edge in ("west", "east", "south", "north")}
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split()
        if len(parts) < 2 or parts[0] not in bc:
            continue
        edge, mode = parts[0], parts[1]
        value = float(parts[2]) if len(parts) >= 3 else 0.0
        bc[edge] = (1 if mode == "insulate" else 0, value)
    return bc


def apply_boundary(field: list[list[float]], bc: dict[str, tuple[int, float]]) -> None:
    ny = len(field)
    nx = len(field[0])
    wm, wv = bc["west"]
    em, ev = bc["east"]
    sm, sv = bc["south"]
    nm, nv = bc["north"]
    for j in range(ny):
        field[j][0] = wv if wm == 0 else field[j][1]
        field[j][nx - 1] = ev if em == 0 else field[j][nx - 2]
    for i in range(nx):
        field[0][i] = sv if sm == 0 else field[1][i]
        field[ny - 1][i] = nv if nm == 0 else field[ny - 2][i]


def step_explicit(cur: list[list[float]], nxt: list[list[float]],
                  nx: int, ny: int, alpha: float, dx: float, dy: float, dt: float) -> None:
    rx = alpha * dt / (dx * dx)
    ry = alpha * dt / (dy * dy)
    for j in range(1, ny - 1):
        for i in range(1, nx - 1):
            c = cur[j][i]
            lap = rx * (cur[j][i + 1] - 2.0 * c + cur[j][i - 1]) + ry * (
                cur[j + 1][i] - 2.0 * c + cur[j - 1][i]
            )
            nxt[j][i] = c + lap
    for j in range(ny):
        nxt[j][0] = cur[j][0]
        nxt[j][nx - 1] = cur[j][nx - 1]
    for i in range(nx):
        nxt[0][i] = cur[0][i]
        nxt[ny - 1][i] = cur[ny - 1][i]


def simulate(nx: int, ny: int, alpha: float, dx: float, dy: float, dt: float,
             steps: int, bc: dict[str, tuple[int, float]],
             sources: list[tuple[int, int, float, str]]) -> list[list[float]]:
    cur = [[0.0 for _ in range(nx)] for _ in range(ny)]
    apply_boundary(cur, bc)
    nxt = [row[:] for row in cur]
    effective = [(i, j, p) for (i, j, p, _n) in sources if 0 <= i < nx and 0 <= j < ny]
    for _ in range(steps):
        step_explicit(cur, nxt, nx, ny, alpha, dx, dy, dt)
        for i, j, power in effective:
            nxt[j][i] += power * dt
        apply_boundary(nxt, bc)
        cur, nxt = nxt, cur
    return cur


def write_csv(path: Path, field: list[list[float]]) -> None:
    lines = [",".join(f"{v:.10f}" for v in row) for row in field]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8", newline="\n")


def main() -> None:
    for name, (sources, note) in SCENARIOS.items():
        d = FIX / name
        d.mkdir(parents=True, exist_ok=True)
        spec = parse_spec(d / "grid_spec.txt")
        bc = parse_boundary(d / "boundary.txt")
        nx, ny = int(spec["nx"]), int(spec["ny"])
        alpha, dx, dy, dt = (float(spec[k]) for k in ("alpha", "dx", "dy", "dt"))
        steps = int(spec["steps"])

        src_lines = ["# i j power name"]
        for i, j, power, sname in sources:
            src_lines.append(f"{i} {j} {power:g} {sname}")
        (d / "sources.txt").write_text("\n".join(src_lines) + "\n", encoding="utf-8", newline="\n")

        field = simulate(nx, ny, alpha, dx, dy, dt, steps, bc, sources)
        write_csv(d / "reference.csv", field)

        (d / "README_SLOT.txt").write_text(
            f"fixture slot {name}: 已接线（scripts/gen_oob_scenarios.py）\n{note}\n",
            encoding="utf-8", newline="\n",
        )
        legal = [s for s in sources if 0 <= s[0] < nx and 0 <= s[1] < ny]
        oob = [s for s in sources if s not in legal]
        print(f"{name}: nx={nx} ny={ny} legal={len(legal)} oob={len(oob)} "
              f"reference rows={len(field)}")


if __name__ == "__main__":
    main()
