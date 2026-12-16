import { Link } from "react-router";
import { BrandIcon } from "../components/Navbar";

function LegalLayout({ title, children }: { title: string; children: React.ReactNode }) {
  return (
    <main className="min-h-screen bg-[#0b1220] px-5 py-12 text-slate-300 sm:px-8">
      <article className="mx-auto max-w-3xl">
        <a className="mb-8 flex w-fit items-center gap-3 rounded-lg focus:outline-none focus-visible:ring-2 focus-visible:ring-emerald-500/40" href="/" aria-label="CloudCost Analyzer home">
          <BrandIcon compact />
          <span className="display-font font-extrabold text-white">CloudCost Analyzer</span>
        </a>
        <h1 className="mt-8 text-4xl font-extrabold tracking-tight text-white">{title}</h1>
        <div className="mt-10 space-y-8 text-sm leading-7">{children}</div>
        <footer className="mt-12 flex flex-wrap gap-5 border-t border-[#334155] pt-6 text-sm">
          <Link to="/terms" className="text-emerald-400">Terms</Link>
          <Link to="/privacy" className="text-emerald-400">Privacy</Link>
        </footer>
      </article>
    </main>
  );
}

function Section({ title, children }: { title: string; children: React.ReactNode }) {
  return <section><h2 className="text-xl font-bold text-white">{title}</h2><div className="mt-3 space-y-3">{children}</div></section>;
}

export function Terms() {
  return <LegalLayout title="Terms of Use">
    <Section title="1. Educational project"><p>This application is an open-source DevOps capstone project. It is provided for learning purposes, as is, without warranty of any kind, and is not a commercial service.</p></Section>
    <Section title="2. Your AWS account"><p>The analyzer uses a read-only IAM role that you create in your own AWS account. You are responsible for the AWS resources, IAM roles, and any AWS charges (for example Cost Explorer API calls) in accounts you connect.</p></Section>
    <Section title="3. Recommendations"><p>Findings are generated from AWS APIs and an optional AI model. Review every recommendation before acting on it; the authors are not liable for infrastructure changes you make.</p></Section>
  </LegalLayout>;
}

export function Privacy() {
  return <LegalLayout title="Privacy Notice">
    <Section title="1. What is stored"><p>Whoever deploys this application stores account emails, password hashes, AWS connection metadata (role ARN, external ID, account ID), and analysis reports in their own PostgreSQL database.</p></Section>
    <Section title="2. Third parties"><p>Resource and cost summaries may be sent to the configured OpenRouter model to write the executive summary. No AWS credentials are stored; access uses short-lived STS sessions.</p></Section>
    <Section title="3. Operator responsibility"><p>If you deploy this project for others, you are the data controller and must publish your own privacy terms.</p></Section>
  </LegalLayout>;
}
