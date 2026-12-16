interface Props { messages: string[]; active: boolean; }

export default function ProgressTracker({ messages, active }: Props) {
  if (!messages.length) return null;
  const latestPercentage = [...messages].reverse().reduce<number | null>(
    (found, message) => {
      if (found !== null) return found;
      const match = message.match(/^(\d{1,3})%\s*·\s*/);
      return match ? Math.min(100, Number(match[1])) : null;
    },
    null,
  ) ?? (active ? 5 : 100);
  const displayMessage = (message: string) => message.replace(/^\d{1,3}%\s*·\s*/, "");
  return (
    <section className="card mt-6 overflow-hidden" aria-live="polite">
      <div className="h-1.5 w-full overflow-hidden bg-slate-800">
        <div
          className="h-full bg-emerald-500 transition-[width] duration-700 ease-out"
          style={{ width: `${latestPercentage}%` }}
        />
      </div>
      <div className="p-6">
      <div className="mb-5 flex items-center justify-between">
        <div><p className="eyebrow">Analysis status</p><h2 className="mt-1 font-semibold text-white">Preparing your AWS cost review</h2></div>
        <div className="text-right">
          <p className="text-2xl font-bold text-white">{latestPercentage}%</p>
          {active && <span className="flex items-center justify-end gap-2 text-xs text-cyan"><span className="h-2 w-2 animate-pulse rounded-full bg-cyan" />Live</span>}
        </div>
      </div>
      <ol className="space-y-4">
        {messages.map((message, index) => {
          const latest = index === messages.length - 1;
          const failed = message.toLowerCase().startsWith("analysis failed");
          const normalizedMessage = displayMessage(message);
          const complete = normalizedMessage === "Analysis complete";
          const inProgress = latest && active && !failed;
          return (
            <li key={`${message}-${index}`} className="flex gap-3">
              <span className={`mt-0.5 grid h-6 w-6 shrink-0 place-items-center rounded-full text-xs font-bold ${failed ? "bg-[#f49a89]/15 text-[#f49a89]" : inProgress ? "bg-emerald-500 text-[#07110d]" : "bg-emerald-500/15 text-emerald-300"}`}>{failed ? "×" : inProgress ? "•" : "✓"}</span>
              <span className={failed ? "text-[#f49a89]" : latest || complete ? "text-slate-100" : "text-slate-500"}>{failed ? message.replace(/^Analysis failed:\s*/i, "We couldn't complete this report: ") : normalizedMessage}</span>
            </li>
          );
        })}
      </ol></div>
    </section>
  );
}
