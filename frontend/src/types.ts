export type Severity = "high" | "medium" | "low";

export interface Issue {
  id?: string;
  scope?: { type: "region" | "account" | "global"; region?: string | null; account_id?: string | null };
  priority?: "P1" | "P2" | "P3" | "P4";
  status?: "confirmed_savings" | "requires_validation" | "missing_evidence" | "no_action";
  category?: "compute" | "storage" | "database" | "kubernetes" | "networking" | "observability" | "commitment" | "governance";
  title: string;
  issue_type?: "over-provisioned" | "unused" | "misconfigured" | "wrong-pricing-tier" | "cost-optimization";
  resource_name: string | null;
  resource_type: string | null;
  severity: Severity;
  confidence?: "high" | "medium" | "moderate" | "low";
  difficulty?: "low" | "medium" | "high";
  operational_risk?: "low" | "medium" | "high";
  estimated_effort?: string | null;
  owner?: string;
  timing?: "now" | "this_sprint" | "within_30_days" | "longer_term";
  roi_label?: "very_high" | "high" | "moderate" | "strategic" | "unknown";
  customer_impact?: "none" | "low" | "medium" | "high" | "unknown";
  downtime_expected?: "yes" | "no" | "possible" | "unknown";
  rollback_difficulty?: "low" | "medium" | "high" | "not_applicable" | "unknown";
  description: string;
  estimated_savings: string;
  estimated_monthly_savings?: string;
  estimated_annual_savings?: string;
  savings_currency?: string;
  savings_basis?: string;
  evidence_type?: "measured-spend" | "measured-utilization" | "resource-state" | "resource-age" | "coverage-gap" | "configuration";
  evidence?: string;
  fix_commands: string[];
  recommended_action?: string;
  expected_outcome?: string;
  calculation?: {
    basis?: string;
    period_days?: number;
    pricing_source?: string;
    assumptions?: string[];
    limitations?: string[];
  };
  missing_evidence?: string[];
  savings_overlap_group?: string;
}

export interface Analysis {
  summary: string;
  estimated_savings: string;
  issues: Issue[];
  methodology?: "confirmed-only-v1" | "deterministic-rules-v1";
  services_scanned?: string[];
  quantified_savings?: {
    monthly: string;
    annual: string;
    currency: string;
    findings_quantified: string;
  } | null;
}

export interface ScanError {
  service: string;
  region: string;
  message: string;
}

export interface CostSummary {
  total_cost_30d: string;
  selected_region?: string | null;
  selected_region_cost_30d?: string | null;
  currency: string;
  by_service: Array<{ service: string; cost: string }>;
  selected_region_by_service?: Array<{ service: string; cost: string }>;
  by_region?: Array<{ region: string; cost: string }>;
  by_day?: Array<{ date: string; cost: string }>;
  period_days?: number;
  source?: "AWS Cost Explorer" | string;
  data_transfer?: {
    available: boolean;
    region?: string;
    cross_az_cost_30d?: string;
    cross_az_usage_30d?: string;
    internet_egress_cost_30d?: string;
    internet_egress_usage_30d?: string;
    currency?: string;
    usage_types?: Array<{
      usage_type: string;
      cost: string;
      usage_quantity: string;
      usage_unit: string;
    }>;
    source?: string;
  };
  savings_plan_recommendation?: {
    available: boolean;
    recommendation_id?: string | null;
    generated_at?: string | null;
    plan_type?: string;
    term?: string;
    payment_option?: string;
    lookback?: string;
    currency?: string;
    current_on_demand_spend?: string;
    estimated_monthly_savings?: string;
    estimated_savings_percentage?: string;
    hourly_commitment?: string;
    recommendation_count?: string;
    source?: string;
  };
  rds_reservation_recommendation?: {
    available: boolean;
    recommendation_id?: string | null;
    generated_at?: string | null;
    service?: string;
    term?: string;
    payment_option?: string;
    lookback?: string;
    currency?: string;
    estimated_monthly_savings?: string;
    estimated_savings_percentage?: string;
    recommendation_count?: string;
    source?: string;
  };
  rightsizing_recommendations?: Array<{
    service?: string;
    resource_arn?: string;
    resource_name?: string;
    finding?: string;
    current_configuration?: unknown;
    recommended_configuration?: unknown;
    performance_risk?: number | string | null;
    lookback_days?: number | string | null;
    estimated_monthly_savings?: string;
    estimated_savings_percentage?: string;
    currency?: string;
    source?: string;
  }>;
  compute_optimizer_status?: {
    enrolled: boolean;
    enrollment_status: string;
    enhanced_infrastructure_metrics: string;
    evaluated_resources: Array<{
      resource_arn?: string;
      resource_name?: string;
      finding?: string;
      lookback_days?: number | string;
    }>;
  };
}

export interface AnalysisResponse {
  analysis_id: string;
  created_at?: string;
  region: string;
  access?: "freemium";
  scanned_regions?: string[];
  resource_count: number;
  resources: Record<string, unknown>[];
  cost_summary?: CostSummary;
  scan_errors: ScanError[];
  analysis: Analysis;
}

export interface HistoryItem {
  id: string;
  region: string;
  resources_scanned: number;
  issues_found: number;
  estimated_savings: string;
  analysis_result: Analysis;
  cost_summary?: CostSummary;
  scan_errors: ScanError[];
  status: string;
  created_at: string;
}

export interface CustomerFeedback {
  id: number;
  display_name: string;
  company_name?: string | null;
  message: string;
  rating: number;
  created_at: string;
}

export interface PlatformStats {
  completed_reviews: number;
  resources_assessed: number;
  aws_accounts: number;
  clients_served: number;
  confirmed_opportunities: number;
}
