#pragma once

#include "heatgrid/types.hpp"

#include <string>
#include <vector>

namespace heatgrid {

// 越界热斑听边：同一越界夹具的两档互斥处置。
//   SkipStillDeliver = oob_skip / 轴「越界：仍交场」：越界处剔除不进场，
//                       其余合法热斑照常推进，必须交出终场（无合法热斑时
//                       给出与无热斑推进一致的终场），清单标明越界处未计入。
//   HaltRejectAll    = oob_halt / 轴「整场拒」：一旦出现越界热斑，
//                       整场拒交，不写合法终场，帽内与并表同灭，清单不得
//                       把本场次写成成功落地。
enum class OobPolicy {
  SkipStillDeliver,
  HaltRejectAll,
};

struct SourceValidity {
  int index{0};          // 在 sources.txt 中的 0 基序号
  int i{0};              // 列坐标
  int j{0};              // 行坐标
  double power{0.0};
  std::string name;
  bool in_grid{false};   // 坐标是否落在 [0,nx) x [0,ny)
  std::string verdict;   // "valid" | "out_of_grid"
  bool counted{false};   // 本场实际是否计入推进贡献
};

struct OobAudit {
  OobPolicy policy{OobPolicy::SkipStillDeliver};
  std::vector<SourceValidity> items;
  std::vector<int> valid_indices;    // 坐标合法的源序号
  std::vector<int> dropped_indices;  // 越界源序号
  bool has_oob() const { return !dropped_indices.empty(); }
  int total() const { return static_cast<int>(items.size()); }
  int valid_count() const { return static_cast<int>(valid_indices.size()); }
  int dropped_count() const { return static_cast<int>(dropped_indices.size()); }
};

bool coordinate_in_grid(int i, int j, int nx, int ny);

// 解析听边记号，接受 slug / 英文别名 / axes.txt 中文轴名。无法识别时抛
// std::invalid_argument，由 main 统一报告。
OobPolicy parse_oob_policy_token(const std::string& token);

const char* oob_policy_slug(OobPolicy policy);   // "oob_skip" | "oob_halt"
const char* oob_policy_axis(OobPolicy policy);   // 与 harness/policies 轴文案一致

// 显式 CLI 记号优先；否则读环境变量 HEATGRID_OOB_POLICY / HEATGRID_POLICY /
// OOB_POLICY；再读听边选择文件（HEATGRID_POLICY_FILE 或仓库
// harness/policies/active.txt 的若干候选位置）；都没有时默认 oob_skip
// （保持历史「越界静默跳过、照常出终场」的行为）。
OobPolicy resolve_oob_policy(const std::string& explicit_token);

// 选择文件的实际路径（不存在返回空串）。
std::string oob_active_selector_path();

// 对装载的热斑做坐标审计；counted 初值按「该听边下是否会进场贡献」设置。
OobAudit audit_sources(const std::vector<SourceItem>& sources, int nx, int ny,
                       OobPolicy policy);

// 写机器可读清单 sidecar（<out>.manifest.json）。status 取
// "delivered" / "rejected_oob_halt"。成功返回写入路径，失败返回空串。
std::string write_oob_manifest(const std::string& manifest_path, const OobAudit& audit,
                              const std::string& status, const std::string& output_path,
                              int nx, int ny);

}  // namespace heatgrid
