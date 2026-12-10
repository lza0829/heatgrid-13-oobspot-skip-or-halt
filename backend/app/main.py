"""
热格控制面：常规观测页只回 title/summary/lines/table/report/ok；
越界听边专题（13-oob）额外提供 /api/oob 全量裁定与 /api/policies 轴表，
/api/suite 的通关并表灯随听边翻面与截面终场严格同态。
"""

from __future__ import annotations

import os
from pathlib import Path
from typing import Any

from fastapi import Body, FastAPI, Query, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from harness import oob as oob_h
from harness import suite

ROOT = Path(os.environ.get("HEATGRID_ROOT", Path(__file__).resolve().parents[2]))

app = FastAPI(title="热格", version="0.1.0")
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.exception_handler(ValueError)
async def value_error_handler(_request: Request, exc: ValueError) -> JSONResponse:
    # 听边 token 无法归一化等输入错误返回 400，而不是伪装成 500/裁定异常。
    return JSONResponse(status_code=400, content={"ok": False, "detail": str(exc), "summary": str(exc)})


def ui_only(payload: dict) -> dict:
    out: dict[str, Any] = {
        "title": payload.get("title") or "",
        "summary": payload.get("summary") or "",
        "lines": list(payload.get("lines") or []),
    }
    if payload.get("table") is not None:
        out["table"] = payload["table"]
    if payload.get("report"):
        out["report"] = payload["report"]
    if "ok" in payload:
        out["ok"] = bool(payload["ok"])
    return out


def _policy_arg(query_policy: str | None, body: dict[str, Any] | None) -> str | None:
    """query ?policy= 优先，其次 JSON body 的 policy/edge/listen 字段。"""
    for candidate in (query_policy, (body or {}).get("policy"),
                       (body or {}).get("edge"), (body or {}).get("listen")):
        if candidate is not None and str(candidate).strip():
            return str(candidate)
    return None


def _suite_payload(policy: str | None) -> dict[str, Any]:
    view = suite.suite_view(policy)
    payload = ui_only(view)
    # 保留听边与两处独立终点的结构化结论，供控制面/核验脚本直接消费。
    payload["policy"] = view.get("policy")
    payload["policy_axis"] = view.get("policy_axis")
    payload["oob"] = view.get("oob")
    return payload


@app.get("/api/health")
def health():
    return ui_only(
        {
            "title": "健康",
            "summary": "热格控制面可用",
            "lines": ["二维热传导格网观测就绪", f"越界听边选择文件：{oob_h.SELECTOR}"],
            "ok": True,
        }
    )


@app.get("/api/grid")
def api_grid():
    return ui_only(suite.catalog_view())


@app.post("/api/profile")
def api_profile():
    return ui_only(suite.run_solve())


@app.get("/api/error")
def api_error():
    return ui_only(suite.error_view())


@app.get("/api/boundary")
def api_boundary():
    return ui_only(suite.boundary_view())


@app.get("/api/sources")
def api_sources(
    fixture: str | None = Query(default=None, description="夹具名，如 oob_one_legal"),
    policy: str | None = Query(default=None, description="oob_skip / oob_halt 或中文轴名"),
):
    return ui_only(suite.sources_view(fixture=fixture, policy=policy))


@app.post("/api/memory")
def api_memory():
    return ui_only(suite.asan_view())


@app.get("/api/suite")
def api_suite_get(policy: str | None = Query(default=None)):
    return _suite_payload(policy)


@app.post("/api/suite")
def api_suite_post(
    policy: str | None = Query(default=None),
    body: dict[str, Any] | None = Body(default=None),
):
    return _suite_payload(_policy_arg(policy, body))


@app.get("/api/oob")
def api_oob_get(policy: str | None = Query(default=None)):
    """越界听边合取裁定：两笔越界夹具 + 邻签双槽的两处独立终点。"""
    return suite.oob_view(policy)


@app.post("/api/oob")
def api_oob_post(
    policy: str | None = Query(default=None),
    body: dict[str, Any] | None = Body(default=None),
):
    return suite.oob_view(_policy_arg(policy, body))


@app.post("/api/oob/verify")
def api_oob_verify(run_asan: bool = Query(default=False)):
    """翻面双档 + 全合法对照 + 可选 ASan 矩阵的全量自检（等价 python -m harness.oob --verify）。"""
    return oob_h.verify_edges(run_asan=run_asan)


@app.get("/api/policies")
def api_policies():
    """列出可切换听边轴与当前 active.txt 选择（只暴露轴名与 slug，不含解法）。"""
    pol_dir = ROOT / "harness" / "policies"
    axes: dict[str, str] = {}
    if pol_dir.is_dir():
        for axes_file in sorted(pol_dir.glob("*/axes.txt")):
            slug = axes_file.parent.name
            axis = ""
            for raw in axes_file.read_text(encoding="utf-8").splitlines():
                line = raw.strip()
                if line.startswith("axis"):
                    axis = line[4:].strip()
                    break
            axes[slug] = axis
    active = ""
    if oob_h.SELECTOR.is_file():
        for raw in oob_h.SELECTOR.read_text(encoding="utf-8").splitlines():
            line = raw.strip()
            if line and not line.startswith("#"):
                active = line.removeprefix("axis").strip()
                break
    return {
        "active": active or oob_h.SKIP,
        "oob_edges": [
            {"slug": oob_h.SKIP, "axis": axes.get(oob_h.SKIP, "越界：仍交场"),
             "meaning": "越界处剔除不进场，其余合法热斑推进后必须交出过帽终场，清单显示越界处未计入"},
            {"slug": oob_h.HALT, "axis": axes.get(oob_h.HALT, "整场拒"),
             "meaning": "任一越界热斑即整场拒交：无合法终场，帽内与并表灯灭，清单不写成成功落地"},
        ],
        "axes": axes,
    }


@app.post("/api/dual")
def api_dual():
    return ui_only(suite.dual_slot_view())


@app.post("/api/batch")
def api_batch():
    return ui_only(suite.batch_fields_view())


@app.get("/api/guide")
def api_guide():
    return ui_only(suite.guide_view())
