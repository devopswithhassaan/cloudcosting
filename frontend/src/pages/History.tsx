import { useEffect, useState } from "react";
import { useNavigate } from "react-router";
import { apiFetch } from "../api";
import { hasQuantifiedSavings } from "../savings";
import type { AnalysisResponse, HistoryItem } from "../types";

export default function History() {
  const navigate = useNavigate();
  const [items, setItems] = useState<HistoryItem[]>([]);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");

  useEffect(() => {
    apiFetch<{ analyses: HistoryItem[] }>("/api/history")
      .then(({ analyses }) => setItems(analyses))
      .catch((requestError: Error) => setError(requestError.message))
      .finally(() => setLoading(false));
  }, []);

  function open(item: HistoryItem) {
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

  return (
    <>
      <header className="mb-10">
        <p className="eyebrow mb-3">Analysis archive</p>
        <h1 className="text-3xl font-bold tracking-tight text-white sm:text-4xl">
          Analysis history
        </h1>
        <p className="mt-3 text-slate-400">
          Review prior AWS assessments and revisit recommended actions.
        </p>
      </header>

      {error && (
        <p className="rounded-xl border border-[#f49a89]/30 bg-[#f49a89]/10 p-4 text-[#f49a89]">
          {error}
        </p>
      )}

      {loading ? (
        <div className="card p-8 text-slate-400">Loading analysis history…</div>
      ) : items.length === 0 ? (
        <div className="card p-10 text-center">
          <h2 className="text-lg font-semibold text-white">No analyses yet</h2>
          <p className="mt-2 text-sm text-slate-400">
            Run your first regional AWS review to build an analysis history.
          </p>
          <button className="primary-button mt-5" onClick={() => navigate("/workspace")}>
            Start free scan
          </button>
        </div>
      ) : (
        <section className="overflow-hidden rounded-xl border border-[#334155] bg-[#111827]">
          <div className="hidden grid-cols-[1.35fr_1fr_.7fr_1fr] gap-4 border-b border-[#334155] bg-[#0f172a] px-6 py-3 text-xs font-semibold uppercase tracking-wider text-slate-400 md:grid">
            <span>AWS region</span>
            <span>Completed</span>
            <span>Opportunities</span>
            <span>Estimated savings</span>
          </div>
          {items.map((item) => (
            <button
              key={item.id}
              onClick={() => open(item)}
              className="grid w-full gap-3 border-b border-[#334155] px-6 py-5 text-left transition last:border-0 hover:bg-[#0f172a] md:grid-cols-[1.35fr_1fr_.7fr_1fr] md:items-center"
            >
              <span className="font-semibold text-white">
                {item.region === "all-regions" ? "All AWS regions" : item.region}
              </span>
              <span className="text-sm text-slate-400">
                {new Date(item.created_at).toLocaleString()}
              </span>
              <span className="text-sm text-slate-300">{item.issues_found}</span>
              <span className="text-sm font-medium text-emerald-300">
                {hasQuantifiedSavings(item.estimated_savings)
                  ? item.estimated_savings
                  : "—"}
              </span>
            </button>
          ))}
        </section>
      )}
    </>
  );
}
