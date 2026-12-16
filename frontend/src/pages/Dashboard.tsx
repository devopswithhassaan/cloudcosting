import { useEffect, useMemo, useState } from "react";
import { Link, Navigate, useNavigate } from "react-router";
import { ApiError, apiFetch, progressSocket } from "../api";
import { useAuth } from "../AuthContext";
import ProgressTracker from "../components/ProgressTracker";
import { hasQuantifiedSavings } from "../savings";
import type { AnalysisResponse, HistoryItem, PlatformStats } from "../types";

interface AWSConnection {
  aws_account_id: string | null;
  role_arn: string | null;
  external_id: string;
  status: "pending" | "connected" | "disconnected" | "error";
  last_verified_at: string | null;
  stack_url: string | null;
  backend_role_arn: string;
  template_version: string;
  permissions_version: string;
  upgrade_available: boolean;
  recommended_template_version: string;
  capabilities: Record<string, boolean | string>;
}

interface AWSRegion {
  name: string;
  endpoint: string;
}

interface RegionsResponse {
  access: "freemium";
  regions: AWSRegion[];
  total_regions: number;
}

export default function Dashboard() {
  const navigate = useNavigate();
  const [connection, setConnection] = useState<AWSConnection | null>(null);
  const [loadingConnection, setLoadingConnection] = useState(true);
  const [regions, setRegions] = useState<AWSRegion[]>([]);
  const [selectedRegion, setSelectedRegion] = useState("");
  const [running, setRunning] = useState(false);
  const [messages, setMessages] = useState<string[]>([]);
  const [error, setError] = useState("");
  const [history, setHistory] = useState<HistoryItem[]>([]);
  const [platformStats, setPlatformStats] = useState<PlatformStats>({ completed_reviews: 0, resources_assessed: 0, aws_accounts: 0, clients_served: 0, confirmed_opportunities: 0 });

  useEffect(() => {
    apiFetch<AWSConnection>("/api/aws-connections")
      .then(async (currentConnection) => {
        setConnection(currentConnection);
        if (currentConnection.status !== "connected") return;
        try {
          const regionData = await apiFetch<RegionsResponse>("/api/regions");
          setRegions(regionData.regions);
          setSelectedRegion("");
        } catch (requestError) {
          if (requestError instanceof ApiError && requestError.status === 403) {
            setConnection({ ...currentConnection, status: "disconnected" });
            return;
          }
          throw requestError;
        }
      })
      .catch((requestError: Error) => setError(requestError.message))
      .finally(() => setLoadingConnection(false));
    apiFetch<{ analyses: HistoryItem[] }>("/api/history")
      .then(({ analyses }) => setHistory(analyses))
      .catch(() => setHistory([]));
    apiFetch<PlatformStats>("/api/platform-stats")
      .then(setPlatformStats)
      .catch(() => undefined);
  }, []);

  const portfolio = useMemo(() => {
    const latest = history[0];
    return {
      analyses: history.length,
      resources: latest?.resources_scanned ?? 0,
      issues: latest?.analysis_result.issues.length ?? 0,
      coverage: new Set(history.map((item) => item.region)).size,
    };
  }, [history]);

  function openHistory(item: HistoryItem) {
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

  async function runAnalysis() {
    if (!selectedRegion) return;
    setError("");
    setMessages([]);
    setRunning(true);
    let analysisId = "";
    let socket: WebSocket | null = null;
    try {
      const job = await apiFetch<{ analysis_id: string }>("/api/analysis-jobs", {
        method: "POST",
        body: JSON.stringify({ region: selectedRegion }),
      });
      analysisId = job.analysis_id;
      const socketOptions = await progressSocket(analysisId);
      socket = new WebSocket(socketOptions.url, socketOptions.protocols);
      socket.onmessage = (event) => {
        const data = JSON.parse(event.data) as { message: string };
        setMessages((current) => [...current, data.message]);
      };
      await new Promise<void>((resolve) => {
        if (!socket) return resolve();
        socket.onopen = () => resolve();
        socket.onerror = () => {
          setMessages(["Live progress connection unavailable; analysis is still running."]);
          resolve();
        };
      });
      const result = await apiFetch<AnalysisResponse>("/api/analyze", {
        method: "POST",
        body: JSON.stringify({ region: selectedRegion, analysis_id: analysisId }),
      });
      result.created_at ??= new Date().toISOString();
      sessionStorage.setItem(`analysis:${analysisId}`, JSON.stringify(result));
      navigate(`/report/${analysisId}`, { state: result });
    } catch (requestError) {
      if (requestError instanceof ApiError && requestError.status === 403) {
        navigate("/connect-aws", { replace: true });
        return;
      }
      setError(requestError instanceof Error ? requestError.message : "Analysis failed.");
    } finally {
      setRunning(false);
      socket?.close();
    }
  }

  if (loadingConnection) {
    return <div className="card p-8 text-sm text-slate-400">Loading your AWS connection…</div>;
  }

  if (!connection) {
    return (
      <section className="card mx-auto max-w-2xl p-8 text-center sm:p-10">
        <div className="mx-auto grid h-12 w-12 place-items-center rounded-full border border-[#f2c777]/25 bg-[#f2c777]/10 text-xl text-[#f2c777]" aria-hidden="true">!</div>
        <h1 className="mt-5 text-2xl font-bold text-white">Reconnect your AWS account</h1>
        <p className="mx-auto mt-3 max-w-lg text-sm leading-6 text-slate-400">
          We could not load the saved AWS connection. Connect it again to continue reviewing your AWS costs and resources.
        </p>
        <p className="mx-auto mt-3 max-w-lg text-xs leading-5 text-slate-500">
          CloudCost Analyzer will verify read-only access again. It will not change or delete AWS resources.
        </p>
        <div className="mt-6 flex flex-col justify-center gap-3 sm:flex-row">
          <button className="primary-button justify-center" onClick={() => navigate("/connect-aws", { replace: true })}>Connect AWS again</button>
          <button className="secondary-button justify-center" onClick={() => window.location.reload()}>Try loading again</button>
        </div>
        {error && <p className="mt-5 text-xs text-[#f49a89]" role="alert">{error}</p>}
      </section>
    );
  }

  if (connection.status !== "connected") {
    return <Navigate to="/connect-aws" replace />;
  }

  const metrics: Array<[string, number | string]> = [
    ["Resources in latest review", portfolio.resources],
    ["Opportunities · latest", portfolio.issues],
    ["Regions audited", portfolio.coverage],
    ["Analyses completed", portfolio.analyses],
  ];
  return <>
    <div className="mb-8 flex flex-wrap items-end justify-between gap-6">
      <div>
        <p className="eyebrow mb-3">Overview</p>
        <h1 className="text-3xl font-bold tracking-tight text-white sm:text-4xl">AWS cost optimization overview</h1>
        <p className="mt-3 max-w-2xl text-base leading-7 text-slate-400">Prioritize evidence-backed savings opportunities across your AWS environment.</p>
      </div>
      <a className="text-sm font-semibold text-cyan hover:text-white" href="#platform-impact">See platform impact ↓</a>
    </div>
    {connection.upgrade_available && (
      <section className="card mb-6 border-[#f2c777]/35 bg-[#f2c777]/[0.05] p-5 sm:p-6">
        <div className="flex flex-col gap-4 sm:flex-row sm:items-center sm:justify-between">
          <div>
            <p className="text-xs font-bold uppercase tracking-[0.14em] text-[#f2c777]">Read-only connection update</p>
            <h2 className="mt-2 text-lg font-bold text-white">Additional FinOps checks are available</h2>
            <p className="mt-2 max-w-2xl text-sm leading-6 text-slate-400">
              Your current connection remains secure and usable. Update its read-only permissions when convenient to add EKS lifecycle, MSK, Transfer Family, commitment-savings, and AWS rightsizing checks.
            </p>
          </div>
          <button
            className="secondary-button shrink-0 justify-center"
            onClick={() => navigate("/connect-aws?upgrade=1")}
          >
            Review update
          </button>
        </div>
      </section>
    )}
    <section className="mb-6 grid overflow-hidden rounded-xl border border-[#334155] bg-[#111827] sm:grid-cols-2 xl:grid-cols-4">
      {metrics.map(([label, value], index) => <div key={label} className={`p-5 sm:p-6 ${index > 0 ? "border-t border-[#334155] sm:border-l sm:border-t-0" : ""}`}><p className="text-xs font-semibold text-slate-400">{label}</p><p className="display-font mt-2 text-3xl font-bold tracking-tight text-white">{value}</p><p className="mt-2 text-[11px] text-slate-500">{index < 2 ? "From your latest AWS cost analysis" : "Across completed regional analyses"}</p></div>)}
    </section>
    <section id="new-analysis" className="card relative scroll-mt-24 overflow-hidden border-white/[0.11]">
      <div className="flex items-center justify-between border-b border-[#334155] bg-[#0f172a] px-6 py-4"><div><p className="display-font text-sm font-bold text-white">Start an AWS cost analysis</p><p className="mt-1 text-xs text-slate-400">Secure, read-only access. CloudCost Analyzer cannot modify your AWS resources.</p></div><span className="hidden rounded-full border border-emerald-500/25 bg-emerald-500/[0.08] px-3 py-1.5 text-[11px] font-bold uppercase tracking-wider text-emerald-300 sm:inline-flex">Read-only</span></div>
      <div className="grid gap-5 p-6 md:grid-cols-[1fr_auto] md:items-end md:p-8">
        <div>
          <label className="block text-xs font-bold uppercase tracking-[0.14em] text-slate-500">AWS region
            <select className="field mt-2" value={selectedRegion} onChange={(event) => setSelectedRegion(event.target.value)} disabled={running || regions.length === 0}>
              <option value="">Select an AWS region</option>
              {regions.map((region) => <option key={region.name} value={region.name}>{region.name}</option>)}
            </select>
          </label>
          <p className="mt-3 text-sm leading-6 text-slate-400">
            Choose one region for a focused review with decision-ready recommendations.
          </p>
        </div>
        <button className="primary-button min-w-52" onClick={runAnalysis} disabled={!selectedRegion || running}>{running ? "Analyzing region…" : "Start analysis"}</button>
      </div>
    </section>
    {error && <p className="mt-5 rounded-xl border border-[#f49a89]/30 bg-[#f49a89]/10 p-4 text-[#f49a89]">{error}</p>}
    <ProgressTracker messages={messages} active={running} />
    <section id="platform-impact" className="card mt-10 scroll-mt-8 overflow-hidden">
      <div className="border-b border-[#334155] px-6 py-5"><p className="eyebrow">Platform activity</p><h2 className="mt-2 text-2xl font-bold text-white">Optimization coverage across participating teams</h2><p className="mt-2 text-sm text-slate-400">Privacy-safe aggregate totals. Account names, resources, and individual report details are never disclosed.</p></div>
      <div className="overflow-x-auto"><table className="w-full min-w-[680px] text-left"><thead className="bg-[#0f172a] text-xs uppercase tracking-wider text-slate-400"><tr><th className="px-6 py-4">Completed reviews</th><th className="px-6 py-4">Resources assessed</th><th className="px-6 py-4">AWS accounts</th><th className="px-6 py-4">Clients served</th><th className="px-6 py-4">Opportunities identified</th></tr></thead><tbody><tr className="text-2xl font-bold text-white"><td className="px-6 py-5">{platformStats.completed_reviews.toLocaleString()}</td><td className="px-6 py-5 text-emerald-300">{platformStats.resources_assessed.toLocaleString()}</td><td className="px-6 py-5">{platformStats.aws_accounts.toLocaleString()}</td><td className="px-6 py-5">{platformStats.clients_served.toLocaleString()}</td><td className="px-6 py-5 text-emerald-300">{platformStats.confirmed_opportunities.toLocaleString()}</td></tr></tbody></table></div>
    </section>
    {history.length > 0 && <section className="mt-10"><div className="mb-4 flex items-end justify-between"><div><p className="eyebrow">Recent analyses</p><h2 className="mt-2 text-xl font-bold text-white">Latest AWS reviews</h2></div><button className="text-sm font-semibold text-emerald-400 hover:text-emerald-300" onClick={() => navigate("/history")}>View all →</button></div><div className="overflow-hidden rounded-xl border border-[#334155] bg-[#111827]">{history.slice(0, 3).map((item) => <button key={item.id} onClick={() => openHistory(item)} className="grid w-full gap-3 border-b border-[#334155] px-5 py-4 text-left transition last:border-0 hover:bg-[#0f172a] sm:grid-cols-[1fr_auto_auto] sm:items-center"><div><p className="font-semibold text-white">{item.region === "all-regions" ? "All AWS regions" : item.region}</p><p className="mt-1 text-xs text-slate-500">{new Date(item.created_at).toLocaleDateString(undefined, { dateStyle: "medium" })}</p></div><span className="text-sm text-slate-400">{item.issues_found} opportunities</span>{hasQuantifiedSavings(item.estimated_savings) && <span className="min-w-32 text-right text-sm font-semibold text-emerald-300">{item.estimated_savings}</span>}</button>)}</div></section>}
  </>;
}
