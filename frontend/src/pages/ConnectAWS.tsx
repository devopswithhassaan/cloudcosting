import { FormEvent, useEffect, useState } from "react";
import { useNavigate, useSearchParams } from "react-router";
import { ApiError, apiFetch } from "../api";
import { useAuth } from "../AuthContext";
import { BrandIcon } from "../components/Navbar";

type ConnectView = "landing" | "waiting" | "upgrade";

const ROLE_ARN_PATTERN = /^arn:aws:iam::\d{12}:role\/[\w+=,.@-]+$/;
const AWS_SETUP_IN_PROGRESS_KEY = "awsSetupInProgress";

interface AWSConnection {
  status: "pending" | "connected" | "disconnected" | "error";
  stack_url: string | null;
  template_version: string;
  permissions_version: string;
  recommended_template_version: string;
  upgrade_available: boolean;
  upgrade_console_url: string;
  upgrade_template_url: string;
  capabilities: Record<string, boolean | string>;
}

export default function ConnectAWS() {
  const navigate = useNavigate();
  const [searchParams] = useSearchParams();
  const upgradeMode = searchParams.get("upgrade") === "1";
  const { loading: authLoading, session, signOut } = useAuth();
  const [view, setView] = useState<ConnectView>(() => (
    upgradeMode
      ? "upgrade"
      : sessionStorage.getItem(AWS_SETUP_IN_PROGRESS_KEY) === "1"
      ? "waiting"
      : "landing"
  ));
  const [connection, setConnection] = useState<AWSConnection | null>(null);
  const [connectionLoading, setConnectionLoading] = useState(false);
  const [roleArn, setRoleArn] = useState("");
  const [error, setError] = useState("");
  const [verifying, setVerifying] = useState(false);
  const [upgradeVerified, setUpgradeVerified] = useState(false);
  const trimmedRoleArn = roleArn.trim();
  const roleArnIsValid = ROLE_ARN_PATTERN.test(trimmedRoleArn);
  const roleArnError = trimmedRoleArn && !roleArnIsValid
    ? "That doesn't look like a full Role ARN — make sure you copied the whole value from the Outputs tab, starting with arn:aws:iam::"
    : "";

  async function loadConnection(): Promise<AWSConnection | null> {
    setConnectionLoading(true);
    setError("");
    try {
      const currentConnection = await apiFetch<AWSConnection>("/api/aws-connections");
      setConnection(currentConnection);
      return currentConnection;
    } catch {
      setConnection(null);
      setError(
        "We couldn't restore the saved AWS connection. Reconnect securely to continue.",
      );
      return null;
    } finally {
      setConnectionLoading(false);
    }
  }

  async function recoverConnection() {
    sessionStorage.removeItem(AWS_SETUP_IN_PROGRESS_KEY);
    await signOut();
    setConnection(null);
    setError("");
    setView("landing");
    navigate("/login?next=%2Fconnect-aws", { replace: true });
  }

  useEffect(() => {
    if (authLoading) return;
    if (!session) {
      setConnection(null);
      setConnectionLoading(false);
      return;
    }

    void loadConnection()
      .then((currentConnection) => {
        if (!currentConnection) return;
        if (currentConnection.status === "connected" && !upgradeMode) {
          sessionStorage.removeItem(AWS_SETUP_IN_PROGRESS_KEY);
          navigate("/workspace", { replace: true });
        } else if (currentConnection.status === "connected" && upgradeMode) {
          setView("upgrade");
        }
      });
  }, [authLoading, navigate, session, upgradeMode]);

  async function beginConnection() {
    setError("");

    if (!session) {
      navigate("/signup?next=%2Fconnect-aws");
      return;
    }

    const setupWindow = !connection ? window.open("about:blank", "_blank") : null;
    if (setupWindow) {
      setupWindow.opener = null;
      setupWindow.document.title = "Preparing secure AWS setup";
      setupWindow.document.body.textContent = "Preparing your secure AWS connection…";
    }
    const currentConnection = connection ?? await loadConnection();
    if (!currentConnection) {
      setupWindow?.close();
      return;
    }
    if (currentConnection.status === "connected") {
      setupWindow?.close();
      navigate("/workspace", { replace: true });
      return;
    }
    if (!currentConnection.stack_url) {
      setupWindow?.close();
      setError("AWS connection setup is temporarily unavailable. Please try again.");
      return;
    }
    sessionStorage.setItem(AWS_SETUP_IN_PROGRESS_KEY, "1");
    setView("waiting");
    if (setupWindow) {
      setupWindow.location.href = currentConnection.stack_url;
    } else {
      window.open(currentConnection.stack_url, "_blank", "noopener,noreferrer");
    }
  }

  function reopenAwsSetup() {
    if (!connection?.stack_url) {
      setError("AWS setup is not ready yet. Return to the connection screen and try again.");
      return;
    }
    sessionStorage.setItem(AWS_SETUP_IN_PROGRESS_KEY, "1");
    window.open(connection.stack_url, "_blank", "noopener,noreferrer");
  }

  function openAwsUpdate() {
    if (!connection?.upgrade_console_url) {
      setError("The AWS update page is temporarily unavailable. Please try again.");
      return;
    }
    window.open(connection.upgrade_console_url, "_blank", "noopener,noreferrer");
  }

  async function copyUpgradeTemplateUrl() {
    if (!connection?.upgrade_template_url) return;
    await navigator.clipboard.writeText(connection.upgrade_template_url);
  }

  async function verifyUpgrade() {
    if (verifying) return;
    setVerifying(true);
    setError("");
    try {
      const updated = await apiFetch<AWSConnection>(
        "/api/aws-connections/verify-upgrade",
        { method: "POST" },
      );
      setConnection(updated);
      setUpgradeVerified(true);
      window.setTimeout(() => navigate("/workspace", { replace: true }), 1200);
    } catch (requestError) {
      setError(
        requestError instanceof ApiError
          ? requestError.message
          : "We couldn't verify the connection update. Please try again.",
      );
    } finally {
      setVerifying(false);
    }
  }

  async function verify(event: FormEvent) {
    event.preventDefault();
    setError("");
    if (!roleArnIsValid || verifying) return;

    setVerifying(true);
    try {
      await apiFetch<AWSConnection>("/api/aws-connections", {
        method: "POST",
        body: JSON.stringify({ role_arn: trimmedRoleArn }),
      });
      sessionStorage.removeItem(AWS_SETUP_IN_PROGRESS_KEY);
      navigate("/workspace", { replace: true });
    } catch (requestError) {
      if (requestError instanceof ApiError) {
        setError(requestError.message);
      } else {
        setError("Something went wrong connecting to AWS. Please try again, or contact support.");
      }
    } finally {
      setVerifying(false);
    }
  }

  const primaryButtonText = authLoading || connectionLoading
    ? "Preparing connection…"
    : session
      ? "Open AWS setup"
      : "Create account to connect AWS";

  return (
    <div className="min-h-screen bg-[#0b1220]">
      <header className="border-b border-[#334155] bg-[#080d17]">
        <div className="mx-auto flex h-16 max-w-6xl items-center px-5 sm:px-8">
          <a className="flex items-center gap-3 rounded-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40" href="/" aria-label="CloudCost Analyzer home">
            <BrandIcon compact />
            <span className="text-base font-extrabold tracking-tight text-white">CloudCost Analyzer</span>
          </a>
        </div>
      </header>

      <main className="mx-auto flex min-h-[calc(100vh-4rem)] max-w-3xl items-center justify-center px-5 py-10 sm:px-8">
        <section className="relative w-full overflow-hidden rounded-2xl border border-[#334155] bg-[#111827] px-6 py-12 shadow-[0_16px_40px_rgba(0,0,0,.18)] sm:px-12 sm:py-16">
          <div className="relative mx-auto max-w-xl text-center">
            <div className="mx-auto mb-8 grid h-16 w-16 place-items-center rounded-xl border border-emerald-500/25 bg-emerald-500/10">
              <svg viewBox="0 0 24 24" className="h-8 w-8 fill-none stroke-[#10b981]" strokeWidth="1.7" strokeLinecap="round" strokeLinejoin="round" aria-hidden="true">
                <path d="M7.5 18.5h9a4.5 4.5 0 0 0 .7-8.95A6.25 6.25 0 0 0 5.3 8.2 4.25 4.25 0 0 0 7.5 18.5Z" />
                <path d="M9.2 13.1 11 14.9l3.9-4" />
              </svg>
            </div>

            {view === "landing" && (
              <>
                <h1 className="text-3xl font-bold tracking-tight text-white sm:text-4xl">Connect your AWS account</h1>
                <p className="mx-auto mt-5 max-w-lg text-base leading-7 text-slate-400 sm:text-lg">
                  Create a secure, read-only connection so CloudCost Analyzer can review AWS costs and resources. It cannot change or delete your infrastructure.
                </p>

                <div className="mx-auto mt-8 max-w-lg rounded-xl border border-[#334155] bg-[#0f172a] p-5 text-left">
                  <p className="text-sm font-semibold text-white">What happens next</p>
                  <ol className="mt-4 space-y-4">
                    <ConnectionStep number="1" title="AWS opens in a new tab">Sign in to AWS and review the secure, read-only connection.</ConnectionStep>
                    <ConnectionStep number="2" title="Approve the AWS setup">Start the setup and wait until AWS shows that it has completed.</ConnectionStep>
                    <ConnectionStep number="3" title="Copy the RoleArn">
                      Open the <strong className="font-semibold text-slate-200">Outputs</strong> tab, copy the value named <strong className="font-semibold text-slate-200">RoleArn</strong>, then return here and paste it.
                    </ConnectionStep>
                  </ol>
                </div>

                <button className="primary-button mt-7 min-w-60 py-3.5" onClick={beginConnection} disabled={authLoading || connectionLoading}>
                  {primaryButtonText}
                </button>
                {!session && !authLoading && (
                  <p className="mt-3 text-xs leading-5 text-slate-500">
                    You will create a free account first so your connection and reports are saved.
                  </p>
                )}
                <p className="mt-4 text-sm text-slate-500">Takes about 2 minutes. Keep this tab open while you finish in AWS.</p>
                <p className="mx-auto mt-6 max-w-lg border-t border-[#334155] pt-5 text-sm leading-6 text-slate-400">
                  After verification, you will choose an AWS region and start a cost analysis. CloudCost Analyzer reads supported resource, usage, and cost data to prepare prioritized recommendations. It never runs changes in your account.
                </p>
                {error && <p role="alert" className="mt-4 text-sm leading-6 text-[#f49a89]">{error}</p>}
                {error && session && (
                  <button
                    type="button"
                    className="secondary-button mt-3 justify-center"
                    onClick={() => void recoverConnection()}
                    disabled={connectionLoading}
                  >
                    Sign in again
                  </button>
                )}
              </>
            )}

            {view === "waiting" && (
              <>
                <div className="mx-auto mb-5 flex w-fit items-center gap-2 rounded-full border border-emerald-500/20 bg-emerald-500/[0.08] px-3 py-1.5 text-xs font-semibold text-emerald-300">
                  <span className="h-1.5 w-1.5 animate-pulse rounded-full bg-emerald-500" />
                  AWS setup in progress
                </div>
                <h1 className="text-3xl font-bold tracking-tight text-white sm:text-4xl">Complete the setup in AWS</h1>
                <p className="mx-auto mt-5 max-w-lg text-base leading-7 text-slate-400">
                  Keep this page open. In the AWS tab, wait for the setup status to show <strong className="font-semibold text-slate-200">CREATE_COMPLETE</strong>. Then open <strong className="font-semibold text-slate-200">Outputs</strong> and copy the <strong className="font-semibold text-slate-200">RoleArn</strong> value.
                </p>
                <div className="mx-auto mt-6 grid max-w-lg grid-cols-3 gap-2 text-center text-xs text-slate-400">
                  <div className="rounded-lg border border-[#334155] bg-[#0f172a] px-2 py-3"><span className="mb-1 block font-semibold text-emerald-300">1</span>Wait for completion</div>
                  <div className="rounded-lg border border-[#334155] bg-[#0f172a] px-2 py-3"><span className="mb-1 block font-semibold text-emerald-300">2</span>Open Outputs</div>
                  <div className="rounded-lg border border-[#334155] bg-[#0f172a] px-2 py-3"><span className="mb-1 block font-semibold text-emerald-300">3</span>Copy RoleArn</div>
                </div>
                <form className="mx-auto mt-8 max-w-lg text-left" onSubmit={verify}>
                  <label className="mb-2 block text-sm font-semibold text-slate-200" htmlFor="role-arn">Paste the RoleArn from AWS</label>
                  <input
                    id="role-arn"
                    className="field py-3.5"
                    value={roleArn}
                    onChange={(event) => setRoleArn(event.target.value)}
                    placeholder="arn:aws:iam::123456789012:role/CloudCostReadOnlyRole"
                    aria-label="Role ARN"
                    aria-invalid={Boolean(roleArnError)}
                    aria-describedby={roleArnError ? "role-arn-error" : undefined}
                    autoFocus
                  />
                  {roleArnError && <p id="role-arn-error" role="alert" className="mt-3 text-sm leading-6 text-[#f49a89]">{roleArnError}</p>}
                  <button className="primary-button mt-3 w-full py-3.5" disabled={!roleArnIsValid || verifying}>
                    {verifying && <span className="mr-2 h-4 w-4 animate-spin rounded-full border-2 border-[#07110d]/25 border-t-[#07110d]" aria-hidden="true" />}
                    {verifying ? "Verifying secure access…" : "Verify & Connect"}
                  </button>
                  <button
                    type="button"
                    className="mx-auto mt-4 block text-sm font-semibold text-emerald-400 transition hover:text-emerald-300 disabled:cursor-not-allowed disabled:text-slate-600"
                    onClick={reopenAwsSetup}
                    disabled={!connection?.stack_url}
                  >
                    Open AWS account setup again
                  </button>
                  <p className="mt-3 text-center text-xs leading-5 text-slate-500">
                    Verification confirms that CloudCost Analyzer can use the approved read-only connection. No AWS credentials are stored.
                  </p>
                  {error && <p role="alert" className="mt-4 rounded-xl border border-[#f49a89]/30 bg-[#f49a89]/10 px-4 py-3 text-sm leading-6 text-[#f49a89]">{error}</p>}
                </form>
              </>
            )}

            {view === "upgrade" && (
              <>
                <div className="mx-auto mb-5 flex w-fit items-center gap-2 rounded-full border border-[#f2c777]/25 bg-[#f2c777]/10 px-3 py-1.5 text-xs font-semibold text-[#f2c777]">
                  Optional read-only update
                </div>
                <h1 className="text-3xl font-bold tracking-tight text-white sm:text-4xl">Update your AWS connection</h1>
                <p className="mx-auto mt-5 max-w-lg text-base leading-7 text-slate-400">
                  Your existing connection still works. This update adds read-only EKS lifecycle, MSK, Transfer Family, Savings Plans, RDS reservations, and AWS rightsizing checks for broader FinOps coverage.
                </p>

                <div className="mx-auto mt-7 max-w-lg rounded-xl border border-[#334155] bg-[#0f172a] p-5 text-left">
                  <p className="text-sm font-semibold text-white">Update the existing stack — do not create a second one</p>
                  <ol className="mt-4 space-y-4">
                    <ConnectionStep number="1" title="Open your CloudFormation stacks">
                      Select the existing <strong className="font-semibold text-slate-200">CloudCostReadOnlyRole</strong> stack and choose <strong className="font-semibold text-slate-200">Update</strong>.
                    </ConnectionStep>
                    <ConnectionStep number="2" title="Replace the current template">
                      Choose the Amazon S3 template URL option and paste the versioned URL below. Keep the existing parameter values.
                    </ConnectionStep>
                    <ConnectionStep number="3" title="Finish and verify">
                      Review the read-only permission change, complete the update, then return here and verify it.
                    </ConnectionStep>
                  </ol>
                  <div className="mt-5 rounded-lg border border-[#334155] bg-[#111827] p-3">
                    <p className="text-xs font-semibold uppercase tracking-wider text-slate-500">Version {connection?.recommended_template_version?.replace(/^v/, "") ?? "4"} template URL</p>
                    <p className="mt-2 break-all font-mono text-xs leading-5 text-slate-300">
                      {connection?.upgrade_template_url || "Template URL unavailable"}
                    </p>
                    <button
                      type="button"
                      className="mt-2 text-xs font-semibold text-emerald-400 hover:text-emerald-300"
                      onClick={() => void copyUpgradeTemplateUrl()}
                      disabled={!connection?.upgrade_template_url}
                    >
                      Copy template URL
                    </button>
                  </div>
                </div>

                <div className="mx-auto mt-7 flex max-w-lg flex-col gap-3 sm:flex-row sm:justify-center">
                  <button className="primary-button justify-center" onClick={openAwsUpdate} disabled={!connection?.upgrade_console_url}>
                    Open AWS update
                  </button>
                  <button className="secondary-button justify-center" onClick={() => void verifyUpgrade()} disabled={verifying}>
                    {verifying ? "Verifying update…" : "Verify connection update"}
                  </button>
                </div>
                <p className="mx-auto mt-4 max-w-lg text-xs leading-5 text-slate-500">
                  The role ARN and External ID remain unchanged. CloudCost Analyzer still cannot modify or delete AWS resources.
                </p>
                {upgradeVerified && (
                  <p className="mt-5 text-sm font-semibold text-emerald-300">Connection updated successfully. Returning to your workspace…</p>
                )}
                {error && <p role="alert" className="mt-5 rounded-xl border border-[#f49a89]/30 bg-[#f49a89]/10 px-4 py-3 text-sm leading-6 text-[#f49a89]">{error}</p>}
                <button type="button" className="mt-5 text-sm font-semibold text-slate-400 hover:text-white" onClick={() => navigate("/workspace", { replace: true })}>
                  Return to workspace
                </button>
              </>
            )}
          </div>
        </section>
      </main>
    </div>
  );
}

function ConnectionStep({ number, title, children }: { number: string; title: string; children: React.ReactNode }) {
  return (
    <li className="flex gap-3">
      <span className="grid h-7 w-7 shrink-0 place-items-center rounded-full bg-emerald-500/10 text-xs font-bold text-emerald-300">{number}</span>
      <div>
        <p className="text-sm font-semibold text-slate-200">{title}</p>
        <p className="mt-1 text-sm leading-6 text-slate-400">{children}</p>
      </div>
    </li>
  );
}
