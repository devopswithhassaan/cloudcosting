import { FormEvent, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router";
import { useAuth } from "../AuthContext";
import { BrandIcon } from "../components/Navbar";

export function safeNext(requested: string | null): string {
  return requested?.startsWith("/") && !requested.startsWith("//") ? requested : "/workspace";
}

export default function Login() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const next = safeNext(searchParams.get("next"));
  const { session, signIn } = useAuth();
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [error, setError] = useState("");
  const [loading, setLoading] = useState(false);

  if (session) return <Navigate to={next} replace />;

  async function submit(event: FormEvent) {
    event.preventDefault();
    setError("");
    setLoading(true);
    try {
      await signIn(email, password);
      navigate(next, { replace: true });
    } catch {
      setError("The email or password was not accepted.");
    } finally {
      setLoading(false);
    }
  }

  return <AuthShell title="Welcome back" subtitle="Sign in to review your AWS cost intelligence.">
    <form onSubmit={submit} className="space-y-4">
      <label className="block text-sm text-slate-400">Email<input className="field mt-2" type="email" autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} required /></label>
      <label className="block text-sm text-slate-400">Password<input className="field mt-2" type="password" autoComplete="current-password" value={password} onChange={(event) => setPassword(event.target.value)} minLength={8} required /></label>
      {error && <p className="rounded-lg border border-[#f49a89]/30 bg-[#f49a89]/10 p-3 text-sm text-[#f49a89]">{error}</p>}
      <button className="primary-button w-full" disabled={loading}>{loading ? "Signing in…" : "Sign in"}</button>
    </form>
    <p className="mt-6 text-center text-sm text-slate-500">No account? <Link className="font-semibold text-cyan hover:underline" to={`/signup?next=${encodeURIComponent(next)}`}>Create one</Link></p>
  </AuthShell>;
}

export function AuthShell({ title, subtitle, children }: { title: string; subtitle: string; children: React.ReactNode }) {
  return <main className="grid min-h-screen place-items-center bg-[#0b1220] px-5 py-12"><div className="w-full max-w-md"><a className="mx-auto mb-8 flex w-fit items-center justify-center gap-3 rounded-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40" href="/" aria-label="CloudCost Analyzer home"><BrandIcon /><div className="text-left"><p className="display-font text-lg font-extrabold text-white">CloudCost Analyzer</p><p className="mt-1 text-xs text-slate-500">AWS cost intelligence</p></div></a><section className="card p-7 sm:p-8"><h1 className="text-2xl font-bold text-white">{title}</h1><p className="mt-2 text-sm text-slate-400">{subtitle}</p><div className="mt-6">{children}</div></section><p className="mt-5 text-center text-xs text-slate-500">Secure access to your workspace</p></div></main>;
}
