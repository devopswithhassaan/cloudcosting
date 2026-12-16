import { useEffect, useState } from 'react'
import {
  ArrowRight, BarChart3, Check, ChevronDown, CircleCheck, Cloud, Code2,
  Database, Eye, Gauge, Layers3, LockKeyhole, Menu, ScanSearch, Server,
  ShieldCheck, Sparkles, X, Zap
} from 'lucide-react'

const navLinks = [
  ['Product', '#how-it-works'],
  ['Security', '#security'],
  ['FAQ', '#faq'],
]

function Logo() {
  return <a className="logo" href="/" aria-label="CloudCost Analyzer home">CloudCost<span>Analyzer</span></a>
}

function Navbar() {
  const [open, setOpen] = useState(false)
  const [scrolled, setScrolled] = useState(false)
  useEffect(() => {
    const onScroll = () => setScrolled(window.scrollY > 16)
    onScroll()
    window.addEventListener('scroll', onScroll, { passive: true })
    return () => window.removeEventListener('scroll', onScroll)
  }, [])
  return <header className={`navbar ${scrolled ? 'scrolled' : ''}`}>
    <div className="nav-inner">
      <Logo />
      <nav className="desktop-nav" aria-label="Primary navigation">
        {navLinks.map(([label, href]) => <a key={href} href={href}>{label}</a>)}
      </nav>
      <a className="desktop-signin" href="/login?next=%2Fworkspace">Sign in</a>
      <a className="btn btn-sm btn-primary desktop-cta" href="/connect-aws">Get Started <ArrowRight size={15} /></a>
      <button className="menu-button" onClick={() => setOpen(!open)} aria-expanded={open} aria-controls="mobile-nav" aria-label="Toggle navigation">
        {open ? <X /> : <Menu />}
      </button>
    </div>
    {open && <nav id="mobile-nav" className="mobile-nav" aria-label="Mobile navigation">
      {navLinks.map(([label, href]) => <a key={href} href={href} onClick={() => setOpen(false)}>{label}</a>)}
      <a href="/login?next=%2Fworkspace" onClick={() => setOpen(false)}>Sign in to workspace</a>
      <a className="btn btn-primary" href="/connect-aws" onClick={() => setOpen(false)}>Get Started</a>
    </nav>}
  </header>
}

const Severity = ({ level }: { level: 'High' | 'Medium' | 'Low' }) =>
  <span className={`severity ${level.toLowerCase()}`}><i />{level}</span>

function DashboardPreview({ detailed = false }: { detailed?: boolean }) {
  const findings = [
    { icon: Database, title: 'Unattached EBS volume', id: 'vol-0a12••••93f', severity: 'High' as const, confidence: 'High', evidence: 'State: available · 0 attachments', savings: '$18.40/mo' },
    { icon: Zap, title: 'Unassociated Elastic IP', id: 'eipalloc-07bc••••e2a', severity: 'Medium' as const, confidence: 'High', evidence: 'No associated instance or interface' },
    { icon: Layers3, title: 'NAT Gateway with no traffic', id: 'nat-04d8••••71c', severity: 'Low' as const, confidence: 'Medium', evidence: '0 bytes processed in sampled period' },
  ]
  return <div className={`dashboard ${detailed ? 'detailed' : ''}`} aria-label="Illustrative AWS cost analysis report preview">
    <div className="dash-topbar">
      <div className="dash-brand"><span><BarChart3 size={14} /></span> Analysis report</div>
      <div className="region"><i /> us-east-1 <ChevronDown size={12} /></div>
    </div>
    <div className="dash-body">
      <div className="dash-heading">
        <div><small>ANALYSIS COMPLETE</small><h3>AWS cost overview</h3></div>
        <span className="sample-label">ILLUSTRATIVE DATA</span>
      </div>
      <div className="metric-grid">
        <div><span>RESOURCES SCANNED</span><strong>42</strong><small>Across 11 services</small></div>
        <div><span>OPPORTUNITIES</span><strong>3</strong><small>Prioritized findings</small></div>
        <div><span>REGION ANALYZED</span><strong>1</strong><small>us-east-1</small></div>
      </div>
      <div className="findings-head"><strong>Prioritized findings</strong><span>Confidence &amp; evidence included</span></div>
      <div className="findings">
        {findings.slice(0, detailed ? 3 : 2).map((f) => <article className="finding" key={f.title}>
          <div className="finding-icon"><f.icon size={17} /></div>
          <div className="finding-copy">
            <div className="finding-title"><strong>{f.title}</strong><Severity level={f.severity} /></div>
            <code>{f.id}</code>
            <p>{f.title === 'Unattached EBS volume' ? 'Review and remove the unused volume after confirming retention requirements.' : f.title === 'Unassociated Elastic IP' ? 'Release the address if it is no longer reserved for an active workload.' : 'Validate the observation window, then remove the gateway if it is no longer required.'}</p>
            <div className="evidence"><ScanSearch size={14} /> {f.evidence}</div>
            <div className="finding-meta"><span>Confidence <b>{f.confidence}</b></span>{f.savings && <span>Est. savings <b>{f.savings}</b></span>}<button type="button">Show technical details <ChevronDown size={13} /></button></div>
          </div>
        </article>)}
      </div>
    </div>
  </div>
}

function Hero() {
  return <section className="hero" id="top">
    <div className="hero-grid container">
      <div className="hero-copy reveal">
        <h1><span>AI-powered</span><span>AWS cost</span><span>optimization</span></h1>
        <p>Find wasted AWS spend in minutes and give engineering and finance the evidence to act. No agents, no software installation, and no access to change your infrastructure.</p>
        <div className="hero-actions">
          <a href="/connect-aws" className="btn btn-primary">Get Started <ArrowRight size={17} /></a>
          <a href="#sample-report" className="btn btn-secondary">View Sample Report</a>
        </div>
        <div className="trust-note"><ShieldCheck size={17} /> Secure, read-only AWS access <span /> No credit card required</div>
      </div>
      <div className="hero-visual reveal"><DashboardPreview /></div>
    </div>
  </section>
}

const trustItems = [
  [Eye, 'Read-only AWS access'], [LockKeyhole, 'No customer access keys'], [Code2, 'No installed agents'],
  [ScanSearch, 'Evidence-backed recommendations'], [CircleCheck, 'Human-approved remediation']
]

function TrustStrip() {
  return <section className="trust-strip" aria-label="Trust indicators"><div className="container trust-items">
    {trustItems.map(([Icon, text]) => <div key={String(text)}><Icon size={18} /><span>{String(text)}</span></div>)}
  </div></section>
}

const steps = [
  ['01', 'Connect your AWS account', 'Approve a secure, read-only connection from your own AWS environment.'],
  ['02', 'Select an AWS region', 'Choose any enabled region in your account for a focused analysis.'],
  ['03', 'Scan cost & usage signals', 'CloudCost Analyzer reviews supported resources, costs, and utilization evidence.'],
  ['04', 'Review prioritized actions', 'Share clear opportunities with engineering and finance before any change is made.'],
]

function HowItWorks() {
  return <section className="section" id="how-it-works"><div className="container">
    <div className="section-heading"><div><span className="kicker">HOW IT WORKS</span><h2>From AWS connection to<br/>clearer decisions.</h2></div><p>A guided, customer-approved workflow designed to give teams useful evidence without adding operational risk. CloudCost Analyzer never executes remediation commands.</p></div>
    <div className="steps">{steps.map(([n, title, copy]) => <article className="step" key={n}><span>{n}</span><div><h3>{title}</h3><p>{copy}</p></div></article>)}</div>
  </div></section>
}

function SampleReport() {
  return <section className="section report-section" id="sample-report"><div className="container">
    <div className="section-heading centered"><div><span className="kicker">SAMPLE REPORT</span><h2>Evidence your team can act on.</h2></div><p>Every recommendation connects a business-friendly action to the AWS signals behind it—so teams can review the why before deciding what to do.</p></div>
    <div className="report-wrap"><DashboardPreview detailed /></div>
  </div></section>
}

const benefits = [
  [Eye, 'Read-only by design', 'Evaluate opportunities without granting permission to modify workloads.'],
  [Code2, 'No software installation', 'Start without deploying agents or changing application code.'],
  [Sparkles, 'AI-assisted analysis', 'Turn infrastructure and cost signals into focused recommendations.'],
  [ScanSearch, 'Evidence included', 'Understand what triggered each finding before planning a response.'],
  [Gauge, 'Fast regional analysis', 'Focus on one enabled AWS region at a time and get to the signal faster.'],
  [BarChart3, 'Built for shared decisions', 'Give engineering, finance, and FinOps a common view of priorities.'],
]

function Benefits() {
  return <section className="section" id="benefits"><div className="container">
    <div className="section-heading"><div><span className="kicker">WHY CLOUDCOST ANALYZER</span><h2>Built for confident<br/>cost decisions.</h2></div><p>CloudCost Analyzer helps teams move from a broad AWS bill to a short, explainable list of opportunities worth reviewing.</p></div>
    <div className="benefit-grid">{benefits.map(([Icon, title, copy]) => <article key={String(title)}><div className="benefit-icon"><Icon size={20} /></div><h3>{String(title)}</h3><p>{String(copy)}</p></article>)}</div>
  </div></section>
}

function Security() {
  return <section className="section security-section" id="security"><div className="container security-grid">
    <div><span className="kicker">SECURITY BY DESIGN</span><h2>Insight without control of your infrastructure.</h2><p className="lead">CloudCost Analyzer is designed to observe supported AWS signals—not operate your environment. Your team remains in control of every remediation decision.</p>
      <details><summary>Technical security details <ChevronDown size={16} /></summary><div className="details-copy">Each connection uses a customer-created cross-account IAM role with explicit read-only permissions and a unique External ID. Analysis history is associated with the authenticated customer. CloudCost Analyzer cannot modify, stop, resize, or delete resources.</div></details>
    </div>
    <div className="security-panel">
      <div className="shield"><ShieldCheck size={30} /></div>
      <h3>Your AWS credentials stay yours.</h3>
      <ul>
        <li><Check /> Never submit AWS access keys or secret keys</li>
        <li><Check /> Customer-approved cross-account AWS role</li>
        <li><Check /> Explicit permissions limited to supported read APIs</li>
        <li><Check /> Unique External ID for each connection</li>
        <li><Check /> Human review required for recommendations and CLI commands</li>
      </ul>
    </div>
  </div></section>
}

const services = ['EC2', 'EBS', 'Elastic IP', 'NAT Gateway', 'RDS', 'Load Balancing', 'Lambda', 'ECS', 'S3', 'Cost Explorer', 'CloudWatch']

function Services() {
  return <section className="services-section"><div className="container services-grid"><div><span className="kicker">SUPPORTED AWS COVERAGE</span><h2>Focused on the services that shape your bill.</h2><p>CloudCost Analyzer currently scans supported infrastructure, cost, and utilization signals. Coverage is expanding.</p></div><div className="service-list">{services.map(s => <div key={s}><Cloud size={17} /><span>{s}</span><Check size={14} /></div>)}</div></div></section>
}

type FormData = { email: string; name: string; company: string; role: string; challenge: string }
const emptyForm: FormData = { email: '', name: '', company: '', role: '', challenge: '' }

function WaitlistForm() {
  const [form, setForm] = useState(emptyForm)
  const [errors, setErrors] = useState<Partial<FormData>>({})
  const [success, setSuccess] = useState(false)
  function submit(e: React.FormEvent) {
    e.preventDefault()
    const next: Partial<FormData> = {}
    if (!form.name.trim()) next.name = 'Please enter your full name.'
    if (!form.email.trim()) next.email = 'Please enter your work email.'
    else if (!/^[^\s@]+@[^\s@]+\.[^\s@]+$/.test(form.email)) next.email = 'Enter a valid email address.'
    setErrors(next)
    if (Object.keys(next).length) return
    // Production: replace this local mock with the waitlist API request.
    const prior = JSON.parse(localStorage.getItem('cloudcost_waitlist') || '[]')
    localStorage.setItem('cloudcost_waitlist', JSON.stringify([...prior, { ...form, createdAt: new Date().toISOString() }]))
    setSuccess(true)
  }
  if (success) return <div className="success-state" role="status" aria-live="polite"><div><CircleCheck size={32} /></div><h3>Request saved on this device.</h3><p>Thanks, {form.name.split(' ')[0]}. This static preview has stored your request locally. In production, the form will connect to the CloudCost Analyzer waitlist service.</p><button className="btn btn-secondary" onClick={() => { setSuccess(false); setForm(emptyForm) }}>Submit another request</button></div>
  const field = (key: keyof FormData, label: string, optional = false, textarea = false) => <label className={textarea ? 'full' : ''}><span>{label} {optional && <small>Optional</small>}</span>{textarea ? <textarea value={form[key]} onChange={e => setForm({ ...form, [key]: e.target.value })} placeholder="Tell us what makes AWS cost management difficult today." /> : <input value={form[key]} onChange={e => setForm({ ...form, [key]: e.target.value })} type={key === 'email' ? 'email' : 'text'} aria-invalid={!!errors[key]} aria-describedby={errors[key] ? `${key}-error` : undefined} placeholder={key === 'email' ? 'you@company.com' : key === 'name' ? 'Alex Morgan' : key === 'company' ? 'Company name' : 'e.g. Engineering Manager'} />}{errors[key] && <em id={`${key}-error`}>{errors[key]}</em>}</label>
  return <form className="waitlist-form" onSubmit={submit} noValidate aria-live="polite"><div className="form-grid">{field('email', 'Work email')} {field('name', 'Full name')} {field('company', 'Company name', true)} {field('role', 'Job role', true)} {field('challenge', 'Main AWS cost challenge', true, true)}</div><button className="btn btn-primary btn-block" type="submit">Request Early Access <ArrowRight size={17} /></button><p className="form-note"><LockKeyhole size={13} /> Static preview: submissions stay in this browser until a production API is connected.</p></form>
}

function EarlyAccess() {
  return <section className="section early-section" id="early-access"><div className="container early-grid"><div><span className="kicker">EARLY ACCESS</span><h2>Make your next AWS cost review more focused.</h2><p className="lead">Tell us a little about your team. We’re building CloudCost Analyzer with engineering, finance, and FinOps leaders who want clear evidence before taking action.</p><div className="mini-trust"><div><ShieldCheck /><span><b>Read-only access</b><small>No permission to change resources</small></span></div><div><ScanSearch /><span><b>Transparent findings</b><small>AWS evidence included</small></span></div></div></div><div className="form-card"><WaitlistForm /></div></div></section>
}

const faqs = [
  ['Does CloudCost Analyzer modify my AWS resources?', 'No. Access is read-only, and CloudCost Analyzer does not execute remediation commands.'],
  ['Do I need to provide AWS access keys?', 'No. Customers connect using a customer-approved cross-account AWS role.'],
  ['What AWS permissions are required?', 'Explicit read-only permissions for the AWS services CloudCost Analyzer scans, including supported inventory, cost, and utilization APIs.'],
  ['Is my AWS data secure?', 'CloudCost Analyzer uses a read-only connection, a unique External ID, authenticated access, and customer-specific analysis history. We do not make unsupported claims of perfect security or certifications.'],
  ['Which AWS services are supported?', 'Current coverage includes EC2, EBS, Elastic IP, NAT Gateway, RDS, Load Balancing, Lambda, ECS, S3, Cost Explorer, and CloudWatch. Coverage is expanding.'],
  ['Does CloudCost Analyzer scan every region automatically?', 'No. You select one enabled AWS region per analysis and can choose any enabled region available in your account.'],
  ['Does CloudCost Analyzer guarantee savings?', 'No. CloudCost Analyzer identifies evidence-backed opportunities for human review. Actual savings depend on pricing, utilization, architecture, and implementation decisions.'],
]

function FAQ() {
  return <section className="section faq-section" id="faq"><div className="container faq-grid"><div><span className="kicker">FAQ</span><h2>Questions, answered clearly.</h2><p>This is an open-source DevOps capstone project. Read the repository README to deploy your own copy.</p></div><div className="faq-list">{faqs.map(([q, a]) => <details key={q}><summary>{q}<ChevronDown size={18} /></summary><p>{a}</p></details>)}</div></div></section>
}

function Footer() {
  return <><section className="final-cta"><div className="container"><span className="kicker">READY WHEN YOU ARE</span><h2>Turn AWS complexity into<br/>clearer cost decisions.</h2><p>Give engineering and business teams the same evidence, priorities, and path to action.</p><div><a href="/connect-aws" className="btn btn-primary">Get Started <ArrowRight size={17} /></a><a href="#sample-report" className="btn btn-secondary">View Sample Report</a></div></div></section>
    <footer><div className="container footer-grid"><div><Logo /><p>AI-assisted, read-only AWS cost analysis for teams that value clarity and control.</p></div><div><h3>Product</h3><a href="#how-it-works">How it works</a><a href="#sample-report">Sample report</a></div><div><h3>Company</h3><a href="/privacy">Privacy</a><a href="/terms">Terms</a><a href="#security">Security</a></div></div><div className="container footer-bottom"><span>Open-source DevOps capstone project. Educational use only.</span><span>Built for clearer cloud decisions.</span></div></footer></>
}

export default function App() {
  useEffect(() => {
    const els = document.querySelectorAll('.reveal, .section-heading, .step, .report-wrap, .security-panel, .pricing-card, .form-card')
    const io = new IntersectionObserver(entries => entries.forEach(e => e.isIntersecting && e.target.classList.add('visible')), { threshold: 0.12 })
    els.forEach(el => io.observe(el))
    return () => io.disconnect()
  }, [])
  return <><a href="#main" className="skip-link">Skip to content</a><Navbar /><main id="main"><Hero /><TrustStrip /><HowItWorks /><SampleReport /><Benefits /><Security /><Services /><FAQ /></main><Footer /></>
}
