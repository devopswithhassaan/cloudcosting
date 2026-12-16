import { Fragment, useEffect, useMemo, useState } from "react";
import { Link, useLocation, useParams } from "react-router";
import { apiFetch } from "../api";
import { useAuth } from "../AuthContext";
import type {
  AnalysisResponse,
  HistoryItem,
  Issue,
  ScanError,
} from "../types";

interface CoverageRow {
  key: string;
  service: string;
  resources: number | null;
  status: "Check passed" | "Evidence available" | "Confirmed opportunity" | "Optimization candidate" | "No confirmed issue" | "Insufficient evidence";
  basis: string;
}

interface FindingGroup {
  key: string;
  title: string;
  issues: Issue[];
  monthlyImpact: number | null;
  currency: string;
  confidence: "high" | "medium";
  owner: string;
  action: string;
  timing: string;
  difficulty: "Low" | "Medium" | "High";
  risk: "Low" | "Medium" | "High";
  expectedOutcome: string;
  priority: "P1" | "P2" | "P3";
  effort: string;
  roi: "Very high return" | "High return" | "Moderate return" | "Strategic opportunity";
  quantified: boolean;
}

function storedReport(analysisId: string): AnalysisResponse | null {
  const value = sessionStorage.getItem(`analysis:${analysisId}`);
  if (!value) return null;
  try {
    return JSON.parse(value) as AnalysisResponse;
  } catch {
    sessionStorage.removeItem(`analysis:${analysisId}`);
    return null;
  }
}

function normalized(value: string): string {
  return value.toLowerCase().replace(/[^a-z0-9]+/g, " ").trim();
}

function money(currency: string, value: number): string {
  try {
    return new Intl.NumberFormat(undefined, {
      style: "currency",
      currency,
      maximumFractionDigits: 2,
    }).format(value);
  } catch {
    return `${currency} ${value.toFixed(2)}`;
  }
}

function numericCost(value: string | null | undefined): number | null {
  if (!value || value === "unavailable") return null;
  const parsed = Number(value);
  return Number.isFinite(parsed) ? parsed : null;
}

function isConfirmedSaving(issue: Issue): boolean {
  return numericCost(issue.estimated_monthly_savings) !== null;
}

function isQuantifiedAction(issue: Issue): boolean {
  return numericCost(issue.estimated_monthly_savings) !== null;
}

function responsibilityFor(issue: Issue): {
  owner: string;
  action: string;
  timing: string;
  difficulty: "Low" | "Medium" | "High";
  risk: "Low" | "Medium" | "High";
  expectedOutcome: string;
} {
  const service = serviceKey(issue.resource_type ?? "");
  if (service === "eks" || service === "eks node groups") {
    return {
      owner: "Platform / Infrastructure",
      action: "Validate workload compatibility, capacity and upgrade plan.",
      timing: issue.severity === "high" ? "This sprint" : "Next planning cycle",
      difficulty: "High",
      risk: "Medium",
      expectedOutcome: "Reduce avoidable platform cost while preserving workload reliability.",
    };
  }
  if (service === "s3") {
    return {
      owner: "Storage or workload owner",
      action: "Review object age and access patterns before changing lifecycle rules.",
      timing: "Within 30 days",
      difficulty: "Low",
      risk: "Low",
      expectedOutcome: "Lower storage cost without changing application behavior.",
    };
  }
  if (service === "rds") {
    return {
      owner: "Database / Application owner",
      action: "Validate availability, recovery and performance requirements.",
      timing: issue.severity === "high" ? "This sprint" : "Within 30 days",
      difficulty: "Medium",
      risk: "Medium",
      expectedOutcome: "Align database capacity and commercial terms with observed demand.",
    };
  }
  if (service === "ec2" || service === "auto scaling") {
    return {
      owner: "Workload engineering owner",
      action: "Run a compatibility and performance validation before changing capacity.",
      timing: issue.severity === "high" ? "This sprint" : "Within 30 days",
      difficulty: "Medium",
      risk: "Medium",
      expectedOutcome: "Reduce compute run rate while maintaining workload performance.",
    };
  }
  if (service === "cloudwatch logs" || service === "cloudwatch alarms" || service === "cloudwatch custom metrics") {
    return {
      owner: "Observability owner",
      action: "Confirm operational and retention requirements, then remove avoidable usage.",
      timing: "Within 30 days",
      difficulty: "Low",
      risk: "Low",
      expectedOutcome: "Reduce observability spend without losing required operational history.",
    };
  }
  return {
    owner: "Service owner",
    action: "Validate the supporting evidence and operational dependency before remediation.",
    timing: issue.severity === "high" ? "This sprint" : "Next planning cycle",
    difficulty: "Medium",
    risk: "Medium",
    expectedOutcome: "Remove the evidenced waste without creating avoidable operational impact.",
  };
}

function priorityFor(issue: Issue, quantified: boolean): "P1" | "P2" | "P3" {
  if (quantified && (issue.severity === "high" || issue.confidence === "high")) return "P1";
  if (quantified || issue.severity === "high") return "P2";
  return "P3";
}

function spendServiceKey(service: string): string | null {
  const value = normalized(service);
  if (value.includes("managed streaming") || value.includes("kafka")) return "msk";
  if (value.includes("elastic kubernetes") || value.includes("eks")) return "eks";
  if (value.includes("relational database") || value.includes("rds")) return "rds";
  if (value.includes("elastic compute") || value.includes("ec2")) return "ec2";
  if (value.includes("simple storage") || value.includes("s3")) return "s3";
  if (value.includes("lambda")) return "lambda";
  if (value.includes("cloudwatch")) return "cloudwatch";
  if (value.includes("nat gateway")) return "nat gateway";
  return null;
}

function groupFindings(issues: Issue[]): FindingGroup[] {
  const grouped = new Map<string, FindingGroup>();
  for (const issue of issues) {
    const responsibility = responsibilityFor(issue);
    const quantified = isQuantifiedAction(issue);
    const key = [
      issue.resource_type ?? "resource",
      normalized(issue.title),
      issue.severity,
      responsibility.owner,
      responsibility.timing,
      quantified ? "quantified" : "candidate",
    ].join("|");
    const monthly = numericCost(issue.estimated_monthly_savings);
    const existing = grouped.get(key);
    if (existing) {
      existing.issues.push(issue);
      if (monthly !== null) {
        existing.monthlyImpact = (existing.monthlyImpact ?? 0) + monthly;
      }
      if (issue.confidence === "medium" || issue.confidence === "moderate" || issue.confidence === "low") {
        existing.confidence = "medium";
      }
      continue;
    }
    grouped.set(key, {
      key,
      title: issue.title,
      issues: [issue],
      monthlyImpact: monthly,
      currency: issue.savings_currency ?? "USD",
      confidence: issue.confidence === "high" ? "high" : "medium",
      owner: issue.owner ?? responsibility.owner,
      action: responsibility.action,
      timing: responsibility.timing,
      difficulty: issue.difficulty
        ? `${issue.difficulty[0].toUpperCase()}${issue.difficulty.slice(1)}` as "Low" | "Medium" | "High"
        : responsibility.difficulty,
      risk: issue.operational_risk
        ? `${issue.operational_risk[0].toUpperCase()}${issue.operational_risk.slice(1)}` as "Low" | "Medium" | "High"
        : responsibility.risk,
      expectedOutcome: issue.expected_outcome ?? responsibility.expectedOutcome,
      priority: issue.priority && issue.priority !== "P4" ? issue.priority : priorityFor(issue, quantified),
      effort: issue.estimated_effort ?? (
        responsibility.difficulty === "Low" ? "1–2 hours"
          : responsibility.difficulty === "Medium" ? "1–3 days"
            : "One sprint"
      ),
      roi: issue.roi_label === "very_high" ? "Very high return"
        : issue.roi_label === "high" ? "High return"
          : issue.roi_label === "moderate" ? "Moderate return"
            : quantified ? "High return" : "Strategic opportunity",
      quantified,
    });
  }
  return [...grouped.values()].sort((left, right) => (
    Number(right.quantified) - Number(left.quantified)
    || (right.monthlyImpact ?? -1) - (left.monthlyImpact ?? -1)
    || left.title.localeCompare(right.title)
  ));
}

function limitationMessage(error: ScanError): string {
  const message = error.message.toLowerCase();
  if (
    message.includes("parameter validation failed")
    || message.includes("invalidparameter")
  ) {
    return `${error.service} in ${error.region}: the service check could not be completed because of an internal request error.`;
  }
  if (message.includes("access denied") || message.includes("unauthorized")) {
    return `${error.service} in ${error.region}: the required read-only permission was unavailable.`;
  }
  if (message.includes("aws api error") || message.includes("aws sdk error")) {
    return `${error.service} in ${error.region}: AWS could not complete this read-only check.`;
  }
  return `${error.service} in ${error.region}: ${error.message}`;
}

function serviceKey(value: string): string {
  const key = normalized(value);
  const aliases: Record<string, string> = {
    "ec2 instance": "ec2",
    "ec2 instances": "ec2",
    "ebs volume": "ebs",
    "ebs volumes": "ebs",
    "ebs gp2 migration": "ebs",
    "ebs snapshot": "ebs snapshots",
    "ebs snapshots": "ebs snapshots",
    "elastic ips": "elastic ip",
    "nat gateways": "nat gateway",
    "rds instance": "rds",
    "rds databases": "rds",
    "elastic load balancing": "load balancing",
    "load balancer": "load balancing",
    "load balancers": "load balancing",
    "lambda function": "lambda",
    "lambda functions": "lambda",
    "ecs cluster": "ecs",
    "ecs clusters": "ecs",
    "eks cluster": "eks",
    "eks clusters": "eks",
    "eks node group": "eks node groups",
    "eks node groups": "eks node groups",
    "msk cluster": "msk",
    "msk clusters": "msk",
    "transfer server": "aws transfer family",
    "transfer servers": "aws transfer family",
    "cloudwatch log group": "cloudwatch logs",
    "cloudwatch log groups": "cloudwatch logs",
    "ecr repository": "ecr",
    "ecr repositories": "ecr",
    "cost anomaly": "cost anomalies",
    "s3 bucket": "s3",
    "s3 buckets": "s3",
    "savings plan recommendation": "savings plans",
    "rds reservation recommendation": "rds reservations",
    "compute optimizer ec2": "ec2",
    "compute optimizer ebs": "ebs",
    "compute optimizer lambda": "lambda",
    "compute optimizer rds": "rds",
    "ec2 schedule": "ec2",
    "ec2 spot candidate": "ec2",
    "ec2 graviton candidate": "ec2",
    "auto scaling group": "auto scaling",
    "vpc endpoint": "vpc endpoints",
    "cloudwatch alarm": "cloudwatch alarms",
    "cloudwatch metric inventory": "cloudwatch custom metrics",
    "cross az transfer": "cross-az transfer",
    "internet egress": "internet egress",
  };
  return aliases[key] ?? key;
}

function serviceLabel(value: string): string {
  const key = serviceKey(value);
  const labels: Record<string, string> = {
    "ec2": "EC2",
    "ebs": "EBS",
    "ebs snapshots": "EBS Snapshots",
    "elastic ip": "Elastic IPs",
    "nat gateway": "NAT Gateways",
    "rds": "RDS",
    "load balancing": "Load Balancing",
    "lambda": "Lambda",
    "ecs": "ECS",
    "eks": "EKS",
    "eks node groups": "EKS Node Groups",
    "msk": "MSK",
    "aws transfer family": "AWS Transfer Family",
    "cloudwatch logs": "CloudWatch Logs",
    "ecr": "ECR",
    "cost anomalies": "Cost Anomalies",
    "s3": "S3",
    "savings plans": "Savings Plans",
    "rds reservations": "RDS Reservations",
    "compute optimizer": "Compute Optimizer",
    "cost explorer": "Cost Explorer",
    "cloudwatch": "CloudWatch",
    "cross-az transfer": "Cross-AZ transfer",
    "internet egress": "Internet egress",
    "auto scaling": "Auto Scaling",
    "vpc endpoints": "VPC endpoints",
    "cloudwatch alarms": "CloudWatch alarms",
    "cloudwatch custom metrics": "CloudWatch custom metrics",
  };
  return labels[key] ?? value.replace(/_/g, " ").replace(/\b\w/g, (letter) => letter.toUpperCase());
}

function errorMatches(error: ScanError, key: string): boolean {
  const errorService = normalized(error.service);
  if (errorService.startsWith("compute optimizer") && key !== "compute optimizer") {
    return false;
  }
  const aliases: Record<string, string[]> = {
    "ec2": ["ec2", "ec2 instances"],
    "ebs": ["ebs", "ebs volumes"],
    "ebs snapshots": ["ebs snapshot", "ebs snapshots"],
    "elastic ip": ["elastic ip", "elastic ips"],
    "nat gateway": ["nat gateway", "nat gateways"],
    "rds": ["rds", "rds databases"],
    "load balancing": ["load balancer", "load balancers", "elb"],
    "lambda": ["lambda", "lambda functions"],
    "ecs": ["ecs", "ecs clusters"],
    "eks": ["eks", "eks clusters"],
    "eks node groups": ["eks node group", "eks node groups"],
    "msk": ["msk", "msk clusters"],
    "aws transfer family": ["aws transfer family", "transfer family"],
    "cloudwatch logs": ["cloudwatch logs"],
    "ecr": ["ecr"],
    "s3": ["s3", "s3 buckets"],
    "savings plans": ["savings plans", "savings plans recommendations"],
    "rds reservations": ["rds reservation", "rds reservation recommendations"],
    "compute optimizer": ["compute optimizer"],
    "cost explorer": ["cost explorer"],
    "cloudwatch": ["cloudwatch", "cloudwatch metrics"],
    "cross-az transfer": ["cross-az transfer", "data transfer"],
    "internet egress": ["internet egress"],
    "auto scaling": ["auto scaling"],
    "vpc endpoints": ["vpc endpoint"],
    "cloudwatch alarms": ["cloudwatch alarm"],
    "cloudwatch custom metrics": ["cloudwatch custom metric"],
  };
  return (aliases[key] ?? [key]).some((alias) => errorService.includes(alias));
}

function conclusiveCheckBasis(
  key: string,
  resources: Record<string, unknown>[],
): string | null {
  if (!resources.length) return null;
  if (
    key === "ebs"
    && resources.every((resource) => Number(resource.attachments ?? 0) > 0)
  ) {
    return "All reviewed volumes have an attachment.";
  }
  if (
    key === "elastic ip"
    && resources.every((resource) => resource.associated === true)
  ) {
    return "All reviewed addresses are associated.";
  }
  return null;
}

function buildCoverage(
  report: AnalysisResponse,
  issues: Issue[],
): CoverageRow[] {
  const auditServices = [
    "EC2",
    "EBS",
    "EBS snapshots",
    "Elastic IP",
    "NAT Gateway",
    "RDS",
    "Load Balancing",
    "Lambda",
    "ECS",
    "EKS",
    "EKS node groups",
    "MSK",
    "AWS Transfer Family",
    "CloudWatch Logs",
    "ECR",
    "S3",
    "Savings Plans",
    "RDS Reservations",
    "Compute Optimizer",
    "Cost Anomalies",
    "Cost Explorer",
    "CloudWatch",
    "Cross-AZ transfer",
    "Internet egress",
    "Auto Scaling",
    "VPC endpoints",
    "CloudWatch alarms",
    "CloudWatch custom metrics",
  ];
  const itemizedInventoryAvailable = report.resources.length > 0;
  const grouped = new Map<string, Record<string, unknown>[]>();
  for (const resource of report.resources) {
    const key = serviceKey(String(resource.type ?? ""));
    if (!key) continue;
    grouped.set(key, [...(grouped.get(key) ?? []), resource]);
  }
  const keys = new Set(grouped.keys());
  for (const service of report.analysis.services_scanned ?? []) {
    const key = serviceKey(service);
    if (key) keys.add(key);
  }
  for (const service of auditServices) keys.add(serviceKey(service));

  const serviceOrder = new Map(
    auditServices.map((service, index) => [serviceKey(service), index]),
  );
  return Array.from(keys).sort(
    (left, right) => (
      (serviceOrder.get(left) ?? 999) - (serviceOrder.get(right) ?? 999)
      || left.localeCompare(right)
    ),
  ).map((key) => {
    const resources = grouped.get(key) ?? [];
    const matchingIssues = issues.filter(
      (issue) => serviceKey(issue.resource_type ?? "") === key,
    );
    const matchingErrors = report.scan_errors.filter((error) => errorMatches(error, key));
    if (matchingIssues.length) {
      const confirmed = matchingIssues.some(isConfirmedSaving);
      return {
        key,
        service: serviceLabel(key),
        resources: resources.length || null,
        status: confirmed ? "Confirmed opportunity" : "Optimization candidate",
        basis: `${matchingIssues.length} evidence-backed ${matchingIssues.length === 1 ? "finding" : "findings"}.`,
      };
    }
    if (matchingErrors.length) {
      return {
        key,
        service: serviceLabel(key),
        resources: resources.length || null,
        status: "Insufficient evidence",
        basis: "AWS data access was incomplete for this check.",
      };
    }
    if (key === "cost explorer") {
      const costAvailable = Boolean(
        report.cost_summary
        && report.cost_summary.total_cost_30d !== "unavailable",
      );
      return {
        key,
        service: serviceLabel(key),
        resources: null,
        status: costAvailable ? "Evidence available" : "Insufficient evidence",
        basis: costAvailable
          ? "The last 30 days of AWS spend were retrieved."
          : "Recent AWS spend was not available.",
      };
    }
    if (key === "savings plans") {
      const recommendation = report.cost_summary?.savings_plan_recommendation;
      const available = recommendation?.available === true;
      return {
        key,
        service: serviceLabel(key),
        resources: null,
        status: available ? "Evidence available" : "Insufficient evidence",
        basis: available
          ? "AWS Cost Explorer returned a one-year Compute Savings Plan purchase recommendation."
          : "AWS Savings Plans recommendation data was unavailable for this analysis.",
      };
    }
    if (key === "rds reservations") {
      const recommendation = report.cost_summary?.rds_reservation_recommendation;
      const applicable = (grouped.get("rds") ?? []).length > 0;
      const available = recommendation?.available === true;
      return {
        key,
        service: serviceLabel(key),
        resources: null,
        status: available
          ? "Evidence available"
          : applicable ? "Insufficient evidence" : "Check passed",
        basis: available
          ? "AWS Cost Explorer returned a one-year RDS reservation purchase recommendation."
          : applicable
            ? "AWS RDS reservation recommendation data was unavailable."
            : "No RDS instances were present, so this commitment check was not applicable.",
      };
    }
    if (key === "compute optimizer") {
      const recommendations =
        report.cost_summary?.rightsizing_recommendations ?? [];
      const status = report.cost_summary?.compute_optimizer_status;
      const evaluated = status?.evaluated_resources ?? [];
      const ec2Resources = grouped.get("ec2") ?? [];
      const incomplete = evaluated.filter(
        (item) => Number(item.lookback_days ?? 0) < 14,
      );
      const optimizerErrors = report.scan_errors.filter(
        (error) => normalized(error.service).startsWith("compute optimizer"),
      );
      let state: CoverageRow["status"] = "Insufficient evidence";
      let basis = "Compute Optimizer enrollment state could not be verified.";
      if (status?.enrolled === false) {
        basis = "Compute Optimizer is not enrolled. Enable it before treating an empty recommendation list as a clean result.";
      } else if (
        normalized(status?.enhanced_infrastructure_metrics ?? "") !== "active"
      ) {
        basis = "Compute Optimizer enhanced infrastructure metrics are not active for EC2 rightsizing.";
      } else if (incomplete.length) {
        const shortest = Math.min(...incomplete.map((item) => Number(item.lookback_days ?? 0)));
        basis = `Rightsizing lookback window incomplete (${shortest}/14 days) for ${incomplete.length} evaluated ${incomplete.length === 1 ? "resource" : "resources"}.`;
      } else if (recommendations.length) {
        state = "Confirmed opportunity";
        basis = `${recommendations.length} AWS-generated rightsizing ${recommendations.length === 1 ? "recommendation" : "recommendations"} with measured savings.`;
      } else if (
        status?.enrolled
        && ec2Resources.length > 0
        && evaluated.length >= ec2Resources.length
        && optimizerErrors.length === 0
      ) {
        state = "Check passed";
        basis = `Compute Optimizer evaluated ${evaluated.length} EC2 resources with a complete lookback and returned no recommendation.`;
      } else if (optimizerErrors.length) {
        basis = "AWS Compute Optimizer could not complete the rightsizing evaluation.";
      } else {
        basis = "Not every discovered EC2 instance was present in Compute Optimizer's evaluated-resource response.";
      }
      return {
        key,
        service: serviceLabel(key),
        resources: null,
        status: state,
        basis,
      };
    }
    if (key === "cloudwatch") {
      const supported = report.resources.filter((resource) => (
        ["ec2", "ebs", "nat gateway", "rds", "lambda", "load balancing", "aws transfer family"]
          .includes(serviceKey(String(resource.type ?? "")))
      ));
      const withDatapoints = supported.filter((resource) => {
        const metrics = resource.metrics_14d;
        if (!metrics || typeof metrics !== "object") return false;
        return Object.values(metrics as Record<string, { datapoints?: unknown }>).some(
          (metric) => Number(metric?.datapoints ?? 0) > 0,
        );
      });
      return {
        key,
        service: serviceLabel(key),
        resources: supported.length || null,
        status: supported.length && withDatapoints.length < supported.length
          ? "Insufficient evidence"
          : itemizedInventoryAvailable ? "Evidence available" : "No confirmed issue",
        basis: supported.length
          ? `${withDatapoints.length} of ${supported.length} supported resources returned utilization datapoints.`
          : itemizedInventoryAvailable
            ? "No discovered resources required a CloudWatch utilization check."
            : "CloudWatch was included in the scan; resource-level counts are not itemized in this historical view.",
      };
    }
    if (key === "cross-az transfer") {
      const transfer = report.cost_summary?.data_transfer;
      return {
        key,
        service: serviceLabel(key),
        resources: null,
        status: transfer?.available ? "Evidence available" : "Insufficient evidence",
        basis: transfer?.available
          ? "AWS Cost Explorer usage types were checked for same-Region Availability Zone transfer charges."
          : "Regional transfer billing evidence was unavailable.",
      };
    }
    if (key === "msk" && resources.length) {
      const withMetrics = resources.filter((resource) => {
        const metrics = resource.advanced_metrics_14d;
        if (!metrics || typeof metrics !== "object") return false;
        return Object.values(metrics as Record<string, { datapoints?: unknown }>).some(
          (metric) => Number(metric?.datapoints ?? 0) > 0,
        );
      }).length;
      return {
        key,
        service: serviceLabel(key),
        resources: resources.length,
        status: withMetrics === resources.length ? "Evidence available" : "Insufficient evidence",
        basis: `${withMetrics} of ${resources.length} clusters returned broker-level CPU, storage, and throughput telemetry.`,
      };
    }
    if ((key === "eks" || key === "eks node groups") && resources.length) {
      const eksClusters = grouped.get("eks") ?? [];
      const withMetrics = eksClusters.filter((resource) => {
        const metrics = resource.advanced_metrics_14d;
        if (!metrics || typeof metrics !== "object") return false;
        return Object.values(metrics as Record<string, { datapoints?: unknown }>).some(
          (metric) => Number(metric?.datapoints ?? 0) > 0,
        );
      }).length;
      return {
        key,
        service: serviceLabel(key),
        resources: resources.length,
        status: withMetrics === eksClusters.length && eksClusters.length
          ? "Evidence available"
          : "Insufficient evidence",
        basis: eksClusters.length
          ? `${withMetrics} of ${eksClusters.length} clusters returned Container Insights pod and node telemetry.`
          : "Node-group capacity was inventoried, but no matching cluster telemetry was available.",
      };
    }
    if (!resources.length) {
      if (!itemizedInventoryAvailable && report.resource_count > 0) {
        return {
          key,
          service: serviceLabel(key),
          resources: null,
          status: "No confirmed issue",
          basis: "Service scan completed; resource-level counts are not itemized in this historical view.",
        };
      }
      return {
        key,
        service: serviceLabel(key),
        resources: 0,
        status: "Check passed",
        basis: "Service scan completed; no resources of this type were present.",
      };
    }
    const checkBasis = conclusiveCheckBasis(key, resources);
    if (checkBasis) {
      return {
        key,
        service: serviceLabel(key),
        resources: resources.length,
        status: "Check passed",
        basis: checkBasis,
      };
    }
    if (key === "s3") {
      const emptyBuckets = resources.filter(
        (resource) => resource.current_objects_empty === true,
      ).length;
      if (emptyBuckets > 0) {
        return {
          key,
          service: serviceLabel(key),
          resources: resources.length,
          status: "Evidence available",
          basis: `${emptyBuckets} ${emptyBuckets === 1 ? "bucket has" : "buckets have"} no current objects; versions and incomplete uploads still require review.`,
        };
      }
    }
    return {
      key,
      service: serviceLabel(key),
      resources: resources.length || null,
      status: "No confirmed issue",
      basis: "Reviewed evidence did not confirm current waste.",
    };
  });
}

function reportConfidence(
  report: AnalysisResponse,
  coverage: CoverageRow[],
  costAvailable: boolean,
): { label: "High" | "Moderate" | "Limited"; explanation: string } {
  const incomplete = coverage.filter((row) => row.status === "Insufficient evidence").length;
  if (!report.resource_count || (coverage.length > 0 && incomplete >= coverage.length)) {
    return {
      label: "Limited",
      explanation: "Too little complete AWS evidence was available for a broad conclusion.",
    };
  }
  const allChecksConclusive = coverage.every(
    (row) => (
      row.status === "Check passed"
      || row.status === "Evidence available"
      || row.status === "Confirmed opportunity"
      || row.status === "Optimization candidate"
    ),
  );
  if (
    !report.scan_errors.length
    && costAvailable
    && coverage.length > 0
    && allChecksConclusive
  ) {
    return {
      label: "High",
      explanation: "Resource state, service coverage, and recent AWS spend were available.",
    };
  }
  return {
    label: "Moderate",
    explanation: report.scan_errors.length
      ? "Specific completed checks are reliable, but missing AWS data prevents a complete cost assessment."
      : "The available evidence supports the listed checks, but does not prove that every resource is fully optimized.",
  };
}

function coverageStatusClass(status: CoverageRow["status"]): string {
  if (status === "Confirmed opportunity") return "text-[#b42318]";
  if (status === "Optimization candidate") return "text-[#9a6700]";
  if (status === "Check passed") return "text-emerald-400";
  if (status === "Evidence available") return "text-[#7cc7ed]";
  if (status === "Insufficient evidence") return "text-[#936200]";
  return "text-slate-400";
}

function serviceHealth(row: CoverageRow): "Optimized" | "Opportunity found" | "Requires validation" | "Insufficient visibility" | "Not applicable" {
  if (row.resources === 0) return "Not applicable";
  if (row.status === "Confirmed opportunity") return "Opportunity found";
  if (row.status === "Optimization candidate" || row.status === "No confirmed issue") return "Requires validation";
  if (row.status === "Insufficient evidence") return "Insufficient visibility";
  return "Optimized";
}

function auditCompleteness(
  coverage: CoverageRow[],
): number {
  if (!coverage.length) return 0;
  const complete = coverage.filter(
    (row) => row.status !== "Insufficient evidence" && row.status !== "No confirmed issue",
  ).length;
  return Math.round((complete / coverage.length) * 100);
}

export default function Report() {
  const { analysisId = "" } = useParams();
  const location = useLocation();
  const initialReport =
    (location.state as AnalysisResponse | null) ??
    storedReport(analysisId);
  const [report, setReport] = useState<AnalysisResponse | null>(initialReport);
  const [loadingReport, setLoadingReport] = useState(!initialReport);
  const reportId = report?.analysis_id;

  useEffect(() => {
    if (report || !analysisId) return;
    let active = true;
    apiFetch<{ analyses: HistoryItem[] }>("/api/history")
      .then(({ analyses }) => {
        if (!active) return;
        const item = analyses.find((analysis) => analysis.id === analysisId);
        if (!item) return;
        const restored: AnalysisResponse = {
          analysis_id: item.id,
          created_at: item.created_at,
          region: item.region,
          resource_count: item.resources_scanned,
          resources: [],
          cost_summary: item.cost_summary,
          scan_errors: item.scan_errors,
          analysis: item.analysis_result,
        };
        sessionStorage.setItem(`analysis:${item.id}`, JSON.stringify(restored));
        setReport(restored);
      })
      .finally(() => {
        if (active) setLoadingReport(false);
      });
    return () => { active = false; };
  }, [analysisId, report]);

  const reportData = useMemo(() => {
    if (!report) return null;
    const confirmedIssues = report.analysis.issues.filter((issue) => {
      if (
        issue.resource_type === "savings_plan_recommendation"
        || issue.resource_type === "rds_reservation_recommendation"
      ) {
        return false;
      }
      const valid = Boolean(issue.evidence_type && issue.evidence?.trim());
      if (!valid) {
        console.error("Suppressed cost opportunity without supporting evidence", {
          analysisId: report.analysis_id,
          resource: issue.resource_name,
          title: issue.title,
        });
      }
      return valid;
    });
    const coverage = buildCoverage(report, confirmedIssues);
    const costAvailable = Boolean(
      report.cost_summary
      && report.cost_summary.total_cost_30d !== "unavailable",
    );
    const accountSpend = numericCost(report.cost_summary?.total_cost_30d);
    const regionSpend = numericCost(report.cost_summary?.selected_region_cost_30d);
    const regionalTopServices = [...(
      report.cost_summary?.selected_region_by_service ?? []
    )]
      .filter((item) => numericCost(item.cost) !== null)
      .sort((left, right) => Number(right.cost) - Number(left.cost))
      .slice(0, 5);
    const accountTopServices = [...(report.cost_summary?.by_service ?? [])]
      .filter((item) => numericCost(item.cost) !== null)
      .sort((left, right) => Number(right.cost) - Number(left.cost))
      .slice(0, 5);
    const quantifiedIssues = confirmedIssues.filter(isQuantifiedAction);
    const validationCandidates = confirmedIssues.filter((issue) => !isQuantifiedAction(issue));
    const materialBlindSpots = regionalTopServices.flatMap((service) => {
      const key = spendServiceKey(service.service);
      if (!key) return [];
      const coverageRow = coverage.find((row) => row.key === key);
      if (coverageRow?.status !== "Insufficient evidence") return [];
      const cost = numericCost(service.cost);
      return cost === null ? [] : [{
        service: service.service,
        cost,
        coverage: coverageRow.basis,
      }];
    });
    const confidence = reportConfidence(report, coverage, costAvailable);
    const limitations = [
      ...report.scan_errors.map(limitationMessage),
      ...(!costAvailable
        ? ["Recent Cost Explorer spend was not available for this analysis."]
        : []),
    ];
    return {
      confirmedIssues,
      coverage,
      costAvailable,
      accountSpend,
      regionSpend,
      regionalTopServices,
      accountTopServices,
      confidence,
      limitations,
      quantifiedIssues,
      validationCandidates,
      materialBlindSpots,
    };
  }, [report]);

  if (loadingReport) {
    return <div className="card p-10 text-center text-sm text-slate-400">Loading report…</div>;
  }
  if (!report || !reportData) {
    return (
      <div className="card p-10 text-center">
        <h1 className="text-2xl font-semibold text-white">Report not available</h1>
        <p className="mt-2 text-slate-500">Open this report from History or run a new analysis.</p>
        <Link className="primary-button mt-6" to="/workspace">Return to dashboard</Link>
      </div>
    );
  }

  const {
    confirmedIssues,
    coverage,
    costAvailable,
    accountSpend,
    regionSpend,
    regionalTopServices,
    accountTopServices,
    confidence,
    limitations,
    quantifiedIssues,
    validationCandidates,
    materialBlindSpots,
  } = reportData;
  const noIssues = confirmedIssues.length === 0;
  const quantifiedMonthly = quantifiedIssues.reduce(
    (total, issue) => total + (numericCost(issue.estimated_monthly_savings) ?? 0),
    0,
  );
  const reportCurrency = report.analysis.quantified_savings?.currency
    ?? report.cost_summary?.currency
    ?? "USD";
  const actionGroups = groupFindings(confirmedIssues);
  const savingsPlan = report.cost_summary?.savings_plan_recommendation;
  const rdsReservation = report.cost_summary?.rds_reservation_recommendation;
  const annualSavings = quantifiedMonthly * 12;
  const savingsPercentage = regionSpend && regionSpend > 0
    ? (quantifiedMonthly / regionSpend) * 100
    : null;
  const highestImpact = actionGroups[0] ?? null;
  const completeness = auditCompleteness(coverage);
  const organizationWideAvailable = Boolean(
    accountSpend !== null
    && (
      savingsPlan?.available
      || rdsReservation?.available
      || accountTopServices.length
    ),
  );

  return (
    <div className="report-page">
      <div className="mb-8 flex flex-wrap items-end justify-between gap-5">
        <div>
          <p className="eyebrow mb-3">Savings intelligence report</p>
          <h1 className="text-3xl font-bold tracking-tight text-white sm:text-4xl">
            {report.region === "all-regions" ? "All AWS regions" : report.region}
            <span className="ml-3 align-middle text-sm font-medium tracking-normal text-slate-500">Audit scope</span>
          </h1>
          <div className="mt-3 flex flex-wrap gap-x-5 gap-y-1 text-xs text-slate-500">
            <span>{new Date(report.created_at ?? Date.now()).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}</span>
            <span>Report ID: {report.analysis_id}</span>
            <span>
              Method: {report.analysis.methodology ?? "deterministic-rules-v1"} · AWS Cost Explorer, Compute Optimizer, CloudWatch and public pricing
            </span>
          </div>
        </div>
        <div className="flex flex-wrap gap-2" data-no-print>
          <button className="secondary-button" onClick={() => window.print()}>Save as PDF</button>
          <Link className="secondary-button" to="/workspace">New analysis</Link>
        </div>
      </div>

      <section className="card mb-5 border-l-4 border-l-emerald-500 p-6">
        <p className="text-xs font-bold uppercase tracking-widest text-emerald-300">Executive summary</p>
        <p className="mt-3 max-w-5xl text-xl font-semibold leading-8 text-white">
          {quantifiedMonthly > 0
            ? `${money(reportCurrency, quantifiedMonthly)}/month in confirmed savings from ${report.region}`
            : `No confirmed savings action was identified in ${report.region}`}
          {regionSpend !== null
            ? `, from ${money(report.cost_summary?.currency ?? "USD", regionSpend)} of regional spend reviewed`
            : ""}
            {validationCandidates.length
              ? ` — with ${validationCandidates.length} additional ${validationCandidates.length === 1 ? "candidate" : "candidates"} requiring validation.`
              : "."}
        </p>
        <p className="mt-2 text-sm leading-6 text-slate-400">
          {highestImpact
            ? `Highest-impact action: ${highestImpact.title}.`
            : "The completed checks did not produce an evidence-backed remediation."}
          {" "}Only quantified findings are included in confirmed savings.
        </p>
      </section>

      <div className="mt-5 grid gap-4 sm:grid-cols-2 xl:grid-cols-4">
        <Metric
          label="Regional spend · 30 days"
          value={regionSpend === null ? "Not available" : money(report.cost_summary?.currency ?? "USD", regionSpend)}
        />
        <Metric label="Confirmed monthly savings" value={money(reportCurrency, quantifiedMonthly)} accent />
        <Metric label="Estimated annual savings" value={money(reportCurrency, annualSavings)} />
        <Metric label="Savings rate" value={savingsPercentage === null ? "Not available" : `${savingsPercentage.toFixed(1)}%`} />
        <Metric label="Audit completeness" value={`${completeness}%`} />
        <Metric label="Confidence" value={confidence.label} />
        <Metric label="Highest-impact finding" value={highestImpact?.title ?? "No confirmed action"} />
        <Metric label="Resources reviewed" value={String(report.resource_count)} />
      </div>

      <div className="mt-8">
        {noIssues ? (
          <div className="card border-emerald-500/25 bg-emerald-500/[0.04] p-8 text-center">
            <div className="mx-auto grid h-12 w-12 place-items-center rounded-full bg-emerald-300/10 text-2xl text-emerald-300">✓</div>
            <h2 className="mt-4 text-xl font-semibold text-white">No confirmed cost waste in completed checks</h2>
            <p className="mx-auto mt-2 max-w-2xl leading-7 text-slate-400">
              The completed checks did not identify an evidence-backed action. This conclusion applies only to the services and evidence covered in this run.
            </p>
          </div>
        ) : (
          <div className="space-y-6">
            <RecommendedActionPlan groups={actionGroups} />
            <ActionTable groups={actionGroups} />
          </div>
        )}
      </div>

      {regionSpend !== null && (
        <section className="card mt-5 p-6">
          <div className="flex flex-wrap items-end justify-between gap-4">
            <div>
              <p className="text-xs font-semibold uppercase tracking-widest text-slate-500">Financial context</p>
              <h2 className="mt-2 text-xl font-semibold text-white">Spend reviewed from AWS billing data</h2>
            </div>
            <p className="text-xs text-slate-500">
              Source: {report.cost_summary?.source ?? "AWS Cost Explorer"} · Last {report.cost_summary?.period_days ?? 30} days
            </p>
          </div>
          <div className="mt-5 grid gap-4 md:grid-cols-3">
            <FinancialMetric
              label={`${report.region} spend reviewed`}
              value={money(report.cost_summary?.currency ?? "USD", regionSpend)}
              note="Actual unblended regional cost for the analysis period"
            />
            <FinancialMetric
              label="Confirmed monthly savings"
              value={money(reportCurrency, quantifiedMonthly)}
              note="Only evidence-backed, quantified regional actions"
            />
            <FinancialMetric
              label="Annualized spend run rate"
              value={money(report.cost_summary?.currency ?? "USD", regionSpend * 12)}
              note="Planning context based on the latest 30 days; not a forecast"
            />
          </div>
          {regionalTopServices.length > 0 && (
            <div className="mt-6 overflow-hidden rounded-xl border border-[#334155]">
              <div className="border-b border-[#334155] bg-[#0f172a] px-4 py-3 text-xs font-semibold uppercase tracking-widest text-slate-500">
                Highest-spend services in {report.region}
              </div>
              <div className="divide-y divide-[#334155]">
                {regionalTopServices.map((service) => {
                  const amount = Number(service.cost);
                  const share = regionSpend > 0 ? (amount / regionSpend) * 100 : 0;
                  return (
                    <div className="grid gap-2 px-4 py-3 text-sm sm:grid-cols-[1fr_auto_auto] sm:items-center" key={service.service}>
                      <span className="font-medium text-slate-300">{service.service}</span>
                      <span className="text-slate-500">{share.toFixed(1)}% of spend</span>
                      <span className="font-semibold text-white">{money(report.cost_summary?.currency ?? "USD", amount)}</span>
                    </div>
                  );
                })}
              </div>
            </div>
          )}
        </section>
      )}

      {organizationWideAvailable && accountSpend !== null && (
        <section className="card mt-5 p-6">
          <p className="text-xs font-bold uppercase tracking-widest text-slate-500">
            Organization-wide opportunities
          </p>
          <h2 className="mt-2 text-xl font-semibold text-white">
            Commercial actions that apply beyond {report.region}
          </h2>
          <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-400">
            This section is intentionally separate from regional savings. Account-wide
            spend and commitment recommendations are decision inputs and are not added
            to the regional confirmed-savings total.
          </p>
          <div className="mt-5 grid gap-4 md:grid-cols-3">
            <FinancialMetric
              label="Account spend · 30 days"
              value={money(report.cost_summary?.currency ?? "USD", accountSpend)}
              note="Context across every AWS region and global service"
            />
            {savingsPlan?.available && (
              <FinancialMetric
                label="Savings Plan decision input"
                value={`${money(
                  savingsPlan.currency ?? "USD",
                  Number(savingsPlan.estimated_monthly_savings ?? 0),
                )}/month`}
                note="AWS estimate; validate workload stability and commitment risk"
              />
            )}
            {rdsReservation?.available && (
              <FinancialMetric
                label="RDS reservation decision input"
                value={`${money(
                  rdsReservation.currency ?? "USD",
                  Number(rdsReservation.estimated_monthly_savings ?? 0),
                )}/month`}
                note="AWS estimate; validate database roadmap and availability needs"
              />
            )}
          </div>
          {accountTopServices.length > 0 && (
            <details className="mt-5 rounded-xl border border-[#334155]">
              <summary className="cursor-pointer px-4 py-3 text-sm font-semibold text-slate-300">
                View account-wide spend drivers
              </summary>
              <div className="divide-y divide-[#334155] border-t border-[#334155]">
                {accountTopServices.map((service) => (
                  <div className="flex items-center justify-between gap-4 px-4 py-3 text-sm" key={service.service}>
                    <span className="text-slate-400">{service.service}</span>
                    <span className="font-semibold text-white">
                      {money(report.cost_summary?.currency ?? "USD", Number(service.cost))}
                    </span>
                  </div>
                ))}
              </div>
            </details>
          )}
        </section>
      )}

      {materialBlindSpots.length > 0 && (
        <section className="card mt-5 border-[#f2c777]/35 bg-[#f2c777]/[0.04] p-6">
          <p className="text-xs font-bold uppercase tracking-widest text-[#f2c777]">
            Material spend not fully assessed
          </p>
          <h2 className="mt-2 text-xl font-semibold text-white">
            Do not interpret missing findings as an all-clear
          </h2>
          <p className="mt-2 max-w-3xl text-sm leading-6 text-slate-400">
            These services are financially material, but the audit did not receive enough telemetry to determine whether they are optimized.
          </p>
          <div className="mt-4 space-y-3">
            {materialBlindSpots.map((gap) => (
              <div className="grid gap-2 rounded-lg border border-[#334155] bg-[#0f172a] p-4 sm:grid-cols-[1fr_auto] sm:items-start" key={gap.service}>
                <div>
                  <p className="font-semibold text-white">{gap.service}</p>
                  <p className="mt-1 text-sm leading-6 text-slate-400">{gap.coverage}</p>
                </div>
                <p className="font-semibold text-[#f2c777]">{money(report.cost_summary?.currency ?? "USD", gap.cost)}/month</p>
              </div>
            ))}
          </div>
          <p className="mt-4 text-sm font-medium text-slate-300">
            Next action: enable or restore the required read-only telemetry, then rerun this regional audit.
          </p>
        </section>
      )}

      <div className="mt-8">
        {noIssues ? (
          <div className="card border-emerald-500/25 bg-emerald-500/[0.04] p-8 text-center">
            <div className="mx-auto grid h-12 w-12 place-items-center rounded-full bg-emerald-300/10 text-2xl text-emerald-300">✓</div>
            <h2 className="mt-4 text-xl font-semibold text-white">No immediate engineering action is justified</h2>
            <p className="mx-auto mt-2 max-w-2xl leading-7 text-slate-400">Review the visibility gaps below before treating this result as a complete optimization assessment.</p>
          </div>
        ) : (
          <section className="card p-6">
            <p className="text-xs font-bold uppercase tracking-widest text-slate-500">Personalized insights</p>
            <h2 className="mt-2 text-xl font-semibold text-white">Where engineering attention has the highest return</h2>
            <p className="mt-3 max-w-4xl text-sm leading-7 text-slate-400">
              {regionalTopServices[0]
                ? `${regionalTopServices[0].service} is the largest measured spend driver in ${report.region} at ${money(report.cost_summary?.currency ?? "USD", Number(regionalTopServices[0].cost))} over the last 30 days. `
                : `AWS did not return a service-level regional spend breakdown for ${report.region}. `}
              {highestImpact
                ? `Start with “${highestImpact.title}” because it has the strongest combination of financial impact and supporting evidence.`
                : "No immediate engineering change is justified by the evidence collected."}
            </p>
          </section>
        )}
      </div>

      <section className="card mt-8 p-6">
        <p className="text-xs font-bold uppercase tracking-widest text-slate-500">Service health overview</p>
        <h2 className="mt-2 text-xl font-semibold text-white">Decision status by audited service</h2>
        <div className="mt-5 grid gap-3 sm:grid-cols-2 lg:grid-cols-3">
          {coverage.map((row) => {
            const health = serviceHealth(row);
            const findingCount = confirmedIssues.filter(
              (issue) => serviceKey(issue.resource_type ?? "") === row.key,
            ).length;
            return (
              <div className="rounded-xl border border-[#334155] bg-[#0f172a] p-4" key={row.key}>
                <div className="flex items-center justify-between gap-3">
                  <p className="font-semibold text-white">{row.service}</p>
                  <span className={`text-xs font-bold ${coverageStatusClass(row.status)}`}>{health}</span>
                </div>
                <p className="mt-2 text-xs text-slate-400">
                  {row.resources ?? "Not itemized"} resources · {findingCount} findings
                </p>
                <p className="mt-2 text-xs leading-5 text-slate-500">{row.basis}</p>
              </div>
            );
          })}
        </div>
      </section>

      <details className="card mt-8 overflow-hidden">
        <summary className="cursor-pointer px-6 py-5 font-semibold text-white">Audit coverage &amp; methodology</summary>
        <div className="border-t border-[#334155] px-6 py-6">
          <div className="overflow-x-auto">
            <table className="w-full min-w-[680px] text-left text-sm">
              <thead className="text-xs uppercase tracking-wider text-slate-500">
                <tr><th className="pb-3">Service check</th><th className="pb-3">Resources</th><th className="pb-3">Outcome</th><th className="pb-3">Evidence basis</th></tr>
              </thead>
              <tbody className="divide-y divide-[#334155]">
                {coverage.map((row) => (
                  <tr key={row.key}>
                    <td className="py-3 font-semibold text-slate-300">{row.service}</td>
                    <td className="py-3 text-slate-400">{row.resources ?? "Not itemized"}</td>
                    <td className={`py-3 font-semibold ${coverageStatusClass(row.status)}`}>{row.status}</td>
                    <td className="py-3 text-slate-400">{row.basis}</td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>

          <div className="mt-7 grid gap-6 md:grid-cols-2">
            <div>
              <h3 className="text-sm font-bold text-white">Confidence basis</h3>
              <p className="mt-2 text-sm leading-6 text-slate-400">{confidence.explanation}</p>
            </div>
            <div>
              <h3 className="text-sm font-bold text-white">Coverage limitations</h3>
              {limitations.length ? (
                <ul className="mt-2 space-y-2 text-sm leading-6 text-slate-400">
                  {limitations.map((limitation) => <li key={limitation}>• {limitation}</li>)}
                </ul>
              ) : <p className="mt-2 text-sm text-slate-400">No service-level scan failures were recorded.</p>}
            </div>
          </div>

          <div className="mt-7 rounded-lg bg-[#0f172a] p-4">
            <h3 className="text-sm font-bold text-white">Why this result is trustworthy</h3>
            <p className="mt-2 text-sm leading-6 text-slate-400">
              Quantified savings use AWS Cost Explorer, Compute Optimizer, AWS public pricing, or another explicit measured-cost basis. Validation candidates are separated and never added to the savings total until the evidence supports a monetary value.
            </p>
            <p className="mt-2 text-sm leading-6 text-slate-400">
              Audit completeness is the percentage of intended service checks that
              returned conclusive evidence. Missing telemetry, incomplete permissions,
              and inconclusive checks reduce it. It does not measure reliability,
              security, or overall AWS health.
            </p>
            <p className="mt-2 text-xs text-slate-500">Methodology: {report.analysis.methodology ?? "confirmed-only-v1"}</p>
          </div>
        </div>
      </details>

    </div>
  );
}

function RecommendedActionPlan({ groups }: { groups: FindingGroup[] }) {
  const stages = [
    { title: "Do now", match: (group: FindingGroup) => group.priority === "P1" },
    { title: "This sprint", match: (group: FindingGroup) => group.priority === "P2" },
    { title: "Within 30 days", match: (group: FindingGroup) => group.priority === "P3" },
    { title: "Longer-term consideration", match: (group: FindingGroup) => !["P1", "P2", "P3"].includes(group.priority) },
  ];
  return (
    <section className="card p-6">
      <p className="text-xs font-bold uppercase tracking-widest text-emerald-300">Recommended action plan</p>
      <h2 className="mt-2 text-xl font-semibold text-white">The shortest path to defensible savings</h2>
      <div className="mt-5 grid gap-4 lg:grid-cols-2">
        {stages.map((stage) => {
          const stageGroups = groups.filter(stage.match);
          if (!stageGroups.length) return null;
          return (
            <div className="rounded-xl border border-[#334155] bg-[#0f172a] p-4" key={stage.title}>
              <h3 className="font-semibold text-white">{stage.title}</h3>
              <div className="mt-3 space-y-3">
                {stageGroups.map((group) => (
                  <div className="border-t border-[#334155] pt-3 first:border-0 first:pt-0" key={group.key}>
                    <div className="flex flex-wrap items-center justify-between gap-2">
                      <p className="font-medium text-slate-200">{group.title}</p>
                      <span className="text-xs font-bold text-emerald-300">{group.roi}</span>
                    </div>
                    <p className="mt-1 text-xs leading-5 text-slate-500">
                      {group.monthlyImpact === null
                        ? "Potential saving requires validation"
                        : `${money(group.currency, group.monthlyImpact)}/month confirmed`}
                      {" · "}{group.effort} · {group.risk.toLowerCase()} operational risk · {group.owner}
                    </p>
                  </div>
                ))}
              </div>
            </div>
          );
        })}
      </div>
    </section>
  );
}

function ActionTable({ groups }: { groups: FindingGroup[] }) {
  const [expanded, setExpanded] = useState<Set<string>>(new Set());

  function toggle(key: string) {
    setExpanded((current) => {
      const next = new Set(current);
      if (next.has(key)) next.delete(key);
      else next.add(key);
      return next;
    });
  }

  return (
    <section className="card overflow-hidden">
      <div className="border-b border-[#334155] px-5 py-4">
        <h2 className="text-lg font-semibold text-white">Prioritized action table</h2>
        <p className="mt-1 text-sm text-slate-400">
          Quantified actions are listed first. Select a row for resource-level evidence.
        </p>
      </div>
      <div className="overflow-x-auto">
        <table className="w-full min-w-[1500px] text-left text-sm">
          <thead className="bg-[#0f172a] text-xs uppercase tracking-wider text-slate-500">
            <tr>
              <th className="px-4 py-3">Priority</th>
              <th className="px-5 py-3">Finding</th>
              <th className="px-4 py-3">Status</th>
              <th className="px-4 py-3">Monthly impact</th>
              <th className="px-4 py-3">Annual impact</th>
              <th className="px-4 py-3">Confidence</th>
              <th className="px-4 py-3">Difficulty</th>
              <th className="px-4 py-3">Risk</th>
              <th className="px-4 py-3">Effort</th>
              <th className="px-4 py-3">Owner</th>
              <th className="px-4 py-3">Timing</th>
            </tr>
          </thead>
          <tbody className="divide-y divide-[#334155]">
            {groups.map((group) => (
              <Fragment key={group.key}>
                <tr
                  className="cursor-pointer align-top transition hover:bg-[#0f172a]"
                    onClick={() => toggle(group.key)}
                >
                  <td className="px-4 py-4 font-bold text-emerald-300">{group.priority}</td>
                  <td className="px-5 py-4">
                    <button className="text-left font-semibold text-white" type="button">
                      {expanded.has(group.key) ? "−" : "+"} {group.title}
                      {group.issues.length > 1 ? ` (${group.issues.length} resources)` : ""}
                    </button>
                    <p className={`mt-1 text-xs font-semibold ${group.quantified ? "text-emerald-300" : "text-[#f2c777]"}`}>
                      {group.roi}
                    </p>
                  </td>
                  <td className="px-4 py-4">
                    <span className={`rounded-full border px-2.5 py-1 text-xs font-bold ${group.quantified ? "border-emerald-500/30 text-emerald-300" : "border-amber-400/30 text-amber-300"}`}>
                      {group.quantified ? "Confirmed savings" : "Requires validation"}
                    </span>
                  </td>
                  <td className="px-4 py-4 font-semibold text-white">
                    {group.monthlyImpact === null
                      ? "Not quantified"
                      : `${money(group.currency, group.monthlyImpact)}/month`}
                  </td>
                  <td className="px-4 py-4 font-semibold text-white">
                    {group.monthlyImpact === null
                      ? "Not quantified"
                      : `${money(group.currency, group.monthlyImpact * 12)}/year`}
                  </td>
                  <td className="px-4 py-4 capitalize text-slate-300">{group.confidence}</td>
                  <td className="px-4 py-4 text-slate-300">{group.difficulty}</td>
                  <td className="px-4 py-4 text-slate-300">{group.risk}</td>
                  <td className="px-4 py-4 text-slate-300">{group.effort}</td>
                  <td className="px-4 py-4 text-slate-300">{group.owner}</td>
                  <td className="px-4 py-4 font-medium text-slate-300">{group.timing}</td>
                </tr>
                {expanded.has(group.key) && (
                  <tr>
                    <td className="bg-[#0f172a] px-5 py-5" colSpan={11}>
                      <div className="grid gap-5 lg:grid-cols-2">
                        <div>
                          <p className="text-xs font-bold uppercase tracking-widest text-slate-500">Resources and evidence</p>
                          <div className="mt-3 space-y-3">
                            {group.issues.map((issue, index) => (
                              <div className="rounded-lg border border-[#334155] p-3" key={`${issue.resource_name}-${index}`}>
                                <p className="font-mono text-xs text-slate-300">
                                  {issue.resource_name ?? "Account-level finding"} · {issue.resource_type}
                                </p>
                                <p className="mt-2 text-sm leading-6 text-slate-400">{issue.evidence}</p>
                              </div>
                            ))}
                          </div>
                        </div>
                        <div>
                          <p className="text-xs font-bold uppercase tracking-widest text-slate-500">Why it was flagged</p>
                          <p className="mt-3 text-sm leading-6 text-slate-400">
                            {group.issues[0]?.description}
                          </p>
                          {group.issues[0]?.savings_basis && (
                            <p className="mt-3 text-sm leading-6 text-slate-400">
                              Monetary basis: {group.issues[0].savings_basis}
                            </p>
                          )}
                          <p className="mt-3 text-sm leading-6 text-slate-400">
                            Financial impact: {group.monthlyImpact === null
                              ? "Not quantified; validation required before savings can be booked."
                              : `${money(group.currency, group.monthlyImpact)}/month · ${money(group.currency, group.monthlyImpact * 12)}/year`}
                          </p>
                          <p className="mt-4 text-xs font-bold uppercase tracking-widest text-slate-500">Recommended action</p>
                          <p className="mt-2 text-sm leading-6 text-slate-400">{group.action}</p>
                          <p className="mt-4 text-xs font-bold uppercase tracking-widest text-slate-500">Expected outcome</p>
                          <p className="mt-2 text-sm leading-6 text-slate-400">{group.expectedOutcome}</p>
                          <div className="mt-4 space-y-3">
                            {group.issues.flatMap((issue) => issue.fix_commands).map(
                              (command, index) => <CommandBlock command={command} key={`${command}-${index}`} />,
                            )}
                          </div>
                        </div>
                      </div>
                    </td>
                  </tr>
                )}
              </Fragment>
            ))}
          </tbody>
        </table>
      </div>
    </section>
  );
}

function Metric({ label, value, accent = false }: { label: string; value: string; accent?: boolean }) {
  return (
    <section className={`card surface-hover p-5 ${accent ? "border-emerald-500/25 bg-emerald-500/[0.04]" : ""}`}>
      <p className={`text-xs font-semibold uppercase tracking-widest ${accent ? "text-emerald-300" : "text-slate-500"}`}>{label}</p>
      <p className="mt-3 text-2xl font-semibold text-white">{value}</p>
    </section>
  );
}

function FinancialMetric({ label, value, note }: { label: string; value: string; note: string }) {
  return (
    <div className="rounded-xl border border-[#334155] bg-[#0f172a] p-4">
      <p className="text-xs font-semibold uppercase tracking-widest text-slate-500">{label}</p>
      <p className="mt-2 text-xl font-semibold text-white">{value}</p>
      <p className="mt-2 text-xs leading-5 text-slate-500">{note}</p>
    </div>
  );
}

function CommandBlock({ command }: { command: string }) {
  const [copied, setCopied] = useState(false);

  async function copy() {
    await navigator.clipboard.writeText(command);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1500);
  }

  return (
    <div className="flex items-start gap-3 rounded-xl border border-line bg-black/30 p-4">
      <code className="min-w-0 flex-1 overflow-x-auto whitespace-pre-wrap break-all text-sm text-cyan">{command}</code>
      <button className="shrink-0 text-xs font-semibold text-slate-400 hover:text-white" onClick={copy}>{copied ? "Copied" : "Copy"}</button>
    </div>
  );
}
