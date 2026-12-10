# -*- coding: utf-8 -*-
"""越界热斑听边（专题 13-oob）：两处独立终点的唯一裁定入口。

两条听边与 solver 侧 ``heatgrid/oob_policy`` 使用同一套记号：

* ``oob_skip``（轴「越界：仍交场」）：越界热斑剔除、不得进场；其余合法
  热斑推进后必须交出合法终场；清单逐处标明越界者 ``counted=false``。
  两处皆越界时有效集合为空，终场必须与无热斑推进一致。
* ``oob_halt``（轴「整场拒」）：任一越界热斑出现即整场拒交，不写合法
  终场（输出 CSV 不存在），清单状态 ``rejected_oob_halt``、无任何计入
  贡献；坐标全合法的对照场不受影响、照常交场。

对外提供：

* :func:`resolve_policy` —— 显式参数 > 环境变量 > active.txt 选择文件 > 默认 skip；
* :func:`run_oob_case` —— 单夹具单听边跑求解器并核对两处终点；
* :func:`run_oob_matrix` —— 两个越界夹具 + 邻签双槽的合取裁定；
* :func:`verify_edges` —— 翻面双档对调、全合法对照、ASan 矩阵的自检；
* ``python -m harness.oob [--policy P] [--verify] [--json]`` 命令行。
"""

from __future__ import annotations

import argparse
import json
import math
import os
import subprocess
import sys
import uuid
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
FIX = ROOT / "data" / "fixtures"
RUNS = ROOT / "data" / "runs" / "oob"
SCRIPTS = ROOT / "scripts"
NORMAL_BIN = ROOT / "build" / "normal" / "heat_solve"
ASAN_BIN = ROOT / "build" / "asan" / "heat_solve"
SELECTOR = ROOT / "harness" / "policies" / "active.txt"

SKIP = "oob_skip"
HALT = "oob_halt"

OOB_FIXTURES = ("oob_one_legal", "oob_both")
SLOT_FIXTURES = ("slot_a_baseline", "slot_b_neighbor")
LEGAL_CONTROLS = (
    ("__root__", FIX),
    ("alt_dual_spot", FIX / "alt_dual_spot"),
    ("cold_west", FIX / "cold_west"),
    ("hotspot_center", FIX / "hotspot_center"),
    ("hotspot_nearwall", FIX / "hotspot_nearwall"),
)

# 与 C++ parse_oob_policy_token 对齐的别名（值一律归一化为 slug）。
_ALIASES: dict[str, str] = {}
for _a in (
    "oob_skip", "oob-skip", "oobskip", "skip", "oob:skip", "continue",
    "still", "deliver", "partial", "skip_oob", "oob_continue",
    "越界：仍交场", "越界:仍交场", "越界仍交场", "仍交场", "其余仍可交场",
    "越界后仍交场",
):
    _ALIASES[_a.lower().replace("：", ":").replace(" ", "")] = SKIP
for _a in (
    "oob_halt", "oob-halt", "oobhalt", "halt", "oob:halt", "reject",
    "abort", "deny", "refuse", "whole_reject", "reject_all",
    "整场拒", "整场拒交", "整场拒绝", "整场拒交本场", "拒交", "越界整场拒",
):
    _ALIASES[_a.lower().replace("：", ":").replace(" ", "")] = HALT


def normalize_policy(token: str) -> str:
    """把任意受支持的听边记号归一化为 ``oob_skip`` / ``oob_halt``。"""
    if token is None:
        raise ValueError("empty policy")
    key = str(token).strip().lower().replace("：", ":").replace(" ", "")
    if key in _ALIASES:
        return _ALIASES[key]
    # 容忍 "axis 整场拒" 之类的整行。
    if key.startswith("axis"):
        return normalize_policy(key[4:])
    raise ValueError(f"unknown oob policy: {token!r}")


def resolve_policy(value: str | None = None) -> str:
    """按优先级解析当前听边；无法识别的环境/文件记号被忽略，默认 skip。"""
    if value is not None and str(value).strip():
        return normalize_policy(value)
    for env_name in ("HEATGRID_OOB_POLICY", "HEATGRID_POLICY", "OOB_POLICY",
                     "HEATGRID_LISTEN_EDGE"):
        raw = os.environ.get(env_name)
        if raw and raw.strip():
            try:
                return normalize_policy(raw)
            except ValueError:
                pass
    policy_file = os.environ.get("HEATGRID_POLICY_FILE")
    candidates = [Path(policy_file)] if policy_file else []
    candidates.append(SELECTOR)
    candidates.append(Path("/workspace/harness/policies/active.txt"))
    for path in candidates:
        try:
            if path.is_file():
                for line in path.read_text(encoding="utf-8").splitlines():
                    line = line.strip()
                    if not line or line.startswith("#"):
                        continue
                    if line.startswith("axis"):
                        line = line[4:].strip()
                    try:
                        return normalize_policy(line)
                    except ValueError:
                        continue
        except OSError:
            continue
    return SKIP


def read_grid_spec(fixture: Path) -> dict[str, int | float]:
    spec: dict[str, int | float] = {
        "nx": 16, "ny": 16, "dx": 1.0, "dy": 1.0,
        "alpha": 0.2, "dt": 0.1, "steps": 20,
    }
    p = fixture / "grid_spec.txt"
    if p.is_file():
        for raw in p.read_text(encoding="utf-8", errors="replace").splitlines():
            parts = raw.split()
            if len(parts) >= 2 and parts[0] in spec:
                try:
                    spec[parts[0]] = int(parts[1]) if parts[0] in ("nx", "ny", "steps") else float(parts[1])
                except ValueError:
                    pass
    return spec


def parse_sources(fixture: Path) -> list[dict[str, Any]]:
    """读取 sources.txt，返回带 0 基序号的源记录（保留原始名称）。"""
    rows: list[dict[str, Any]] = []
    p = fixture / "sources.txt"
    if not p.is_file():
        return rows
    for idx, raw in enumerate(p.read_text(encoding="utf-8", errors="replace").splitlines()):
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        parts = line.split(None, 3)
        if len(parts) < 3:
            continue
        try:
            i, j, power = int(parts[0]), int(parts[1]), float(parts[2])
        except ValueError:
            continue
        name = parts[3].strip() if len(parts) > 3 else "热源"
        rows.append({"index": len(rows), "i": i, "j": j, "power": power, "name": name})
    return rows


def classify(rows: list[dict[str, Any]], nx: int, ny: int) -> list[dict[str, Any]]:
    for r in rows:
        r["in_grid"] = 0 <= r["i"] < nx and 0 <= r["j"] < ny
        r["verdict"] = "valid" if r["in_grid"] else "out_of_grid"
    return rows


def parse_stdout(text: str) -> dict[str, Any]:
    out: dict[str, Any] = {"scalars": {}, "src_lines": [], "line_facts": []}
    for ln in text.splitlines():
        if ln.startswith("SRC="):
            out["src_lines"].append(ln[4:])
        elif ln.startswith("LINE="):
            out["line_facts"].append(ln[5:])
        elif "=" in ln and not ln.startswith((" ", "\t")):
            key, _, val = ln.partition("=")
            if key in ("OK", "TERMINAL", "OOB_REJECT", "REF_COMPARE", "SOURCE_TOTAL",
                       "SOURCE_VALID", "SOURCE_DROPPED", "MAX_ABS_ERR", "ERR_CAP",
                       "OOB_POLICY", "STATUS", "MANIFEST", "SUMMARY"):
                out["scalars"][key] = val.strip()
    return out


def read_manifest(path: Path | str | None) -> dict[str, Any] | None:
    if not path:
        return None
    p = Path(path)
    if not p.is_file():
        return None
    try:
        return json.loads(p.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def read_csv_field(path: Path | str) -> list[list[float]] | None:
    p = Path(path)
    if not p.is_file():
        return None
    field: list[list[float]] = []
    try:
        text = p.read_text(encoding="utf-8", errors="replace")
    except OSError:
        # 并发裁定下产物可能刚被另一轮清理；按“无字段”处理，由上层判失败而非崩栈。
        return None
    for raw in text.splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        try:
            field.append([float(c) for c in line.split(",")])
        except ValueError:
            return None
    return field


def field_max_abs_diff(a: list[list[float]] | None, b: list[list[float]] | None) -> float | None:
    if a is None or b is None or len(a) != len(b):
        return None
    m = 0.0
    for ra, rb in zip(a, b):
        if len(ra) != len(rb) or len(ra) != len(rb):
            return None
        for x, y in zip(ra, rb):
            m = max(m, abs(x - y))
    return m


def resolve_bin(bin_path: str | Path | None = None, asan: bool = False) -> Path:
    if bin_path:
        return Path(bin_path)
    env = os.environ.get("HEATGRID_BIN")
    if env:
        return Path(env)
    return ASAN_BIN if asan else NORMAL_BIN


def ensure_built(bin_path: Path) -> None:
    if bin_path.exists():
        return
    script = SCRIPTS / "build_solver.sh"
    if not script.is_file():
        raise RuntimeError(f"求解器不存在且无构建脚本: {bin_path}")
    proc = subprocess.run(["bash", str(script)], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != 0 or not bin_path.exists():
        raise RuntimeError("构建求解器失败:\n" + (proc.stdout + proc.stderr)[-2000:])


def run_oob_case(
    fixture: str | Path,
    policy: str | None = None,
    *,
    bin_path: str | Path | None = None,
    out_name: str | None = None,
    out_dir: str | Path | None = None,
    asan: bool = False,
    timeout: int = 240,
) -> dict[str, Any]:
    """对单个夹具按指定听边跑一次求解，并独立核对两处终点。

    返回 dict 含 ``terminal``（截面有无合法终场）、``counted``/``dropped``
    有效集合、``conformance_ok``（是否与听边一致）、``ok``（同
    conformance_ok，供 UI 直接取）以及可展示的 ``summary``/``lines``。

    每次矩阵裁定使用独立 ``out_dir``（默认 ``data/runs/oob/matrix_<pid>_<hex>``
    的上层由 :func:`run_oob_matrix` 传入），保证并发的 API/CLI 裁定不会
    互相删除或覆盖同一输出。
    """
    fx = Path(fixture)
    if not fx.is_absolute():
        fx = FIX / fx
    pol = resolve_policy(policy)
    binp = resolve_bin(bin_path, asan=asan)
    ensure_built(binp)

    spec = read_grid_spec(fx)
    nx, ny = int(spec["nx"]), int(spec["ny"])
    cap_raw = (fx / "err_cap.txt").read_text(encoding="utf-8").strip() if (fx / "err_cap.txt").is_file() else "0.001"
    try:
        cap = float("".join(ch for ch in cap_raw if ch.isdigit() or ch in ".eE+-") or "0.001")
    except ValueError:
        cap = 1e-3

    rows = classify(parse_sources(fx), nx, ny)
    expected_oob = [r for r in rows if not r["in_grid"]]
    expected_legal = [r for r in rows if r["in_grid"]]

    target_dir = Path(out_dir) if out_dir is not None else RUNS
    target_dir.mkdir(parents=True, exist_ok=True)
    name = out_name or f"{fx.name}__{pol}"
    out_csv = target_dir / f"{name}.csv"
    manifest_sidecar = Path(str(out_csv) + ".manifest.json")
    for stale in (out_csv, manifest_sidecar):
        try:
            stale.unlink()
        except FileNotFoundError:
            pass

    ref_path = fx / "reference.csv"
    ref_arg = str(ref_path) if ref_path.is_file() else "-"
    cmd = [
        str(binp),
        str(fx / "grid_spec.txt"),
        str(fx / "boundary.txt"),
        str(fx / "sources.txt"),
        ref_arg,
        str(out_csv),
        repr(cap),
        pol,
    ]
    env = os.environ.copy()
    env["HEATGRID_OOB_POLICY"] = pol
    if asan:
        env.setdefault("ASAN_OPTIONS", "detect_leaks=1:halt_on_error=1")

    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                           timeout=timeout, env=env)
    parsed = parse_stdout(proc.stdout)
    sc = parsed["scalars"]
    manifest = read_manifest(sc.get("MANIFEST") or manifest_sidecar)
    produced = read_csv_field(out_csv)
    ref_field = read_csv_field(ref_path) if ref_path.is_file() else None
    csv_err = field_max_abs_diff(produced, ref_field)

    # ---- 终点一：截面有无合法终场（CSV 结构完整、数值有限）----
    terminal_csv = (
        produced is not None
        and len(produced) == ny
        and all(len(row) == nx and all(math.isfinite(v) for v in row) for row in produced)
    )
    terminal_reported = sc.get("TERMINAL") == "1" or (manifest or {}).get("terminal") is True
    rejected_reported = sc.get("OOB_REJECT") == "1" or (manifest or {}).get("status") == "rejected_oob_halt"
    terminal = bool(terminal_csv and terminal_reported and out_csv.is_file())

    # ---- 终点二：热斑有效集合按听边对上（以清单 JSON 为准，Python 独立分类复核）----
    man_sources = (manifest or {}).get("sources") or []
    man_counted = {
        (int(s.get("i")), int(s.get("j")))
        for s in man_sources if s.get("counted") is True
    }
    man_dropped = {
        (int(s.get("i")), int(s.get("j")))
        for s in man_sources if s.get("verdict") == "out_of_grid"
    }
    expect_legal_coords = {(r["i"], r["j"]) for r in expected_legal}
    expect_oob_coords = {(r["i"], r["j"]) for r in expected_oob}

    if pol == SKIP:
        expect_terminal = True
        expect_counted = expect_legal_coords
        expect_dropped = expect_oob_coords
        # skip 档即便全部越界，也必须给出与无热斑推进一致的终场；
        # 有参考表时终场须与参考（按剔除后集合生成）吻合。
        terminal_ok = terminal
        set_ok = man_counted == expect_counted and man_dropped == expect_dropped
        if ref_field is not None and csv_err is not None:
            field_ok = csv_err <= 1e-8
        else:
            field_ok = True
        reject_ok = not rejected_reported and sc.get("OOB_REJECT") == "0"
        conformance = terminal_ok and set_ok and field_ok and reject_ok and proc.returncode in (0, 1)
    else:  # HALT
        if expected_oob:
            # 出现越界：两笔都不得有合法终场，且不得有任何计入贡献。
            expect_terminal = False
            expect_counted = set()
            expect_dropped = expect_oob_coords
            terminal_ok = (not terminal) and (not out_csv.is_file()) and rejected_reported
            set_ok = man_counted == set() and man_dropped == expect_dropped
            field_ok = True
            reject_ok = proc.returncode != 0
            conformance = terminal_ok and set_ok and reject_ok
        else:
            # 坐标全合法对照：halt 没有触发理由，叠加规矩照旧、照常交场。
            expect_terminal = True
            expect_counted = expect_legal_coords
            expect_dropped = set()
            terminal_ok = terminal
            set_ok = man_counted == expect_legal_coords
            if ref_field is not None and csv_err is not None:
                field_ok = csv_err <= 1e-8
            else:
                field_ok = True
            conformance = terminal_ok and set_ok and field_ok and not rejected_reported

    counted_records = [r for r in rows if (r["i"], r["j"]) in man_counted]
    dropped_records = [r for r in rows if (r["i"], r["j"]) in expect_dropped]

    if pol == SKIP:
        if not expected_oob:
            summary = f"oob_skip：{len(rows)} 处坐标全合法，叠加照旧，终场已交出"
        elif expected_legal:
            summary = (f"oob_skip：越界 {len(expected_oob)} 处剔除未计入，"
                       f"合法 {len(expected_legal)} 处推进，终场已交出")
        else:
            summary = f"oob_skip：{len(expected_oob)} 处皆越界，有效热斑为空，终场与无热斑推进一致"
    elif expected_oob:
        summary = f"oob_halt：发现 {len(expected_oob)} 处越界热斑，整场拒交，无合法终场"
    else:
        summary = "oob_halt：坐标全合法，无越界触发，照常交场"

    lines = list(parsed["line_facts"])[-12:]
    checks = {
        "terminal_expected": expect_terminal,
        "terminal_actual": terminal,
        "terminal_ok": terminal_ok if pol == SKIP or expected_oob else terminal,
        "valid_set_ok": set_ok,
        "field_matches_reference": field_ok,
        "returncode": proc.returncode,
        "csv_max_abs_diff": csv_err,
        "manifest_present": manifest is not None,
    }
    return {
        "title": f"越界听边·{fx.name}",
        "fixture": fx.name,
        "fixture_path": str(fx),
        "policy": pol,
        "policy_axis": (manifest or {}).get("policy_axis") or (
            "整场拒" if pol == HALT else "越界：仍交场"),
        "ok": bool(conformance),
        "conformance_ok": bool(conformance),
        "summary": summary + ("（两处终点对上）" if conformance else "（终点对不上！）"),
        "lines": lines,
        "checks": checks,
        "terminal": terminal,
        "rejected": bool(rejected_reported and expected_oob and pol == HALT),
        "counted_coords": sorted(man_counted),
        "dropped_coords": sorted(expect_dropped),
        "counted_sources": counted_records,
        "dropped_sources": dropped_records,
        "source_rows": rows,
        "manifest": manifest,
        "out_csv": str(out_csv) if out_csv.is_file() else None,
        "csv_max_abs_diff": csv_err,
        "returncode": proc.returncode,
        "stderr_tail": (proc.stderr or "")[-800:],
    }


def _slot_isolation(slot_results: dict[str, dict[str, Any]]) -> dict[str, Any]:
    """邻场不串：槽甲/槽乙各自匹配自己的参考场，且两场确实不同。"""
    a = slot_results.get("slot_a_baseline")
    b = slot_results.get("slot_b_neighbor")
    detail: dict[str, Any] = {"ok": False}
    if not a or not b:
        detail["reason"] = "双槽结果缺失"
        return detail
    fa = read_csv_field(a["out_csv"]) if a.get("out_csv") else None
    fb = read_csv_field(b["out_csv"]) if b.get("out_csv") else None
    ra = read_csv_field(FIX / "slot_a_baseline" / "reference.csv")
    rb = read_csv_field(FIX / "slot_b_neighbor" / "reference.csv")
    err_a = field_max_abs_diff(fa, ra)
    err_b = field_max_abs_diff(fb, rb)
    cross_ab = field_max_abs_diff(fa, rb)  # 甲的截面 vs 乙的参考
    cross_ba = field_max_abs_diff(fb, ra)
    distinct = field_max_abs_diff(fa, fb)
    ok = (
        err_a is not None and err_b is not None
        and err_a <= 1e-8 and err_b <= 1e-8
        and cross_ab is not None and cross_ba is not None
        and cross_ab > 1e-6 and cross_ba > 1e-6
        and distinct is not None and distinct > 1e-6
    )
    detail.update({
        "ok": ok,
        "slot_a_vs_own_ref_maxerr": err_a,
        "slot_b_vs_own_ref_maxerr": err_b,
        "slot_a_vs_slot_b_ref_maxerr": cross_ab,
        "slot_b_vs_slot_a_ref_maxerr": cross_ba,
        "slot_a_vs_slot_b_field_maxdiff": distinct,
    })
    return detail


def run_oob_matrix(
    policy: str | None = None,
    *,
    include_slots: bool = True,
    bin_path: str | Path | None = None,
) -> dict[str, Any]:
    """按同一听边跑完两个越界夹具（及可选邻签双槽），汇总两处独立终点。"""
    pol = resolve_policy(policy)
    # 每次矩阵裁定独占输出目录：FastAPI 线程池可能并发处理 /api/oob、/api/suite，
    # CLI 与测试也可能同时在跑；共享固定文件名 + 启动时 unlink 会跨运行互删。
    run_dir = RUNS / f"matrix_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    run_dir.mkdir(parents=True, exist_ok=True)
    cases: dict[str, dict[str, Any]] = {}
    for name in OOB_FIXTURES:
        cases[name] = run_oob_case(FIX / name, pol, bin_path=bin_path, out_dir=run_dir)
    slots: dict[str, dict[str, Any]] = {}
    isolation: dict[str, Any] = {"ok": True, "skipped": True}
    if include_slots:
        for name in SLOT_FIXTURES:
            slots[name] = run_oob_case(FIX / name, pol, bin_path=bin_path, out_dir=run_dir)
        isolation = _slot_isolation(slots)

    slice_terminal = {name: bool(c["terminal"]) for name, c in cases.items()}
    manifest_aligned = all(c["conformance_ok"] for c in cases.values())
    slice_ok = all(
        (c["terminal"] if pol == SKIP else (not c["terminal"] and c["rejected"]))
        for c in cases.values()
    )
    isolation_ok = bool(isolation.get("ok"))
    ok = manifest_aligned and isolation_ok

    lines = [
        f"听边={pol}（{cases[OOB_FIXTURES[0]]['policy_axis']}）",
        f"截面终点 oob_one_legal：{'有合法终场' if slice_terminal['oob_one_legal'] else '无合法终场（拒交）'}",
        f"截面终点 oob_both：{'有合法终场' if slice_terminal['oob_both'] else '无合法终场（拒交）'}",
    ]
    for name in OOB_FIXTURES:
        c = cases[name]
        counted = "、".join(f"({i},{j})" for i, j in c["counted_coords"]) or "空集"
        dropped = "、".join(f"({i},{j})" for i, j in c["dropped_coords"]) or "无"
        lines.append(f"清单终点 {name}：计入 {counted}；越界未计 {dropped}")
    if include_slots:
        lines.append(
            f"邻签双槽不串：{'通过' if isolation_ok else '失败'} "
            f"(甲对己参考 err={isolation.get('slot_a_vs_own_ref_maxerr')}, "
            f"乙对己参考 err={isolation.get('slot_b_vs_own_ref_maxerr')})"
        )
    if ok:
        if pol == SKIP:
            lines.append("两处终点与听边对上：skip 档越界场次有合法终场，通关并表灯亮绿")
        else:
            lines.append("两处终点与听边对上：halt 档越界场次无合法终场，越界通关并表灯按规矩灭（裁定本身正确）")
    else:
        lines.append("两处终点与听边对不上：通关并表灯必须灭并排查")

    if pol == SKIP:
        summary = "越界仍交场：两笔越界场次终场与有效集合均按剔除规矩交出" if ok else "越界仍交场：存在终点对不上的场次"
    else:
        summary = "整场拒交：两笔越界场次均无合法终场、清单未写成落地" if ok else "整场拒交：存在应拒未拒或清单不符"

    return {
        "title": "越界听边合取",
        "policy": pol,
        "policy_axis": cases[OOB_FIXTURES[0]]["policy_axis"],
        "ok": ok,
        # 产品「通关并表灯」态：skip 下与截面终场同态（对上即亮）；
        # halt 下越界场次按边无终场，灯必须灭——即使裁定行为完全正确。
        "suite_light": bool(ok) if pol == SKIP else False,
        "summary": summary,
        "lines": lines,
        "run_dir": str(run_dir),
        "slice_terminal": slice_terminal,
        "slice_ok": slice_ok,
        "manifest_ok": manifest_aligned,
        "isolation_ok": isolation_ok,
        "isolation": isolation,
        "cases": cases,
        "slots": slots,
    }


def run_asan_matrix() -> dict[str, Any]:
    """跑 scripts/run_asan_matrix.sh（含 slot_*/oob_*/midrst_* 有参考表的夹具）。

    脚本自身对 ASan 运行时在个别 WSL2/容器内核上的启动抖动（裸段错误、无报告
    的信号风暴）做有限重试，并把每个用例【最终成功】的输出写入 asan_matrix.log；
    真实 sanitizer 报告在脚本内立即硬失败。这里只按同一契约复核标记与主日志。
    """
    script = SCRIPTS / "run_asan_matrix.sh"
    proc = subprocess.run(["bash", str(script)], cwd=str(ROOT),
                          capture_output=True, text=True, timeout=1200)
    log = RUNS.parent / "asan_matrix.log"
    retry_log = RUNS.parent / "asan_matrix_retry.log"
    main_log = log.read_text(encoding="utf-8", errors="replace") if log.is_file() else ""
    stdout = proc.stdout or ""
    blob = stdout + "\n" + (proc.stderr or "") + "\n" + main_log
    real_patterns = (
        "ERROR: AddressSanitizer", "heap-buffer-overflow",
        "use-after-free", "stack-buffer-overflow", "global-buffer-overflow",
        "LeakSanitizer", "error while loading shared libraries",
        "REASON=real_sanitizer_error", "REASON=case_failed_after_retries",
        "REASON=dirty_main_log", "REASON=build_failed",
    )
    dirty = any(k in blob for k in real_patterns)
    clean = "ASAN_MATRIX_CLEAN=1" in stdout and proc.returncode == 0 and not dirty
    recovered = [ln for ln in stdout.splitlines() if ln.startswith("RETRY_RECOVERED")]
    retry_detail = (
        retry_log.read_text(encoding="utf-8", errors="replace").splitlines()[-8:]
        if retry_log.is_file() else []
    )
    return {
        "ok": bool(clean),
        "returncode": proc.returncode,
        "marker": "ASAN_MATRIX_CLEAN=1" if clean else "ASAN_MATRIX_CLEAN=0",
        "runtime_glitch_retries_recovered": recovered,
        "retry_log_tail": retry_detail,
        "log_tail": [ln for ln in main_log.splitlines() if ln.strip()][-16:],
    }


def verify_edges(*, run_asan: bool = True) -> dict[str, Any]:
    """翻面双档自检：同一越界夹具在 skip/halt 下终场对调；全合法对照保持绿。"""
    report: dict[str, Any] = {"edges": {}, "controls": {}, "asan_matrix": None, "ok": False}

    skip_matrix = run_oob_matrix(SKIP)
    halt_matrix = run_oob_matrix(HALT)
    report["edges"][SKIP] = {
        "ok": skip_matrix["ok"],
        "slice_terminal": skip_matrix["slice_terminal"],
    }
    report["edges"][HALT] = {
        "ok": halt_matrix["ok"],
        "slice_terminal": halt_matrix["slice_terminal"],
    }

    # 翻面后有无终场必须严格对调。
    flip_toggle = (
        skip_matrix["slice_terminal"] == {"oob_one_legal": True, "oob_both": True}
        and halt_matrix["slice_terminal"] == {"oob_one_legal": False, "oob_both": False}
    )
    report["flip_toggle"] = flip_toggle

    # 全合法坐标对照：默认 skip 下全部帽内绿、有终场。
    control_dir = RUNS / f"controls_{os.getpid()}_{uuid.uuid4().hex[:8]}"
    control_dir.mkdir(parents=True, exist_ok=True)
    control_results = []
    controls_ok = True
    for label, path in LEGAL_CONTROLS:
        if not (path / "grid_spec.txt").is_file():
            continue
        if not (path / "reference.csv").is_file():
            continue
        r = run_oob_case(path, SKIP, out_name=f"control_{label.replace('__', '')}",
                         out_dir=control_dir)
        good = r["conformance_ok"] and r["terminal"]
        controls_ok = controls_ok and good
        control_results.append({
            "fixture": label, "ok": good, "terminal": r["terminal"],
            "max_abs_diff": r["csv_max_abs_diff"], "returncode": r["returncode"],
        })
    report["controls"] = {"ok": controls_ok, "cases": control_results}

    asan_ok = True
    if run_asan:
        am = run_asan_matrix()
        report["asan_matrix"] = am
        asan_ok = am["ok"]

    report["ok"] = bool(
        skip_matrix["ok"] and halt_matrix["ok"] and flip_toggle
        and controls_ok and asan_ok
    )
    return report


def _main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="越界热斑听边裁定与翻面自检")
    parser.add_argument("--policy", "-p", default=None,
                        help="oob_skip / oob_halt（也接受中文轴名）；缺省按环境/选择文件")
    parser.add_argument("--verify", action="store_true",
                        help="双档翻面 + 全合法对照 + ASan 矩阵全量自检")
    parser.add_argument("--no-asan", action="store_true", help="--verify 时跳过 ASan 矩阵")
    parser.add_argument("--json", action="store_true", help="输出 JSON")
    args = parser.parse_args(argv)

    if args.verify:
        rep = verify_edges(run_asan=not args.no_asan)
        if args.json:
            print(json.dumps(rep, ensure_ascii=False, indent=2))
        else:
            for edge, info in rep["edges"].items():
                print(f"[{edge}] ok={info['ok']} terminal={info['slice_terminal']}")
            print(f"flip_toggle={rep['flip_toggle']}")
            print(f"controls_ok={rep['controls']['ok']}")
            for c in rep["controls"]["cases"]:
                print(f"  control {c['fixture']}: ok={c['ok']} err={c['max_abs_diff']}")
            if rep["asan_matrix"]:
                print(f"asan_matrix_ok={rep['asan_matrix']['ok']} marker={rep['asan_matrix']['marker']}")
                for ln in rep["asan_matrix"]["log_tail"][-6:]:
                    print("  | " + ln)
            print("OOB_FLIP_CHECK=PASS" if rep["ok"] else "OOB_FLIP_CHECK=FAIL")
        return 0 if rep["ok"] else 1

    matrix = run_oob_matrix(args.policy)
    if args.json:
        print(json.dumps(matrix, ensure_ascii=False, indent=2, default=str))
    else:
        for ln in matrix["lines"]:
            print(ln)
        # OOB_MATRIX_OK=两处终点裁定是否与当前听边一致（两档正确实现下都可为 1）；
        # OOB_SUITE_LIGHT=通关并表灯态，翻面后随截面有无终场严格对调。
        print("OOB_MATRIX_OK=1" if matrix["ok"] else "OOB_MATRIX_OK=0")
        print("OOB_SUITE_LIGHT=1" if matrix["suite_light"] else "OOB_SUITE_LIGHT=0")
    return 0 if matrix["ok"] else 1


if __name__ == "__main__":
    sys.exit(_main())
