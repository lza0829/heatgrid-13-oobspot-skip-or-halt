#include "heatgrid/oob_policy.hpp"

#include <cctype>
#include <cstdio>
#include <cstdlib>
#include <fstream>
#include <sstream>
#include <stdexcept>
#include <string>
#include <vector>

#if defined(__linux__)
#include <limits.h>
#include <unistd.h>
#endif

namespace heatgrid {

namespace {

std::string trim_ws(const std::string& s) {
  std::size_t b = 0;
  while (b < s.size() && std::isspace(static_cast<unsigned char>(s[b]))) ++b;
  std::size_t e = s.size();
  while (e > b && std::isspace(static_cast<unsigned char>(s[e - 1]))) --e;
  return s.substr(b, e - b);
}

// 归一化：去空白、ASCII 小写、全角冒号转半角。中文轴名由此可直接比较。
std::string normalize_token(std::string s) {
  s = trim_ws(s);
  std::string out;
  out.reserve(s.size());
  for (std::size_t k = 0; k < s.size(); ++k) {
    unsigned char ch = static_cast<unsigned char>(s[k]);
    if (ch == 0xEF && k + 2 < s.size() &&
        static_cast<unsigned char>(s[k + 1]) == 0xBC &&
        static_cast<unsigned char>(s[k + 2]) == 0x9A) {
      out.push_back(':');  // 全角冒号 ：U+FF1A -> ':'
      k += 2;
      continue;
    }
    if (std::isspace(ch)) continue;
    if (ch < 0x80) out.push_back(static_cast<char>(std::tolower(ch)));
    else out.push_back(static_cast<char>(ch));
  }
  return out;
}

bool token_in(const std::string& norm, const std::vector<const char*>& aliases) {
  for (const char* a : aliases) {
    if (norm == normalize_token(a)) return true;
  }
  return false;
}

std::string exe_dir() {
#if defined(__linux__)
  char buf[PATH_MAX];
  ssize_t n = ::readlink("/proc/self/exe", buf, sizeof(buf) - 1);
  if (n > 0) {
    buf[n] = '\0';
    std::string p(buf);
    std::size_t slash = p.find_last_of('/');
    return slash == std::string::npos ? "." : p.substr(0, slash);
  }
#endif
  return ".";
}

bool readable_file(const std::string& p) {
  std::ifstream in(p);
  return static_cast<bool>(in);
}

}  // namespace

bool coordinate_in_grid(int i, int j, int nx, int ny) {
  return i >= 0 && j >= 0 && i < nx && j < ny;
}

OobPolicy parse_oob_policy_token(const std::string& token) {
  const std::string n = normalize_token(token);
  if (n.empty()) {
    throw std::invalid_argument("empty oob policy token");
  }
  static const std::vector<const char*> kSkipAliases = {
      "oob_skip", "oob-skip", "oobskip", "skip", "oob:skip", "continue",
      "still", "deliver", "partial", "skip_oob", "oob_continue",
      "越界：仍交场", "越界:仍交场", "越界仍交场", "仍交场", "其余仍可交场",
      "越界后仍交场",
  };
  static const std::vector<const char*> kHaltAliases = {
      "oob_halt", "oob-halt", "oobhalt", "halt", "oob:halt", "reject",
      "abort", "deny", "refuse", "whole_reject", "reject_all",
      "整场拒", "整场拒交", "整场拒绝", "整场拒交本场", "拒交", "越界整场拒",
  };
  if (token_in(n, kSkipAliases)) return OobPolicy::SkipStillDeliver;
  if (token_in(n, kHaltAliases)) return OobPolicy::HaltRejectAll;
  throw std::invalid_argument("unknown oob policy: " + token);
}

const char* oob_policy_slug(OobPolicy policy) {
  return policy == OobPolicy::HaltRejectAll ? "oob_halt" : "oob_skip";
}

const char* oob_policy_axis(OobPolicy policy) {
  return policy == OobPolicy::HaltRejectAll ? "整场拒" : "越界：仍交场";
}

std::string oob_active_selector_path() {
  std::vector<std::string> candidates;
  if (const char* f = std::getenv("HEATGRID_POLICY_FILE")) {
    if (*f) candidates.emplace_back(f);
  }
  if (const char* root = std::getenv("HEATGRID_ROOT")) {
    if (*root) candidates.push_back(std::string(root) + "/harness/policies/active.txt");
  }
  const std::string dir = exe_dir();
  // <root>/build/normal|asan/heat_solve -> ../../harness/policies/active.txt
  candidates.push_back(dir + "/../../harness/policies/active.txt");
  candidates.push_back(dir + "/../harness/policies/active.txt");
  candidates.push_back("/workspace/harness/policies/active.txt");
  candidates.push_back("/app/harness/policies/active.txt");
  for (const auto& p : candidates) {
    if (readable_file(p)) return p;
  }
  return "";
}

OobPolicy resolve_oob_policy(const std::string& explicit_token) {
  if (!trim_ws(explicit_token).empty()) {
    return parse_oob_policy_token(explicit_token);
  }
  const char* env_names[] = {"HEATGRID_OOB_POLICY", "HEATGRID_POLICY", "OOB_POLICY",
                             "HEATGRID_LISTEN_EDGE"};
  for (const char* name : env_names) {
    const char* v = std::getenv(name);
    if (v && *v) {
      try {
        return parse_oob_policy_token(v);
      } catch (const std::exception&) {
        // 未知环境记号不致命：继续找选择文件/默认值。
      }
    }
  }
  const std::string sel = oob_active_selector_path();
  if (!sel.empty()) {
    std::ifstream in(sel);
    std::string line;
    while (std::getline(in, line)) {
      std::string t = trim_ws(line);
      if (t.empty() || t[0] == '#') continue;
      if (t.rfind("axis", 0) == 0) {
        t = trim_ws(t.substr(4));
      }
      try {
        return parse_oob_policy_token(t);
      } catch (const std::exception&) {
        // 选择文件内容无法识别则落到默认。
      }
    }
  }
  return OobPolicy::SkipStillDeliver;
}

OobAudit audit_sources(const std::vector<SourceItem>& sources, int nx, int ny,
                       OobPolicy policy) {
  OobAudit audit;
  audit.policy = policy;
  for (std::size_t k = 0; k < sources.size(); ++k) {
    const SourceItem& s = sources[k];
    SourceValidity v;
    v.index = static_cast<int>(k);
    v.i = s.i;
    v.j = s.j;
    v.power = s.power;
    v.name = s.name;
    v.in_grid = coordinate_in_grid(s.i, s.j, nx, ny);
    v.verdict = v.in_grid ? "valid" : "out_of_grid";
    // counted 由 main 按实际终点裁定后回填：拒交流程全 false；
    // 交场流程中所有坐标合法源都进入推进。
    v.counted = false;
    audit.items.push_back(v);
    if (v.in_grid) {
      audit.valid_indices.push_back(v.index);
    } else {
      audit.dropped_indices.push_back(v.index);
    }
  }
  return audit;
}

namespace {

std::string json_escape(const std::string& s) {
  std::string out;
  out.reserve(s.size() + 8);
  for (char ch : s) {
    unsigned char uc = static_cast<unsigned char>(ch);
    switch (ch) {
      case '"': out += "\\\""; break;
      case '\\': out += "\\\\"; break;
      case '\b': out += "\\b"; break;
      case '\f': out += "\\f"; break;
      case '\n': out += "\\n"; break;
      case '\r': out += "\\r"; break;
      case '\t': out += "\\t"; break;
      default:
        if (uc < 0x20) {
          char buf[8];
          std::snprintf(buf, sizeof(buf), "\\u%04x", uc);
          out += buf;
        } else {
          out.push_back(ch);  // UTF-8 原样保留
        }
    }
  }
  return out;
}

std::string num(double v) {
  std::ostringstream os;
  os.precision(17);
  os << v;
  return os.str();
}

}  // namespace

std::string write_oob_manifest(const std::string& manifest_path, const OobAudit& audit,
                              const std::string& status, const std::string& output_path,
                              int nx, int ny) {
  std::ofstream out(manifest_path);
  if (!out) return "";
  out << "{\n";
  out << "  \"schema\": \"heatgrid.oob-manifest/1\",\n";
  out << "  \"policy\": \"" << oob_policy_slug(audit.policy) << "\",\n";
  out << "  \"policy_axis\": \"" << json_escape(oob_policy_axis(audit.policy)) << "\",\n";
  out << "  \"status\": \"" << json_escape(status) << "\",\n";
  out << "  \"terminal\": " << (status == "delivered" ? "true" : "false") << ",\n";
  out << "  \"grid\": {\"nx\": " << nx << ", \"ny\": " << ny << "},\n";
  out << "  \"total\": " << audit.total() << ",\n";
  out << "  \"valid_count\": " << audit.valid_count() << ",\n";
  out << "  \"dropped_count\": " << audit.dropped_count() << ",\n";
  out << "  \"output\": \"" << json_escape(output_path) << "\",\n";
  out << "  \"sources\": [\n";
  for (std::size_t k = 0; k < audit.items.size(); ++k) {
    const SourceValidity& v = audit.items[k];
    out << "    {\"index\": " << v.index
        << ", \"i\": " << v.i << ", \"j\": " << v.j
        << ", \"power\": " << num(v.power)
        << ", \"name\": \"" << json_escape(v.name) << "\""
        << ", \"in_grid\": " << (v.in_grid ? "true" : "false")
        << ", \"verdict\": \"" << v.verdict << "\""
        << ", \"counted\": " << (v.counted ? "true" : "false") << "}";
    out << (k + 1 < audit.items.size() ? ",\n" : "\n");
  }
  out << "  ]\n";
  out << "}\n";
  return manifest_path;
}

}  // namespace heatgrid
