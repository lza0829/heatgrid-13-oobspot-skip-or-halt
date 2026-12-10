# -*- coding: utf-8 -*-
"""双槽邻签骨架：跑槽甲/槽乙两套夹具，供对外不串互证。题面勿点名本模块。

除了调用 scripts/run_dual_slot.sh 产出 data/runs/slot_a.csv / slot_b.csv，
本模块还独立把两份截面与各自 reference.csv 比对、并做交叉/互异校验，
避免脚本 ``|| true`` 把单槽失败吞成“双槽已跑完”。
"""
from __future__ import annotations

import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parents[1]
RUNS = ROOT / "data" / "runs"

_SLOT_TOL = 1e-8
_CROSS_GAP = 1e-6


def _oob_helpers():
    try:
        from harness import oob as oob_h  # type: ignore
    except ImportError:  # 直接以文件路径方式运行时的兜底
        try:
            import oob as oob_h  # type: ignore
        except ImportError:
            return None
    return oob_h


def verify_slot_artifacts(slot_a: Path, slot_b: Path) -> dict[str, Any]:
    """核对脚本产物：各槽对上自己的参考场，且邻场截面不得互串。"""
    oob_h = _oob_helpers()
    detail: dict[str, Any] = {"ok": False}
    if oob_h is None:
        detail["reason"] = "harness.oob 不可导入"
        return detail
    fa = oob_h.read_csv_field(RUNS / "slot_a.csv")
    fb = oob_h.read_csv_field(RUNS / "slot_b.csv")
    ra = oob_h.read_csv_field(Path(slot_a) / "reference.csv")
    rb = oob_h.read_csv_field(Path(slot_b) / "reference.csv")
    err_a = oob_h.field_max_abs_diff(fa, ra)
    err_b = oob_h.field_max_abs_diff(fb, rb)
    cross_ab = oob_h.field_max_abs_diff(fa, rb)   # 甲的截面 vs 乙的参考
    cross_ba = oob_h.field_max_abs_diff(fb, ra)   # 乙的截面 vs 甲的参考
    distinct = oob_h.field_max_abs_diff(fa, fb)  # 甲乙两场必须确实不同
    ok = (
        err_a is not None and err_b is not None
        and err_a <= _SLOT_TOL and err_b <= _SLOT_TOL
        and cross_ab is not None and cross_ba is not None
        and cross_ab > _CROSS_GAP and cross_ba > _CROSS_GAP
        and distinct is not None and distinct > _CROSS_GAP
    )
    detail.update({
        "ok": ok,
        "slot_a_vs_own_ref_maxerr": err_a,
        "slot_b_vs_own_ref_maxerr": err_b,
        "slot_a_vs_slot_b_ref_maxerr": cross_ab,
        "slot_b_vs_slot_a_ref_maxerr": cross_ba,
        "slot_a_vs_slot_b_field_maxdiff": distinct,
        "tolerance": _SLOT_TOL,
    })
    return detail


def run_dual(slot_a: Path, slot_b: Path) -> dict[str, Any]:
    slot_a = Path(slot_a)
    slot_b = Path(slot_b)
    script = ROOT / "scripts" / "run_dual_slot.sh"
    proc = subprocess.run(
        ["bash", str(script), str(slot_a), str(slot_b)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=300,
    )
    lines = [ln for ln in (proc.stdout + proc.stderr).splitlines() if ln.strip()][-12:]
    isolation = verify_slot_artifacts(slot_a, slot_b)
    ok = proc.returncode == 0 and bool(isolation.get("ok"))

    if isolation.get("ok"):
        summary = (
            f"双槽已跑完且不串：甲对己参考 err={isolation['slot_a_vs_own_ref_maxerr']:.2e}，"
            f"乙对己参考 err={isolation['slot_b_vs_own_ref_maxerr']:.2e}，"
            f"甲乙场互差 {isolation['slot_a_vs_slot_b_field_maxdiff']:.2e}"
        )
        rows = [
            ["槽甲→本槽参考", f"{isolation['slot_a_vs_own_ref_maxerr']:.3e}", "≤1e-8"],
            ["槽乙→本槽参考", f"{isolation['slot_b_vs_own_ref_maxerr']:.3e}", "≤1e-8"],
            ["甲截面→乙参考（串槽）", f"{isolation['slot_a_vs_slot_b_ref_maxerr']:.3e}", ">1e-6"],
            ["乙截面→甲参考（串槽）", f"{isolation['slot_b_vs_slot_a_ref_maxerr']:.3e}", ">1e-6"],
            ["甲场↔乙场互差", f"{isolation['slot_a_vs_slot_b_field_maxdiff']:.3e}", ">1e-6"],
        ]
    else:
        summary = "双槽脚本已执行，但产物/参考互证未通过" if proc.returncode == 0 else "双槽脚本未跑完"
        rows = [["互证", "未通过", str(isolation.get("reason") or "见明细")]]
    lines.extend([
        f"槽甲对己参考最大误差={isolation.get('slot_a_vs_own_ref_maxerr')}",
        f"槽乙对己参考最大误差={isolation.get('slot_b_vs_own_ref_maxerr')}",
        f"邻场互差={isolation.get('slot_a_vs_slot_b_field_maxdiff')}（须 >1e-6 防串）",
    ])
    return {
        "title": "双槽邻签",
        "summary": summary,
        "lines": lines,
        "ok": ok,
        "isolation": isolation,
        "table": {"headers": ["互证项", "实测", "判据"], "rows": rows},
    }
