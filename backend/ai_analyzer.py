"""AI-powered AWS cost analysis through OpenRouter's compatible API."""

from __future__ import annotations

import json
import logging
import os
import time
from typing import Any

from dotenv import load_dotenv
from openai import OpenAI, OpenAIError


load_dotenv()
logger = logging.getLogger(__name__)


def _bounded_int(name: str, default: int, minimum: int, maximum: int) -> int:
    try:
        value = int(os.getenv(name, str(default)))
    except (TypeError, ValueError):
        return default
    return max(minimum, min(value, maximum))


class AIAnalyzerError(RuntimeError):
    """Base exception for AI analysis failures."""


class OpenRouterConfigurationError(AIAnalyzerError):
    """Raised when the OpenRouter API key is not configured."""


ANALYSIS_SCHEMA: dict[str, Any] = {
    "name": "aws_cost_analysis",
    "strict": True,
    "schema": {
        "type": "object",
        "additionalProperties": False,
        "properties": {
            "summary": {"type": "string"},
            "estimated_savings": {"type": "string"},
            "issues": {
                "description": (
                    "Evidence-backed AWS cost optimization opportunities. Healthy "
                    "resources and generic best-practice advice must be omitted."
                ),
                "type": "array",
                "items": {
                    "type": "object",
                    "additionalProperties": False,
                    "properties": {
                        "title": {"type": "string"},
                        "issue_type": {
                            "type": "string",
                            "enum": [
                                "over-provisioned",
                                "unused",
                                "misconfigured",
                                "wrong-pricing-tier",
                                "cost-optimization",
                            ],
                        },
                        "resource_name": {"type": ["string", "null"]},
                        "resource_type": {"type": ["string", "null"]},
                        "severity": {
                            "type": "string",
                            "enum": ["high", "medium", "low"],
                        },
                        "confidence": {
                            "type": "string",
                            "enum": ["high", "medium"],
                            "description": (
                                "Confidence in the opportunity based on supplied AWS "
                                "inventory, utilization, configuration, and cost data."
                            ),
                        },
                        "description": {"type": "string"},
                        "estimated_savings": {"type": "string"},
                        "evidence_type": {
                            "type": "string",
                            "enum": [
                                "measured-spend",
                                "measured-utilization",
                                "resource-state",
                                "resource-age",
                                "coverage-gap",
                                "configuration",
                            ],
                        },
                        "evidence": {
                            "type": "string",
                            "minLength": 1,
                            "description": (
                                "Observed fact that independently confirms the "
                                "cost issue without future measurement."
                            ),
                        },
                        "fix_commands": {
                            "type": "array",
                            "items": {"type": "string"},
                        },
                    },
                    "required": [
                        "title",
                        "issue_type",
                        "resource_name",
                        "resource_type",
                        "severity",
                        "confidence",
                        "description",
                        "estimated_savings",
                        "evidence_type",
                        "evidence",
                        "fix_commands",
                    ],
                },
            },
        },
        "required": ["summary", "estimated_savings", "issues"],
    },
}


def _resources_for_ai(resources: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """Remove customer-defined tag values before data leaves the backend."""
    sanitized: list[dict[str, Any]] = []
    for resource in resources:
        safe = dict(resource)
        tags = safe.pop("tags", None)
        if isinstance(tags, dict):
            # Tag keys help the advisor assess governance coverage; values may
            # contain customer names, email addresses, or internal identifiers.
            safe["tag_keys"] = sorted(str(key) for key in tags)
        sanitized.append(safe)
    return sanitized


def _build_prompt(
    resources: list[dict[str, Any]],
    cost_summary: dict[str, Any],
    confirmed_findings: list[dict[str, Any]],
) -> str:
    resource_json = json.dumps(
        _resources_for_ai(resources), indent=2, ensure_ascii=False
    )
    cost_json = json.dumps(cost_summary, indent=2, ensure_ascii=False)
    finding_json = json.dumps(confirmed_findings, indent=2, ensure_ascii=False)
    return f"""Analyze this AWS resource inventory for potential cloud cost waste.

The primary reader is a business leader or engineering manager. Write the summary
as a concise executive briefing: lead with the financial opportunity, explain why
it matters to the business, and avoid unexplained AWS jargon. Report only actionable,
evidence-backed opportunities; do not present healthy resources as opportunities.
Keep each finding understandable to a non-specialist while preserving enough
technical detail for an engineer to act.

Write like an experienced FinOps consultant, not like AWS Cost Explorer. Optimize
for decisions: what is wasting money, what should happen first, why it was detected,
how confident the evidence is, and what business outcome is expected. Make the
briefing specific to the supplied workload and its measured spend drivers; do not
pad it with generic AWS best practices.

Evaluate potential issues in these categories:
- over-provisioning
- unused or idle resources
- costly misconfigurations
- inappropriate pricing tiers or SKUs
- concrete cost optimization opportunities

Assess each potential observation using the supplied AWS facts:

- CONFIRMED: the supplied inventory or cost data proves a concrete cost problem
  right now, with no additional monitoring needed. Examples include an EBS volume
  with attachments=0, an Elastic IP with associated=false, or a quantified coverage
  gap directly supported by Cost Explorer data.
- NEEDS_MONITORING: any observation that requires future CPU, memory, network,
  storage, age, activity, ownership, or business-context evidence before it becomes
  a real issue. Examples include checking utilization before resizing or reviewing
  whether an attached/in-use resource is still needed.

Return confirmed and directly evidence-backed items in the `issues` array. Omit NEEDS_MONITORING
items: do not return them with a low severity, placeholder savings, review status,
or verification command. Do not return healthy facts such as "all volumes are
attached" or "all Elastic IPs are associated" as issues. If nothing is CONFIRMED,
return `issues: []`, set estimated_savings to "No confirmed savings identified",
and write a short positive summary saying that no verifiable cost issues were found
in the supplied data. An empty array is correct and must never be padded.

For every returned issue, classify issue_type as over-provisioned, unused,
misconfigured, wrong-pricing-tier, or cost-optimization; assign high, medium, or low
severity; and provide safe, actionable AWS CLI fix commands. Every returned issue
must include either a real dollar estimate grounded in supplied spend data OR an
unambiguous observed factual basis proving current billable waste. Populate
evidence_type and evidence with that exact observed basis. Never invent resource
names, IDs, metrics, utilization, age, or prices. Do not attribute service-level
spend to a specific resource unless the inventory supports that conclusion. Keep
aggregate savings conservative and within relevant observed spend.
Set confidence to high when resource state or measured spend directly proves the
issue, and medium when measured utilization or configuration supports the opportunity
but its savings amount remains an estimate.

Evidence and safety rules:
- The resource audit is scoped to the selected Region. Account-wide Cost
  Explorer totals, Savings Plans recommendations, RDS reservation
  recommendations, and service spend are financial context only. Never return
  them as selected-Region findings and never imply that account-wide savings
  belong to the selected Region.
- Use `selected_region`, `selected_region_cost_30d`, and
  `selected_region_by_service` for the regional narrative. Never cite
  `total_cost_30d` or `by_service` as regional spend. Account-wide purchase
  recommendations belong only in a clearly separate organization-wide context.
- Treat AWS recommendations as supporting evidence, not as your conclusion.
  Explain the business decision using workload stability, utilization,
  resource state, operational risk, and payback evidence supplied by the scan.
- Missing tags are governance metadata, not evidence that a resource is idle.
  Do not return missing tags, ownership metadata, policy compliance, or other
  governance observations as cost findings.
- Never classify an S3 bucket as unused without activity, object-count, or storage
  evidence. When that evidence is absent, omit the bucket from issues entirely.
- A resource with protected=true is part of CloudCost Analyzer's control plane. Do not
  recommend deleting, stopping, resizing, or otherwise changing it.
- Do not output destructive commands such as aws s3 rb, delete-*, terminate-*, or
  commands using --force. Prefer read-only verification commands. Describe a
  controlled remediation in prose only after evidence supports it.
- Do not call an EC2 instance or EBS volume over-provisioned from size alone.
  Without utilization evidence it is NEEDS_MONITORING and must be omitted.

Order confirmed issues by business priority: highest credible savings and lowest
operational risk first. Descriptions should state the expected business outcome,
observed evidence, and recommended owner/action. Treat CLI commands as
implementation notes, not as the headline of the recommendation.

AWS Cost Explorer summary for the last 30 days:
{cost_json}

AWS resources:
{resource_json}

Backend-confirmed findings (always retain these):
{finding_json}

The backend-confirmed findings above were produced by strict rules and must remain
in the result. You may add other findings when the supplied inventory, measured
utilization, configuration, or spend data provides a concrete factual basis. Do
not limit your review to the backend-confirmed list. Do not turn a healthy resource
or a suggestion to collect future measurements into a finding.
"""


def _parse_json_response(content: str) -> dict[str, Any]:
    """Parse JSON, tolerating markdown fences used by some free providers."""
    candidate = content.strip()
    if candidate.startswith("```"):
        lines = candidate.splitlines()
        if lines and lines[0].lstrip().startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        candidate = "\n".join(lines).strip()

    attempts = [candidate]
    object_start = candidate.find("{")
    object_end = candidate.rfind("}")
    if object_start >= 0 and object_end > object_start:
        attempts.append(candidate[object_start : object_end + 1])

    for attempt in attempts:
        try:
            parsed = json.loads(attempt)
        except json.JSONDecodeError:
            continue
        if isinstance(parsed, dict):
            return parsed
    raise AIAnalyzerError(
        "The analysis service returned an incomplete response. Please run the analysis again."
    )


def _completion_content(completion: Any) -> str:
    """Normalize response content across OpenRouter's free providers."""
    choices = getattr(completion, "choices", None)
    if not choices:
        return ""
    message = getattr(choices[0], "message", None)
    content = getattr(message, "content", "")
    if isinstance(content, str):
        return content
    if isinstance(content, list):
        parts: list[str] = []
        for part in content:
            if isinstance(part, str):
                parts.append(part)
            elif isinstance(part, dict) and isinstance(part.get("text"), str):
                parts.append(part["text"])
            else:
                text = getattr(part, "text", None)
                if isinstance(text, str):
                    parts.append(text)
        return "".join(parts)
    return ""


def _deterministic_analysis(
    resources: list[dict[str, Any]], confirmed_findings: list[dict[str, Any]]
) -> dict[str, Any]:
    services = sorted(
        {
            str(resource.get("type", "")).replace("_", " ")
            for resource in resources
            if resource.get("type")
        }
    )
    if not confirmed_findings:
        summary = (
            f"No verifiable cost issues were found in this run. We checked "
            f"{len(resources)} resources"
            + (f" across {', '.join(services)}" if services else "")
            + "; the available evidence does not confirm any current waste."
        )
        savings = "No confirmed savings identified"
    else:
        quantified = sum(
            1
            for finding in confirmed_findings
            if finding.get("estimated_monthly_savings")
        )
        candidates = len(confirmed_findings) - quantified
        summary = (
            f"The evidence-based review identified {quantified} quantified savings "
            f"{'action' if quantified == 1 else 'actions'} and {candidates} additional "
            f"evidence-backed optimization or governance "
            f"{'candidate' if candidates == 1 else 'candidates'} across "
            f"{len(resources)} scanned resources. Prioritize monetary impact first, "
            "then assign the remaining validation work to service owners."
        )
        savings = "Confirmed avoidable AWS charges identified"
    return {
        "summary": summary,
        "estimated_savings": savings,
        "issues": confirmed_findings,
        "methodology": "deterministic-rules-v1",
        "services_scanned": services,
    }


def analyze_resources(
    resources: list[dict[str, Any]],
    cost_summary: dict[str, Any],
    confirmed_findings: list[dict[str, Any]],
) -> dict[str, Any]:
    """Combine strict backend findings with an evidence-led AI review."""
    deterministic = _deterministic_analysis(resources, confirmed_findings)
    api_key = os.getenv("OPENROUTER_API_KEY")
    if not api_key:
        logger.warning("OPENROUTER_API_KEY missing; using deterministic report narrative")
        return deterministic

    client = OpenAI(
        api_key=api_key,
        base_url="https://openrouter.ai/api/v1",
        timeout=float(_bounded_int("OPENROUTER_TIMEOUT_SECONDS", 40, 10, 90)),
        # A report already has deterministic findings. SDK retries can multiply
        # latency without improving the customer-visible result.
        max_retries=0,
        default_headers={
            "HTTP-Referer": os.getenv("OPENROUTER_SITE_URL", "http://localhost:5173"),
            "X-OpenRouter-Title": "CloudCost Analyzer",
        },
    )

    request_arguments = {
        "model": os.getenv("OPENROUTER_MODEL", "openrouter/free"),
        "temperature": 0.1,
        "max_tokens": _bounded_int("OPENROUTER_MAX_TOKENS", 1800, 800, 3000),
        "messages": [
            {
                "role": "system",
                "content": (
                    "You are an AWS FinOps advisor serving business leaders and "
                    "engineering managers. Find evidence-backed cost opportunities "
                    "from the supplied AWS state and measurements. Never manufacture "
                    "facts and never present healthy resources as findings."
                ),
            },
            {
                "role": "user",
                "content": _build_prompt(resources, cost_summary, confirmed_findings),
            },
        ],
    }
    started_at = time.monotonic()
    try:
        # JSON mode is supported by more OpenRouter providers than strict JSON
        # Schema. Do one bounded request; never make the user wait for a second
        # full provider attempt when deterministic findings are already ready.
        completion = client.chat.completions.create(
            **request_arguments,
            response_format={"type": "json_object"},
            extra_body={
                "provider": {"require_parameters": True},
                "reasoning": {"effort": "low", "exclude": True},
            },
        )
    except OpenAIError as exc:
        logger.warning(
            "OpenRouter analysis unavailable after %.1fs (%s); using backend findings",
            time.monotonic() - started_at,
            type(exc).__name__,
        )
        return deterministic

    content = _completion_content(completion)
    if not content:
        logger.warning(
            "OpenRouter returned no usable message content after %.1fs; using backend findings",
            time.monotonic() - started_at,
        )
        return deterministic

    try:
        analysis = _parse_json_response(content)
    except (AIAnalyzerError, AttributeError, TypeError, ValueError):
        logger.exception("OpenRouter returned unusable JSON; using backend findings")
        return deterministic
    issues = analysis.get("issues")
    if not isinstance(issues, list):
        logger.warning("OpenRouter response omitted the issues array; using backend findings")
        return deterministic

    # Backend findings cannot be removed by the model. De-duplicate using the
    # resource identity and issue category while preserving the model's order.
    merged: list[dict[str, Any]] = []
    seen: set[tuple[str, str]] = set()
    for issue in [*confirmed_findings, *issues]:
        if not isinstance(issue, dict):
            continue
        if issue.get("resource_type") in {
            "savings_plan_recommendation",
            "rds_reservation_recommendation",
        }:
            # Account-wide commitment inputs are rendered separately from the
            # selected-region recommendations.
            continue
        evidence = issue.get("evidence")
        confidence = issue.get("confidence")
        if not isinstance(evidence, str) or not evidence.strip():
            logger.warning("Discarding AI finding without evidence: %r", issue.get("title"))
            continue
        if confidence not in {"high", "medium"}:
            logger.warning("Discarding AI finding without usable confidence: %r", issue.get("title"))
            continue
        key = (
            str(issue.get("resource_name") or "").lower(),
            str(issue.get("issue_type") or "").lower(),
        )
        if key in seen:
            continue
        seen.add(key)
        merged.append(issue)

    summary = analysis.get("summary")
    savings = analysis.get("estimated_savings")
    return {
        "summary": summary.strip() if isinstance(summary, str) and summary.strip() else deterministic["summary"],
        "estimated_savings": savings.strip() if isinstance(savings, str) and savings.strip() else deterministic["estimated_savings"],
        "issues": merged,
        "methodology": "aws-openrouter-analysis-v1",
        "services_scanned": deterministic["services_scanned"],
    }
