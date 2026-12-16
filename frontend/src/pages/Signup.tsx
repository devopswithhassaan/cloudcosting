import { FormEvent, useState } from "react";
import { Link, Navigate, useNavigate, useSearchParams } from "react-router";
import { useAuth } from "../AuthContext";
import { AuthShell, safeNext } from "./Login";

export default function Signup() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const next = safeNext(searchParams.get("next") ?? "/connect-aws");
  const { session, signUp } = useAuth();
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
      await signUp(email, password);
      navigate(next, { replace: true });
    } catch (signupError) {
      setError(
        signupError instanceof Error && signupError.message
          ? signupError.message
          : "The account could not be created. Check the details and try again.",
      );
    } finally {
      setLoading(false);
    }
  }

  return <AuthShell title="Create your workspace" subtitle="Start with a secure, read-only review of your AWS environment.">
    <form onSubmit={submit} className="space-y-4">
      <label className="block text-sm text-slate-400">Email<input className="field mt-2" type="email" autoComplete="email" value={email} onChange={(event) => setEmail(event.target.value)} required /></label>
      <label className="block text-sm text-slate-400">Password<input className="field mt-2" type="password" autoComplete="new-password" value={password} onChange={(event) => setPassword(event.target.value)} minLength={8} required /><span className="mt-2 block text-xs text-slate-500">Use at least 8 characters.</span></label>
      {error && <p className="rounded-xl border border-[#f49a89]/30 bg-[#f49a89]/10 p-3 text-sm text-[#f49a89]">{error}</p>}
      <button className="primary-button w-full" disabled={loading}>{loading ? "Creating workspace…" : "Create workspace"}</button>
    </form>
    <p className="mt-6 text-center text-sm text-slate-500">Already registered? <Link className="text-cyan hover:underline" to={`/login?next=${encodeURIComponent(next)}`}>Sign in</Link></p>
  </AuthShell>;
}
