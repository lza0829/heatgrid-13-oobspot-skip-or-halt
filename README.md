# 热格（heatgrid）

二维热传导有限差分求解器观测底座。端口：观测页 `9900`，控制面 `14900`。

```bash
docker compose down -v
docker compose up -d --build
```

打开 http://127.0.0.1:9900

## 越界热斑听边（13-oob）

热斑坐标落在格网外时，提供两条互斥、可翻面的听边（轴定义见 `harness/policies/<slug>/axes.txt`，当前选择见 `harness/policies/active.txt`，缺省 `oob_skip`）：

- `oob_skip`（越界：仍交场，默认）：越界处剔除、`manifest` 标 `counted=false` 不进场；其余合法热斑推进后必须交出过帽终场。`oob_one_legal` 只计入 `(8,8)`、剔除 `(16,5)`；`oob_both` 有效集合为空，仍给出与无热斑推进一致的终场。
- `oob_halt`（整场拒）：任一越界热斑即整场拒交——无合法终场 CSV，清单状态 `rejected_oob_halt`、计入集合为空，通关并表灯对越界场次灭；坐标全合法的场次（根基准、`alt_dual_spot`、`cold_west`、邻签双槽）在两档下都保持绿。

翻面后同一夹具「有无合法终场」严格对调；截面终场终点与热斑有效集合终点分别裁定、按听边对齐，通关并表灯与截面终场同态。

```bash
# 一键总自检：11 个确定性单测 + 双档翻面/对照/邻场不串 + ASan 访存矩阵
bash scripts/verify_oob.sh            # 加 --no-asan 可跳过访存矩阵
bash scripts/run_oob.sh oob_skip       # 单档矩阵（输出 OOB_MATRIX_OK 与 OOB_SUITE_LIGHT）
bash scripts/run_oob.sh oob_halt
python3 -m harness.oob --verify        # 等价的 Python 入口（--json 出结构化报告）
```

切换听边的优先级：显式参数/API `?policy=` → 环境变量 `HEATGRID_OOB_POLICY`（或 `HEATGRID_POLICY`/`OOB_POLICY`/`HEATGRID_LISTEN_EDGE`）→ `HEATGRID_POLICY_FILE` → `harness/policies/active.txt` → 默认 `oob_skip`；C++ 求解器第 8 个参数也可直接传 slug 或中文轴名。

控制面：`GET /api/policies` 轴表；`GET|POST /api/oob?policy=oob_skip|oob_halt` 两处终点全量裁定；`GET|POST /api/suite?policy=...` 十项并表（含越界截面终场、有效清单、邻场不串、越界并表灯）；`GET /api/sources?fixture=oob_one_legal&policy=...` 逐处坐标判定与计入预演；`POST /api/oob/verify?run_asan=false` 全量自检。前端「越界听边」页（`/oob`）可直接翻面看四盏终点/并表灯。
