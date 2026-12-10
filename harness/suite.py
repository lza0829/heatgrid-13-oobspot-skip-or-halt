# -*- coding: utf-8 -*-
"""热格观测合取：编译求解、误差对照、内存体检，只产出可展示字段。"""

from __future__ import annotations

import os
import re
import subprocess
from pathlib import Path
from typing import Any

ROOT = Path(os.environ.get("HEATGRID_ROOT", "/app"))
FIX = ROOT / "data" / "fixtures"
RUNS = ROOT / "data" / "runs"
SCRIPTS = ROOT / "scripts"
BUILD = ROOT / "build"


def _read_text(path: Path) -> str:
    return path.read_text(encoding="utf-8") if path.exists() else ""


def _err_cap() -> float:
    raw = _read_text(FIX / "err_cap.txt").strip() or "0.001"
    return float(raw)


def _ensure_built() -> dict[str, Any]:
    normal = BUILD / "normal" / "heat_solve"
    asan = BUILD / "asan" / "heat_solve"
    if normal.exists() and asan.exists():
        return {"ok": True, "summary": "求解器已就绪", "lines": [str(normal), str(asan)]}
    script = SCRIPTS / "build_solver.sh"
    proc = subprocess.run(
        ["bash", str(script)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=600,
    )
    lines = [ln for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()][-12:]
    ok = proc.returncode == 0 and normal.exists() and asan.exists()
    return {
        "ok": ok,
        "summary": "编译完成" if ok else "编译未通过",
        "lines": lines or ["无编译输出"],
    }


def _parse_solve_stdout(text: str) -> dict[str, Any]:
    ok = None
    max_err = None
    cap = None
    summary = ""
    lines: list[str] = []
    for ln in text.splitlines():
        if ln.startswith("OK="):
            ok = ln.split("=", 1)[1].strip() == "1"
        elif ln.startswith("MAX_ABS_ERR="):
            try:
                max_err = float(ln.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif ln.startswith("ERR_CAP="):
            try:
                cap = float(ln.split("=", 1)[1].strip())
            except ValueError:
                pass
        elif ln.startswith("SUMMARY="):
            summary = ln.split("=", 1)[1].strip()
        elif ln.startswith("LINE="):
            lines.append(ln.split("=", 1)[1].strip())
    return {
        "ok": ok,
        "max_abs_err": max_err,
        "err_cap": cap,
        "summary": summary,
        "lines": lines,
    }


def run_solve(bin_path: Path | None = None) -> dict[str, Any]:
    RUNS.mkdir(parents=True, exist_ok=True)
    build = _ensure_built()
    if not build["ok"]:
        return {
            "title": "截面读数",
            "summary": "求解器未就绪，无法推进",
            "lines": build["lines"],
            "ok": False,
        }
    bin_path = bin_path or (BUILD / "normal" / "heat_solve")
    out_csv = RUNS / "out.csv"
    cap = _err_cap()
    proc = subprocess.run(
        [
            str(bin_path),
            str(FIX / "grid_spec.txt"),
            str(FIX / "boundary.txt"),
            str(FIX / "sources.txt"),
            str(FIX / "reference.csv"),
            str(out_csv),
            str(cap),
        ],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=120,
    )
    parsed = _parse_solve_stdout(proc.stdout)
    lines = list(parsed["lines"])
    if proc.stderr.strip():
        lines.extend([ln for ln in proc.stderr.splitlines() if ln.strip()][-6:])
    if parsed["ok"] is None:
        ok = proc.returncode == 0
    else:
        ok = bool(parsed["ok"]) and proc.returncode in (0, 1)
    summary = parsed["summary"] or ("推进完成" if ok else "推进失败")
    return {
        "title": "截面读数",
        "summary": summary,
        "lines": lines
        or [
            f"退出码 {proc.returncode}",
            f"输出表 {out_csv.name}" if out_csv.exists() else "未见输出表",
        ],
        "ok": ok,
        "max_abs_err": parsed.get("max_abs_err"),
        "err_cap": parsed.get("err_cap") or cap,
        "table": _profile_table(out_csv),
    }


def _profile_table(csv_path: Path) -> dict[str, Any] | None:
    if not csv_path.exists():
        return None
    rows_raw = [ln.strip() for ln in csv_path.read_text(encoding="utf-8").splitlines() if ln.strip()]
    if not rows_raw:
        return None
    # Mid-row sample for display (not a raw dump of whole field)
    mid = rows_raw[len(rows_raw) // 2].split(",")
    sample = mid[:: max(1, len(mid) // 8)][:8]
    headers = [f"列{i + 1}" for i in range(len(sample))]
    pretty = [f"{float(x):.4f}" for x in sample]
    return {"headers": headers, "rows": [pretty]}


def catalog_view() -> dict[str, Any]:
    names = [ln.strip() for ln in _read_text(FIX / "scenario_names.txt").splitlines() if ln.strip()]
    spec = _read_text(FIX / "grid_spec.txt").strip().splitlines()
    lines = names or ["基准场景"]
    lines.extend(spec[:6])
    return {
        "title": "场次装载",
        "summary": "当前装载基准热斑场次与格网尺寸",
        "lines": lines,
        "ok": True,
        "table": {
            "headers": ["项", "值"],
            "rows": [[k, v] for ln in spec if " " in ln for k, v in [ln.split(None, 1)]],
        },
    }


def error_view() -> dict[str, Any]:
    result = run_solve()
    max_err = result.get("max_abs_err")
    cap = result.get("err_cap") or _err_cap()
    ok = bool(result.get("ok")) and max_err is not None and max_err <= float(cap)
    lines = [
        f"最大绝对误差 {max_err if max_err is not None else '未知'}",
        f"误差帽 {cap}",
    ]
    lines.extend(result.get("lines") or [])
    return {
        "title": "帽内校核",
        "summary": "误差压在帽内" if ok else "误差超帽或求解未完成",
        "lines": lines[:10],
        "ok": ok,
    }


def boundary_view() -> dict[str, Any]:
    rows = []
    for ln in _read_text(FIX / "boundary.txt").splitlines():
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split()
        if len(parts) >= 2:
            edge, mode = parts[0], parts[1]
            val = parts[2] if len(parts) > 2 else "—"
            edge_cn = {"west": "西", "east": "东", "south": "南", "north": "北"}.get(edge, edge)
            mode_cn = {"fixed": "定值", "insulate": "绝热"}.get(mode, mode)
            rows.append([edge_cn, mode_cn, val])
    return {
        "title": "边壁设定",
        "summary": "四边壁条件已装载",
        "lines": [f"{a}边 · {b} · {c}" for a, b, c in rows],
        "ok": len(rows) >= 4,
        "table": {"headers": ["边", "方式", "值"], "rows": rows},
    }


def sources_view(fixture: str | Path | None = None, policy: str | None = None) -> dict[str, Any]:
    """热斑清单。

    缺省读取根基准场次（保持原页面契约）；传入 ``fixture``（如 ``oob_one_legal``）
    时按当前听边逐处给出坐标是否在格网内、以及该听边下是否计入有效贡献。
    权威计入集合以 ``/api/oob`` 的清单 manifest 裁定为准，这里是装载侧预演。
    """
    if fixture is None:
        src_dir = FIX
        label = "根基准场次"
        pol = None
    else:
        src_dir = Path(fixture)
        if not src_dir.is_absolute():
            src_dir = FIX / str(fixture)
        label = src_dir.name
        if not (src_dir / "sources.txt").is_file():
            return {
                "title": "热斑清单",
                "summary": f"夹具 {label} 缺少 sources.txt",
                "lines": [str(src_dir)],
                "ok": False,
            }
        try:
            from harness import oob as oob_h
        except ImportError:
            from . import oob as oob_h  # type: ignore
        pol = oob_h.resolve_policy(policy)
        spec = oob_h.read_grid_spec(src_dir)
        nx, ny = int(spec["nx"]), int(spec["ny"])

    rows = []
    raw_lines = _read_text(src_dir / "sources.txt").splitlines()
    parsed_sources: list[tuple[int, int]] = []
    for ln in raw_lines:
        stripped = ln.strip()
        if stripped and not stripped.startswith("#"):
            parts0 = stripped.split()
            if len(parts0) >= 2 and _is_int_pair(parts0):
                parsed_sources.append((int(parts0[0]), int(parts0[1])))
    any_oob = pol is not None and any(not (0 <= ii < nx and 0 <= jj < ny)
                                      for ii, jj in parsed_sources)
    for ln in raw_lines:
        ln = ln.strip()
        if not ln or ln.startswith("#"):
            continue
        parts = ln.split(None, 3)
        if len(parts) >= 3:
            name = parts[3] if len(parts) > 3 else "热源"
            if pol is None:
                rows.append([parts[0], parts[1], parts[2], name])
            else:
                try:
                    ii, jj = int(parts[0]), int(parts[1])
                except ValueError:
                    continue
                in_grid = 0 <= ii < nx and 0 <= jj < ny
                if pol == "oob_halt" and any_oob:
                    counted = "整场拒：不计入"
                elif in_grid:
                    counted = "有效：计入推进"
                else:
                    counted = "越界：剔除未计入" if pol == "oob_skip" else "越界：整场拒"
                rows.append([parts[0], parts[1], parts[2], name,
                             "格网内" if in_grid else "格网外", counted])
    if pol is None:
        return {
            "title": "热斑清单",
            "summary": f"已登记 {len(rows)} 处热斑" if rows else "无显式热斑",
            "lines": [f"({r[0]},{r[1]}) 功率 {r[2]} · {r[3]}" for r in rows] or ["本场次无点热斑"],
            "ok": True,
            "table": {"headers": ["列", "行", "功率", "名称"], "rows": rows} if rows else None,
        }
    axis = "整场拒" if pol == "oob_halt" else "越界：仍交场"
    return {
        "title": f"热斑清单·{label}",
        "summary": f"{label} 共 {len(rows)} 处热斑，当前听边={pol}（{axis}）",
        "lines": [f"({r[0]},{r[1]}) {r[3]} · {r[4]} · {r[5]}" for r in rows] or ["本场次无点热斑"],
        "ok": True,
        "policy": pol,
        "policy_axis": axis,
        "table": {"headers": ["列", "行", "功率", "名称", "坐标判定", "听边计入"], "rows": rows} if rows else None,
    }


def _is_int_pair(parts: list[str]) -> bool:
    try:
        int(parts[0]); int(parts[1])
        return True
    except (ValueError, IndexError):
        return False


def asan_view() -> dict[str, Any]:
    build = _ensure_built()
    if not build["ok"]:
        return {
            "title": "访存巡检",
            "summary": "求解器未编译，无法巡检",
            "lines": build["lines"],
            "ok": False,
        }
    RUNS.mkdir(parents=True, exist_ok=True)
    log = RUNS / "asan.log"
    script = SCRIPTS / "run_asan.sh"
    proc = subprocess.run(
        ["bash", str(script)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=600,
    )
    blob = (proc.stdout or "") + "\n" + (proc.stderr or "")
    if log.exists():
        blob += "\n" + log.read_text(encoding="utf-8", errors="replace")
    dirty = bool(
        re.search(
            r"ERROR: AddressSanitizer|heap-buffer-overflow|use-after-free|stack-buffer-overflow|LeakSanitizer"
            r"|REASON=real_sanitizer_error",
            blob,
            re.I,
        )
    )
    clean_mark = "ASAN_CLEAN=1" in (proc.stdout or "")
    ok = (not dirty) and (proc.returncode == 0 or clean_mark)
    lines = [ln for ln in blob.splitlines() if ln.strip()][-10:]
    if clean_mark:
        lines.append("内存体检标记：干净")
    recovered = [ln for ln in (proc.stdout or "").splitlines() if "RETRY_RECOVERED" in ln]
    lines.extend(recovered[-3:])
    return {
        "title": "访存巡检",
        "summary": "访存巡检通过" if ok else "访存巡检未通过",
        "lines": lines or ["无巡检输出"],
        "ok": ok,
    }


def dual_slot_view() -> dict[str, Any]:
    """邻签双槽：槽甲/槽乙各跑一圈，供对外不串互证。"""
    try:
        from harness import dual_slot as ds
    except ImportError:
        from . import dual_slot as ds  # type: ignore

    a = FIX / "slot_a_baseline"
    b = FIX / "slot_b_neighbor"
    if not a.exists() or not b.exists():
        return {
            "title": "邻签双槽",
            "summary": "双槽夹具未齐",
            "lines": [str(a), str(b)],
            "ok": False,
        }
    return ds.run_dual(a, b)


def batch_fields_view() -> dict[str, Any]:
    script = SCRIPTS / "run_batch_fields.sh"
    target = FIX / "batch_two_good_one_bad"
    proc = subprocess.run(
        ["bash", str(script), str(target)],
        cwd=str(ROOT),
        capture_output=True,
        text=True,
        timeout=600,
    )
    lines = [ln for ln in (proc.stdout + "\n" + proc.stderr).splitlines() if ln.strip()][-14:]
    return {
        "title": "多场次批跑",
        "summary": "批跑已落摘要" if proc.returncode == 0 else "批跑未完成",
        "lines": lines or ["无批跑输出"],
        "ok": proc.returncode == 0,
    }


def oob_view(policy: str | None = None) -> dict[str, Any]:
    """越界热斑听边（专题 13-oob）：两处独立终点 + 邻场不串的合取视图。

    返回里有两层 ``ok``：

    * ``conformance_ok`` —— solver 行为是否与当前听边一致（两档正确实现下都为真）；
    * ``ok`` —— 面向「通关并表灯」的产品灯态：``oob_skip`` 下两笔越界场次都交出
      合法终场且清单对齐时为真；``oob_halt`` 下越界场次按边拒交、没有合法终场，
      并表灯对越界场次必须为灭，故为假。翻面后该灯随终场有无对调。
    """
    try:
        from harness import oob as oob_h
    except ImportError:
        from . import oob as oob_h  # type: ignore

    pol = oob_h.resolve_policy(policy)
    try:
        matrix = oob_h.run_oob_matrix(pol)
    except Exception as exc:  # 裁定器异常不得伪装成过关
        return {
            "title": "越界听边",
            "summary": f"越界裁定执行异常：{exc}",
            "lines": [str(exc)],
            "ok": False,
            "policy": pol,
            "policy_axis": "整场拒" if pol == oob_h.HALT else "越界：仍交场",
            "conformance_ok": False,
            "slice_ok": False,
            "manifest_ok": False,
            "isolation_ok": False,
        }

    skip = pol == oob_h.SKIP
    light_ok = bool(matrix["ok"]) if skip else False

    rows = []
    for name in oob_h.OOB_FIXTURES:
        c = matrix["cases"][name]
        rows.append([
            name,
            "有合法终场" if c["terminal"] else "无合法终场（整场拒）",
            "、".join(f"({i},{j})" for i, j in c["counted_coords"]) or "空集",
            "、".join(f"({i},{j})" for i, j in c["dropped_coords"]) or "无",
            "与听边对上" if c["conformance_ok"] else "对不上",
        ])

    if skip:
        summary = matrix["summary"]
        report = (
            "听边=越界：仍交场：oob_one_legal 有终场且只剔除 (16,5) 越界处；"
            "oob_both 有效集合为空，仍给出与无热斑推进一致的终场；清单逐处标明越界未计入。"
        )
    else:
        summary = "听边=整场拒：两笔越界场次均无合法终场，帽内与通关并表灯对越界场次为灭"
        report = (
            "当前听边=整场拒：一旦出现越界热斑即不得有合法终场，清单状态 "
            "rejected_oob_halt、无计入贡献，未把场次写成已成功落地；"
            "翻回 oob_skip 后终场、有效清单与并表灯同时恢复。"
        )

    return {
        "title": "越界听边",
        "summary": summary,
        "lines": list(matrix["lines"]),
        "ok": light_ok,
        "report": report,
        "table": {
            "headers": ["越界场次", "截面有无终场", "有效计入集合", "越界未计集合", "两终点核对"],
            "rows": rows,
        },
        "policy": pol,
        "policy_axis": matrix["policy_axis"],
        "conformance_ok": bool(matrix["ok"]),
        "slice_terminal": matrix["slice_terminal"],
        "slice_ok": matrix["slice_ok"],
        "manifest_ok": matrix["manifest_ok"],
        "isolation_ok": matrix["isolation_ok"],
        "isolation": matrix["isolation"],
        "cases": matrix["cases"],
    }


def suite_view(policy: str | None = None) -> dict[str, Any]:
    grid = catalog_view()
    profile = run_solve()
    err = error_view()
    bc = boundary_view()
    src = sources_view()
    mem = asan_view()
    oob = oob_view(policy)

    pol = oob.get("policy")
    edge_label = oob.get("policy_axis") or ("整场拒" if pol == "oob_halt" else "越界：仍交场")
    # 两处独立终点分别成灯，且都按当前听边裁定；另有一盏“越界并表灯”与截面终场同态。
    oob_slice_ok = bool(oob.get("slice_ok"))
    oob_manifest_ok = bool(oob.get("manifest_ok"))
    oob_isolation_ok = bool(oob.get("isolation_ok"))
    oob_suite_light = bool(oob.get("ok"))

    checks = [
        ("场次装载", bool(grid.get("ok"))),
        ("截面读数", bool(profile.get("ok"))),
        ("帽内校核", bool(err.get("ok"))),
        ("边壁设定", bool(bc.get("ok"))),
        ("热斑清单", bool(src.get("ok"))),
        ("访存巡检", bool(mem.get("ok"))),
        (f"越界听边·截面终场（{edge_label}）", oob_slice_ok),
        (f"越界听边·有效清单（{edge_label}）", oob_manifest_ok),
        ("邻场热斑与截面不串", oob_isolation_ok),
        (f"越界通关并表灯（{edge_label}）", oob_suite_light),
    ]
    ok = all(v for _, v in checks)
    lines = [f"{name} · {'过关' if v else '未过'}" for name, v in checks]
    lines.append(f"当前越界听边：{pol}（{edge_label}）；翻面后越界终场与并表灯同步对调。")
    if pol == "oob_halt":
        lines.append("整场拒档：越界场次无合法终场属听边要求，故“越界通关并表灯”按规矩为灭；"
                     "其余六项基础检查与两处终点核对仍须过关。")
    return {
        "title": "通关并表",
        "summary": "各步并表均过关" if ok else "并表未齐，尚有未过项（越界听边翻面会改变越界灯态）",
        "lines": lines,
        "ok": ok,
        "policy": pol,
        "policy_axis": edge_label,
        "table": {
            "headers": ["步骤", "结果"],
            "rows": [[n, "过关" if v else "未过"] for n, v in checks],
        },
        "report": (
            "误差压在帽内、访存巡检干净；越界两处独立终点（截面终场、有效清单）"
            "均与当前听边对上，通关并表灯与截面有无终场严格同态，邻场双槽不串。"
            if ok else
            "基础六项须全绿；越界截面终场、有效清单、邻场不串按听边核对，"
            "且越界通关并表灯不得与截面有无终场拧巴——当前听边下越界灯态见上表。"
        ),
        "oob": {
            "policy": pol,
            "policy_axis": edge_label,
            "ok": oob_suite_light,
            "conformance_ok": oob.get("conformance_ok"),
            "slice_terminal": oob.get("slice_terminal"),
            "slice_ok": oob_slice_ok,
            "manifest_ok": oob_manifest_ok,
            "isolation_ok": oob_isolation_ok,
        },
    }


def guide_view() -> dict[str, Any]:
    return {
        "title": "使用须知",
        "summary": "沿顶栏步骤从场次装载走到通关并表；页面只给结论、编号事实与表，不甩原始结构包。",
        "lines": [
            "场次装载确认尺寸与场次名",
            "截面读数看中行抽样",
            "帽内校核确认误差压在帽内",
            "边壁设定与热斑清单对照装载表",
            "访存巡检须干净",
            "通关并表须全部过关",
        ],
        "ok": True,
    }
