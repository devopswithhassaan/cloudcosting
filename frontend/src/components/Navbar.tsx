import { useEffect, useMemo, useState } from "react";
import { Link, useLocation, useNavigate } from "react-router";
import { apiFetch } from "../api";
import { useAuth } from "../AuthContext";
import type { AnalysisResponse, HistoryItem } from "../types";

function historyGroup(createdAt: string): string {
  const created = new Date(createdAt);
  const now = new Date();
  const today = new Date(now.getFullYear(), now.getMonth(), now.getDate());
  const date = new Date(created.getFullYear(), created.getMonth(), created.getDate());
  const days = Math.floor((today.getTime() - date.getTime()) / 86_400_000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return "Previous 7 days";
  if (created.getFullYear() === now.getFullYear()) {
    return created.toLocaleDateString(undefined, { month: "long" });
  }
  return String(created.getFullYear());
}

export default function Navbar() {
  const navigate = useNavigate();
  const location = useLocation();
  const { user, signOut } = useAuth();
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const email = user?.email ?? "Account";

  useEffect(() => {
    apiFetch<{ analyses: HistoryItem[] }>("/api/history")
      .then(({ analyses }) => setHistory(analyses.slice(0, 30)))
      .catch(() => setHistory([]));
  }, [location.pathname]);

  const groupedHistory = useMemo(() => {
    const groups = new Map<string, HistoryItem[]>();
    for (const item of history) {
      const group = historyGroup(item.created_at);
      groups.set(group, [...(groups.get(group) ?? []), item]);
    }
    return Array.from(groups.entries());
  }, [history]);

  async function logout() {
    await signOut();
    window.location.assign("/");
  }

  function startAnalysis() {
    navigate("/workspace");
    window.setTimeout(() => {
      document.getElementById("new-analysis")?.scrollIntoView({
        behavior: "smooth",
        block: "start",
      });
    }, 100);
  }

  function openAnalysis(item: HistoryItem) {
    const report: AnalysisResponse = {
      analysis_id: item.id,
      created_at: item.created_at,
      region: item.region,
      resource_count: item.resources_scanned,
      resources: [],
      cost_summary: item.cost_summary,
      scan_errors: item.scan_errors,
      analysis: item.analysis_result,
    };
    sessionStorage.setItem(`analysis:${item.id}`, JSON.stringify(report));
    navigate(`/report/${item.id}`, { state: report });
  }

  return <>
    <aside className="fixed inset-y-0 left-0 z-40 hidden w-72 flex-col border-r border-[#334155] bg-[#080d17] lg:flex">
      <div className="border-b border-[#334155] px-5 py-5">
        <a className="flex items-center gap-3 rounded-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40" href="/" aria-label="CloudCost Analyzer home">
          <BrandIcon />
          <div className="min-w-0 flex-1">
            <div className="flex items-center gap-2">
              <p className="display-font truncate text-[17px] font-extrabold tracking-tight text-white">CloudCost Analyzer</p>
            </div>
            <p className="mt-1 text-[10px] font-semibold uppercase tracking-[0.14em] text-slate-500">AWS cost intelligence</p>
          </div>
        </a>
        <button type="button" className="primary-button mt-5 flex w-full items-center justify-center gap-2" onClick={startAnalysis}>
          <span className="text-lg leading-none">+</span>
          <span>New analysis</span>
        </button>
      </div>

      <div className="min-h-0 flex-1 overflow-y-auto px-3 py-4">
        <div className="mb-3 flex items-center justify-between px-2">
          <p className="text-[10px] font-bold uppercase tracking-[0.15em] text-slate-500">Analysis history</p>
          <Link to="/history" className="text-[10px] font-semibold text-emerald-400 hover:text-emerald-300">View all</Link>
        </div>
        {groupedHistory.length === 0 ? (
          <div className="rounded-lg border border-dashed border-[#334155] px-3 py-5 text-center">
            <p className="text-xs text-slate-500">Completed analyses will appear here.</p>
          </div>
        ) : groupedHistory.map(([group, items]) => (
          <section key={group} className="mb-5">
            <p className="mb-1.5 px-2 text-[10px] font-semibold text-slate-600">{group}</p>
            <div className="space-y-0.5">
              {items.map((item) => (
                <button
                  type="button"
                  key={item.id}
                  onClick={() => openAnalysis(item)}
                  className="group w-full rounded-lg px-2.5 py-2.5 text-left transition hover:bg-[#111827]"
                >
                  <p className="truncate text-sm font-medium text-slate-300 group-hover:text-white">
                    {item.region === "all-regions" ? "All AWS regions" : item.region}
                  </p>
                  <p className="mt-1 text-[10px] text-slate-600">
                    {new Date(item.created_at).toLocaleDateString(undefined, {
                      month: "short",
                      day: "numeric",
                      year: "numeric",
                    })}
                    {" · "}
                    {item.resources_scanned} resources
                  </p>
                </button>
              ))}
            </div>
          </section>
        ))}
      </div>

      <div className="border-t border-[#334155] bg-[#080d17] p-4">
        <>
            <div className="flex items-center gap-3 px-2">
              <span className="grid h-8 w-8 shrink-0 place-items-center rounded-full bg-emerald-500 text-xs font-black text-[#07110d]">{email.slice(0, 1).toUpperCase()}</span>
              <div className="min-w-0 flex-1"><p className="truncate text-xs font-semibold text-slate-300">{email}</p><p className="mt-0.5 text-[10px] text-slate-500">Administrator</p></div>
            </div>
            <div className="mt-3 flex items-center justify-end px-2 text-xs">
              <button onClick={logout} className="font-semibold text-slate-500 hover:text-white">Sign out</button>
            </div>
        </>
      </div>
    </aside>

    <header className="sticky top-0 z-40 flex h-16 items-center justify-between border-b border-[#334155] bg-[#080d17]/95 px-4 backdrop-blur lg:hidden">
      <a className="flex items-center gap-2.5 rounded-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40" href="/" aria-label="CloudCost Analyzer home"><BrandIcon compact /><p className="display-font font-extrabold text-white">CloudCost Analyzer</p></a>
      <div className="flex items-center gap-3"><button type="button" onClick={startAnalysis} className="text-xs font-bold text-emerald-300">+ New analysis</button><Link to="/history" className="text-xs font-semibold text-slate-400">History</Link></div>
    </header>
  </>;
}

export function BrandIcon({ compact = false }: { compact?: boolean }) {
  return <img src="/assets/favicon/favicon-96x96.png" alt="" aria-hidden="true" className={`${compact ? "h-7 w-7" : "h-9 w-9"} shrink-0 rounded-lg`} />;
}
