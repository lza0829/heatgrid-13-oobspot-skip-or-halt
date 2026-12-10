import React, { useCallback, useEffect, useState } from "react";
import { NavLink, Route, Routes } from "react-router-dom";

async function api(path, opts) {
  const res = await fetch(path, {
    headers: { "Content-Type": "application/json" },
    ...opts,
  });
  const data = await res.json();
  if (!res.ok) throw new Error(data.summary || data.detail || res.statusText);
  return data;
}

// 顶栏步骤条：命名刻意避开邻仓「一览/合取/对照/体检/说明」句式
const STEPS = [
  ["/", "场次装载"],
  ["/slice", "截面读数"],
  ["/cap", "帽内校核"],
  ["/walls", "边壁设定"],
  ["/spots", "热斑清单"],
  ["/oob", "越界听边"],
  ["/sanitize", "访存巡检"],
  ["/pass", "通关并表"],
  ["/howto", "使用须知"],
];

// 越界热斑的两条互斥听边，slug 与 harness/policies/<slug>/axes.txt 对齐。
const OOB_EDGES = [
  { slug: "oob_skip", label: "越界：仍交场", hint: "越界处剔除不进场，其余合法热斑推进后必须交出过帽终场" },
  { slug: "oob_halt", label: "整场拒", hint: "任一越界热斑即整场拒交：无合法终场，帽内与并表灯灭" },
];

function Sheet({ title, data, err, busy, onRun, runLabel, onReload }) {
  const verdict =
    data?.ok === true ? "本项过关" : data?.ok === false ? "本项未过" : "";
  return (
    <article className="sheet">
      <div className="sheet-head">
        <h1>{data?.title || title}</h1>
        {verdict && (
          <span className={`verdict ${data.ok ? "pass" : "fail"}`}>{verdict}</span>
        )}
      </div>
      {err && <p className="fault">{err}</p>}
      <p className="lead">{data?.summary || (busy ? "正在取数…" : "尚未取数")}</p>
      {!!data?.lines?.length && (
        <ol className="facts">
          {data.lines.map((line, i) => (
            <li key={i}>
              <span className="idx">{String(i + 1).padStart(2, "0")}</span>
              <span>{line}</span>
            </li>
          ))}
        </ol>
      )}
      {data?.report && <div className="memo">{data.report}</div>}
      {data?.table?.headers && (
        <table className="grid-table">
          <thead>
            <tr>
              {data.table.headers.map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(data.table.rows || []).map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="actions">
        {onRun && (
          <button type="button" disabled={busy} onClick={onRun}>
            {busy ? "执行中…" : runLabel || "执行"}
          </button>
        )}
        {onReload && (
          <button type="button" className="ghost" disabled={busy} onClick={onReload}>
            {busy ? "读取中…" : "重新读取"}
          </button>
        )}
      </div>
    </article>
  );
}

function usePage(path, method = "GET") {
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);
  const load = useCallback(async () => {
    setBusy(true);
    setErr("");
    try {
      const d = await api(path, method === "POST" ? { method: "POST", body: "{}" } : undefined);
      setData(d);
    } catch (e) {
      setErr(String(e.message || e));
    } finally {
      setBusy(false);
    }
  }, [path, method]);
  useEffect(() => {
    if (method === "GET") load();
  }, [load, method]);
  return { data, err, busy, load };
}

function LoadPage() {
  const { data, err, busy, load } = usePage("/api/grid");
  return (
    <Sheet title="场次装载" data={data} err={err} busy={busy} onReload={load} />
  );
}

function SlicePage() {
  const { data, err, busy, load } = usePage("/api/profile", "POST");
  return (
    <Sheet
      title="截面读数"
      data={data}
      err={err}
      busy={busy}
      onRun={load}
      runLabel="推进并取样"
    />
  );
}

function CapPage() {
  const { data, err, busy, load } = usePage("/api/error");
  return <Sheet title="帽内校核" data={data} err={err} busy={busy} onReload={load} />;
}

function WallsPage() {
  const { data, err, busy, load } = usePage("/api/boundary");
  return <Sheet title="边壁设定" data={data} err={err} busy={busy} onReload={load} />;
}

function SpotsPage() {
  const { data, err, busy, load } = usePage("/api/sources");
  return <Sheet title="热斑清单" data={data} err={err} busy={busy} onReload={load} />;
}

function OobLamp({ label, state, text }) {
  const cls = state === "on" ? "on" : state === "off" ? "off" : "bad";
  return (
    <div className={`light ${cls}`}>
      <span className="lamp" aria-hidden="true" />
      <div className="light-text">
        <strong>{label}</strong>
        <small>{text}</small>
      </div>
    </div>
  );
}

function OobPage() {
  // 越界听边专题：自己持有边档切换，因为 /api/oob 的 ok 在 halt 档语义是
  // 「并表灯按规矩灭」，不能被通用 Sheet 当成裁定失败染红。
  const [policy, setPolicy] = useState(null);
  const [data, setData] = useState(null);
  const [err, setErr] = useState("");
  const [busy, setBusy] = useState(false);

  const load = useCallback(
    async (edge) => {
      const slug = edge || policy || "oob_skip";
      setBusy(true);
      setErr("");
      try {
        const d = await api(`/api/oob?policy=${encodeURIComponent(slug)}`);
        setPolicy(slug);
        setData(d);
      } catch (e) {
        setErr(String(e.message || e));
      } finally {
        setBusy(false);
      }
    },
    [policy]
  );

  useEffect(() => {
    let cancelled = false;
    (async () => {
      let active = "oob_skip";
      try {
        const p = await api("/api/policies");
        if (p?.active) active = p.active;
      } catch {
        // 策略轴表不可达时退回默认边，裁定接口本身仍会解析选择文件。
      }
      if (!cancelled) await load(active);
    })();
    return () => {
      cancelled = true;
    };
    // 仅挂载时按 active.txt 自动取一次；后续翻面由按钮显式触发。
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const lamps = data
    ? [
        {
          label: "终点一 · 截面有无合法终场",
          state: data.slice_ok ? "on" : "bad",
          text: data.slice_ok ? "与当前听边对上" : "与听边对不上",
        },
        {
          label: "终点二 · 热斑有效集合清单",
          state: data.manifest_ok ? "on" : "bad",
          text: data.manifest_ok ? "计入/剔除逐处对齐" : "清单与听边对不上",
        },
        {
          label: "邻场热斑与截面不串",
          state: data.isolation_ok ? "on" : "bad",
          text: data.isolation_ok ? "双槽各对己参考且互不相同" : "邻场串扰",
        },
        {
          label: "通关并表灯",
          state: data.ok ? "on" : data.policy === "oob_halt" ? "off" : "bad",
          text: data.ok
            ? "亮 · 与截面终场同态"
            : data.policy === "oob_halt"
              ? "灭 · 整场拒档越界场次按规矩不并表"
              : "灭 · 裁定异常，须排查",
        },
      ]
    : [];

  return (
    <article className="sheet oob-sheet">
      <div className="sheet-head">
        <h1>{data?.title || "越界听边"}</h1>
        {data?.policy_axis && <span className="axis-tag">当前听边：{data.policy_axis}</span>}
      </div>
      <div className="edge-switch" role="tablist" aria-label="越界热斑听边">
        {OOB_EDGES.map((e) => (
          <button
            key={e.slug}
            type="button"
            role="tab"
            aria-selected={policy === e.slug}
            title={e.hint}
            className={`edge-btn ${policy === e.slug ? "active" : ""}`}
            disabled={busy}
            onClick={() => load(e.slug)}
          >
            {e.label}
          </button>
        ))}
        <button type="button" className="ghost edge-reload" disabled={busy} onClick={() => load(policy)}>
          {busy ? "裁定中…" : "重新裁定"}
        </button>
      </div>
      <p className="lead">{data?.summary || (busy ? "正在按听边推进并核对两处终点…" : "尚未取数")}</p>
      {err && <p className="fault">{err}</p>}
      {!!lamps.length && (
        <div className="lights">
          {lamps.map((l) => (
            <OobLamp key={l.label} {...l} />
          ))}
        </div>
      )}
      {!!data?.lines?.length && (
        <ol className="facts">
          {data.lines.map((line, i) => (
            <li key={i}>
              <span className="idx">{String(i + 1).padStart(2, "0")}</span>
              <span>{line}</span>
            </li>
          ))}
        </ol>
      )}
      {data?.report && <div className="memo">{data.report}</div>}
      {data?.table?.headers && (
        <table className="grid-table">
          <thead>
            <tr>
              {data.table.headers.map((h) => (
                <th key={h}>{h}</th>
              ))}
            </tr>
          </thead>
          <tbody>
            {(data.table.rows || []).map((row, i) => (
              <tr key={i}>
                {row.map((cell, j) => (
                  <td key={j}>{cell}</td>
                ))}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </article>
  );
}

function SanitizePage() {
  const { data, err, busy, load } = usePage("/api/memory", "POST");
  return (
    <Sheet
      title="访存巡检"
      data={data}
      err={err}
      busy={busy}
      onRun={load}
      runLabel="开检"
    />
  );
}

function PassPage() {
  const { data, err, busy, load } = usePage("/api/suite", "POST");
  return (
    <Sheet
      title="通关并表"
      data={data}
      err={err}
      busy={busy}
      onRun={load}
      runLabel="并表裁定"
    />
  );
}

function HowtoPage() {
  const { data, err, busy, load } = usePage("/api/guide");
  return <Sheet title="使用须知" data={data} err={err} busy={busy} onReload={load} />;
}

export default function App() {
  return (
    <div className="bench">
      <header className="mast">
        <div>
          <p className="mast-brand">热格</p>
          <p className="mast-note">二维热场有限差分工作台：装载场次、读截面、校误差帽，并做访存巡检。</p>
        </div>
        <div className="mast-meta">
          heat field desk
          <br />
          port 9900
        </div>
      </header>
      <nav className="steps">
        {STEPS.map(([to, label]) => (
          <NavLink key={to} to={to} end={to === "/"}>
            {label}
          </NavLink>
        ))}
      </nav>
      <main className="workspace">
        <Routes>
          <Route path="/" element={<LoadPage />} />
          <Route path="/slice" element={<SlicePage />} />
          <Route path="/cap" element={<CapPage />} />
          <Route path="/walls" element={<WallsPage />} />
          <Route path="/spots" element={<SpotsPage />} />
          <Route path="/oob" element={<OobPage />} />
          <Route path="/sanitize" element={<SanitizePage />} />
          <Route path="/pass" element={<PassPage />} />
          <Route path="/howto" element={<HowtoPage />} />
        </Routes>
      </main>
    </div>
  );
}
