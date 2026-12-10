#include "heatgrid/boundary.hpp"
#include "heatgrid/error_metric.hpp"
#include "heatgrid/grid.hpp"
#include "heatgrid/oob_policy.hpp"
#include "heatgrid/source_term.hpp"
#include "heatgrid/stepper.hpp"

#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <iostream>
#include <stdexcept>
#include <string>
#include <vector>

using namespace heatgrid;

static GridSpec load_spec(const std::string& path) {
  GridSpec s;
  std::ifstream in(path);
  if (!in) throw std::runtime_error("cannot open spec: " + path);
  std::string key;
  while (in >> key) {
    if (key == "nx") in >> s.nx;
    else if (key == "ny") in >> s.ny;
    else if (key == "dx") in >> s.dx;
    else if (key == "dy") in >> s.dy;
    else if (key == "alpha") in >> s.alpha;
    else if (key == "dt") in >> s.dt;
    else if (key == "steps") in >> s.steps;
  }
  if (s.nx < 2 || s.ny < 2 || s.steps < 0) {
    throw std::runtime_error("invalid grid spec: nx/ny must be >= 2 and steps >= 0");
  }
  return s;
}

// 输出越界审计的机器可读标量与逐条事实行。
static void print_audit(const OobAudit& audit) {
  std::cout << "OOB_POLICY=" << oob_policy_slug(audit.policy) << "\n";
  std::cout << "OOB_POLICY_AXIS=" << oob_policy_axis(audit.policy) << "\n";
  std::cout << "SOURCE_TOTAL=" << audit.total() << "\n";
  std::cout << "SOURCE_VALID=" << audit.valid_count() << "\n";
  std::cout << "SOURCE_DROPPED=" << audit.dropped_count() << "\n";
  for (const SourceValidity& v : audit.items) {
    std::cout << "SRC=" << v.index << "|" << v.i << "|" << v.j << "|" << v.power
              << "|" << v.verdict << "\n";
  }
}

int main(int argc, char** argv) {
  try {
    if (argc < 6) {
      std::cerr << "usage: heat_solve <spec> <boundary> <sources> <reference.csv|-> "
                   "<out.csv> [err_cap] [oob_policy]\n";
      return 2;
    }
    const std::string spec_path = argv[1];
    const std::string bc_path = argv[2];
    const std::string src_path = argv[3];
    const std::string ref_path = argv[4];
    const std::string out_path = argv[5];
    const double err_cap = argc >= 7 ? std::stod(argv[6]) : 1e-3;
    const std::string policy_token = argc >= 8 ? argv[7] : "";

    const OobPolicy policy = resolve_oob_policy(policy_token);

    GridSpec spec = load_spec(spec_path);
    BoundarySpec bc = load_boundary(bc_path);
    auto sources = load_sources(src_path);
    OobAudit audit = audit_sources(sources, spec.nx, spec.ny, policy);
    const std::string manifest_path = out_path + ".manifest.json";

    print_audit(audit);

    // ---- 听边「整场拒」：只要有一处越界，整场不推进、不写合法终场 ----
    if (policy == OobPolicy::HaltRejectAll && audit.has_oob()) {
      for (SourceValidity& v : audit.items) v.counted = false;
      std::remove(out_path.c_str());  // 清掉同路径上一轮的旧终场，防串场误判
      const std::string mf =
          write_oob_manifest(manifest_path, audit, "rejected_oob_halt", "", spec.nx, spec.ny);

      std::cout << "OOB_REJECT=1\n";
      std::cout << "TERMINAL=0\n";
      std::cout << "STATUS=rejected_oob_halt\n";
      std::cout << "OK=0\n";
      std::cout << "MAX_ABS_ERR=\n";
      std::cout << "ERR_CAP=" << err_cap << "\n";
      if (!mf.empty()) std::cout << "MANIFEST=" << mf << "\n";
      for (const SourceValidity& v : audit.items) {
        if (!v.in_grid) {
          std::cout << "LINE=越界热斑 (" << v.i << "," << v.j << ") " << v.name
                    << " 落在格网 " << spec.nx << "x" << spec.ny
                    << " 外：按 oob_halt 整场拒交，本场无合法终场、无有效贡献\n";
        }
      }
      std::cout << "LINE=听边=oob_halt（整场拒）：越界 " << audit.dropped_count()
                << " 处，合法热斑 " << audit.valid_count() << " 处一并不予落地\n";
      return 1;
    }

    // ---- 交场档（oob_skip，或 halt 下坐标全合法的对照场）----
    // 越界处不得进场：只把坐标合法的源交给推进器。
    std::vector<SourceItem> effective;
    effective.reserve(audit.valid_indices.size());
    for (int idx : audit.valid_indices) effective.push_back(sources[static_cast<std::size_t>(idx)]);
    for (SourceValidity& v : audit.items) v.counted = v.in_grid;

    Field cur = make_uniform(spec, 0.0);
    apply_boundary(cur, bc);
    Field nxt = cur;

    for (int t = 0; t < spec.steps; ++t) {
      step_explicit(cur, nxt, spec);
      apply_sources(nxt, effective, spec.dt);
      apply_boundary(nxt, bc);
      cur.data.swap(nxt.data);
    }

    save_csv_field(cur, out_path);

    SolveReport rep;
    rep.err_cap = err_cap;
    bool compared = false;
    if (!ref_path.empty() && ref_path != "-") {
      Field ref = load_csv_field(ref_path, spec.nx, spec.ny);
      rep = compare_to_reference(cur, ref, err_cap);
      compared = true;
    } else {
      rep.ok = true;
      rep.summary = "无参考表：终场已交出，未做帽对照";
      rep.lines.push_back("参考表缺省（-），跳过误差帽对照");
    }

    const std::string mf =
        write_oob_manifest(manifest_path, audit, "delivered", out_path, spec.nx, spec.ny);

    std::cout << "OOB_REJECT=0\n";
    std::cout << "TERMINAL=1\n";
    std::cout << "STATUS=delivered\n";
    std::cout << "REF_COMPARE=" << (compared ? 1 : 0) << "\n";
    std::cout << "OK=" << (rep.ok ? 1 : 0) << "\n";
    std::cout << "MAX_ABS_ERR=" << rep.max_abs_err << "\n";
    std::cout << "ERR_CAP=" << rep.err_cap << "\n";
    std::cout << "SUMMARY=" << rep.summary << "\n";
    if (!mf.empty()) std::cout << "MANIFEST=" << mf << "\n";
    for (const auto& line : rep.lines) {
      std::cout << "LINE=" << line << "\n";
    }
    for (const SourceValidity& v : audit.items) {
      if (v.in_grid) {
        std::cout << "LINE=有效热斑 (" << v.i << "," << v.j << ") 功率 " << v.power << " "
                  << v.name << "：计入推进贡献\n";
      } else {
        std::cout << "LINE=越界热斑 (" << v.i << "," << v.j << ") " << v.name
                  << " 落在格网 " << spec.nx << "x" << spec.ny
                  << " 外：按 oob_skip 剔除，未计入有效贡献\n";
      }
    }
    if (audit.has_oob()) {
      std::cout << "LINE=听边=oob_skip（越界仍交场）：剔除越界 " << audit.dropped_count()
                << " 处，其余 " << audit.valid_count() << " 处合法热斑推进并交出终场\n";
    } else {
      std::cout << "LINE=坐标全合法：叠加规矩照旧，共 " << audit.total() << " 处热斑\n";
    }
    return rep.ok ? 0 : 1;
  } catch (const std::exception& e) {
    std::cerr << "error: " << e.what() << "\n";
    return 3;
  }
}
