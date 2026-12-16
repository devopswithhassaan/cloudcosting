"""Deterministic AWS cost findings derived from scanner evidence."""

from __future__ import annotations

import json
import logging
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from typing import Any

logger = logging.getLogger(__name__)
HOURS_PER_MONTH = Decimal("730")
EKS_EXTENDED_SUPPORT_INCREMENTAL_HOURLY_USD = Decimal("0.50")
EC2_SIZE_ORDER = (
    "nano", "micro", "small", "medium", "large", "xlarge",
    "2xlarge", "3xlarge", "4xlarge", "6xlarge", "8xlarge",
    "9xlarge", "10xlarge", "12xlarge", "16xlarge", "18xlarge",
    "24xlarge", "32xlarge", "48xlarge",
)

def _age_days(resource: dict[str, Any]) -> int | None:
    value = resource.get("created_at")
    if not isinstance(value, str) or not value:
        return None
    try:
        created = datetime.fromisoformat(value.replace("Z", "+00:00"))
    except ValueError:
        return None
    if created.tzinfo is None:
        created = created.replace(tzinfo=timezone.utc)
    return max(0, (datetime.now(timezone.utc) - created).days)


def _metric(resource: dict[str, Any], name: str) -> dict[str, Any] | None:
    metrics = resource.get("metrics_14d")
    value = metrics.get(name) if isinstance(metrics, dict) else None
    return value if isinstance(value, dict) else None


def _zero_metric(resource: dict[str, Any], name: str) -> bool:
    metric = _metric(resource, name)
    return bool(
        metric
        and int(metric.get("datapoints", 0)) > 0
        and float(metric.get("value", 0)) == 0
    )


def _metric_value(resource: dict[str, Any], name: str) -> float | None:
    metric = _metric(resource, name)
    if not metric or int(metric.get("datapoints", 0)) <= 0:
        return None
    try:
        return float(metric.get("value", 0))
    except (TypeError, ValueError):
        return None


def _metric_datapoints(resource: dict[str, Any], name: str) -> int:
    metric = _metric(resource, name)
    try:
        return int(metric.get("datapoints", 0)) if metric else 0
    except (TypeError, ValueError):
        return 0


def _adjacent_instance_type(instance_type: str, direction: int) -> str | None:
    if "." not in instance_type:
        return None
    family, size = instance_type.split(".", 1)
    try:
        index = EC2_SIZE_ORDER.index(size)
    except ValueError:
        return None
    target_index = index + direction
    if target_index < 0 or target_index >= len(EC2_SIZE_ORDER):
        return None
    return f"{family}.{EC2_SIZE_ORDER[target_index]}"


def _advanced_metric_value(resource: dict[str, Any], name: str) -> float | None:
    metrics = resource.get("advanced_metrics_14d")
    metric = metrics.get(name) if isinstance(metrics, dict) else None
    if not isinstance(metric, dict) or int(metric.get("datapoints", 0)) <= 0:
        return None
    try:
        return float(metric.get("value", 0))
    except (TypeError, ValueError):
        return None


def detect_confirmed_issues(
    resources: list[dict[str, Any]],
    cost_summary: dict[str, Any] | None = None,
) -> list[dict[str, Any]]:
    """Return issues and reviews supported by observed AWS evidence."""
    findings: list[dict[str, Any]] = []
    existing_volume_ids = {
        str(resource.get("id"))
        for resource in resources
        if resource.get("type") == "ebs_volume" and resource.get("id")
    }
    for resource in resources:
        if resource.get("protected"):
            continue
        resource_type = resource.get("type")
        name = str(resource.get("name") or resource.get("id") or "Unknown resource")
        resource_id = str(resource.get("id") or name)
        region = str(resource.get("region") or resource.get("location") or "unknown region")
        if (
            resource_type == "ec2_instance"
            and resource.get("state") == "running"
            and (age := _age_days(resource)) is not None
            and age >= 14
        ):
            cpu_average = _metric_value(resource, "CPUUtilizationAverage")
            cpu_maximum = _metric_value(resource, "CPUUtilizationMaximum")
            network_in = _metric_value(resource, "NetworkIn")
            network_out = _metric_value(resource, "NetworkOut")
            if (
                cpu_average is not None
                and cpu_maximum is not None
                and network_in is not None
                and network_out is not None
                and cpu_average < 5
                and cpu_maximum < 20
                and network_in + network_out < 100 * 1024 * 1024
            ):
                findings.append(
                    {
                        "title": "Review an EC2 instance with sustained low activity",
                        "issue_type": "unused",
                        "resource_name": name,
                        "resource_type": "ec2_instance",
                        "severity": "high",
                        "confidence": "medium",
                        "description": (
                            "The running instance showed very low CPU and network "
                            "activity across the complete 14-day measurement window. "
                            "Validate workload ownership and schedules before stopping "
                            "or rightsizing it."
                        ),
                        "estimated_savings": "Current EC2 on-demand instance charge",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"{resource_id}: average CPU={cpu_average:.2f}%, "
                            f"maximum CPU={cpu_maximum:.2f}%, total network="
                            f"{(network_in + network_out) / 1024 / 1024:.2f} MiB "
                            "over 14 days."
                        ),
                        "fix_commands": [
                            f"aws ec2 describe-instances --instance-ids {resource_id} --region {region}"
                        ],
                    }
                )
            instance_type = str(resource.get("sku") or "")
            downsize_target = _adjacent_instance_type(instance_type, -1)
            upsize_target = _adjacent_instance_type(instance_type, 1)
            cpu_points = min(
                _metric_datapoints(resource, "CPUUtilizationAverage"),
                _metric_datapoints(resource, "CPUUtilizationP95"),
                _metric_datapoints(resource, "CPUUtilizationMaximum"),
            )
            cpu_p95 = _metric_value(resource, "CPUUtilizationP95")
            memory_average = _metric_value(resource, "MemoryUtilizationAverage")
            credit_balance = _metric_value(resource, "CPUCreditBalanceMinimum")
            surplus_charged = _metric_value(resource, "CPUSurplusCreditsCharged")
            network_bytes = (
                (_metric_value(resource, "NetworkIn") or 0)
                + (_metric_value(resource, "NetworkOut") or 0)
            )
            memory_pressure = (
                memory_average is not None and memory_average >= 75
            )
            if (
                downsize_target
                and cpu_points >= 12
                and cpu_average is not None
                and cpu_p95 is not None
                and cpu_maximum is not None
                and cpu_average < 15
                and cpu_p95 < 35
                and cpu_maximum < 60
                and not memory_pressure
                and network_bytes < 20 * 1024**3
            ):
                findings.append(
                    {
                        "title": "Downsize an EC2 instance with sustained low utilization",
                        "issue_type": "over-provisioned",
                        "resource_name": name,
                        "resource_type": "ec2_rightsizing_downsize",
                        "severity": "high",
                        "confidence": "medium" if memory_average is None else "high",
                        "description": (
                            "Fourteen-day CPU and network evidence supports testing "
                            "the next smaller size in the same family. Complete a "
                            "load test and rollback plan before production resizing."
                        ),
                        "estimated_savings": "Pending AWS public price comparison",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"{resource_id}: current={instance_type}; proposed={downsize_target}; "
                            f"average CPU={cpu_average:.2f}%; daily p95 CPU={cpu_p95:.2f}%; "
                            f"maximum CPU={cpu_maximum:.2f}%; network={network_bytes / 1024**3:.2f} GiB; "
                            f"memory={'not available' if memory_average is None else f'{memory_average:.2f}%'}."
                        ),
                        "target_instance_type": downsize_target,
                        "fix_commands": [],
                    }
                )
            elif (
                upsize_target
                and cpu_points >= 12
                and (
                    (cpu_average is not None and cpu_average >= 75)
                    or (
                        credit_balance is not None
                        and credit_balance < 5
                        and surplus_charged is not None
                        and surplus_charged > 0
                    )
                )
            ):
                findings.append(
                    {
                        "title": "Validate an EC2 instance under sustained capacity pressure",
                        "issue_type": "over-provisioned",
                        "resource_name": name,
                        "resource_type": "ec2_rightsizing_upsize",
                        "severity": "high",
                        "confidence": "medium",
                        "description": (
                            "CPU or burst-credit evidence indicates capacity pressure. "
                            "Investigate application behavior and scaling before testing "
                            "the next larger same-family size."
                        ),
                        "estimated_savings": "Cost increase requires availability-risk validation",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"{resource_id}: current={instance_type}; candidate={upsize_target}; "
                            f"average CPU={cpu_average}; minimum credit balance={credit_balance}; "
                            f"surplus credits charged={surplus_charged}."
                        ),
                        "target_instance_type": upsize_target,
                        "fix_commands": [],
                    }
                )
            elif (
                downsize_target
                and 0 < cpu_points < 12
                and cpu_average is not None
                and cpu_average < 15
            ):
                findings.append(
                    {
                        "title": "Complete the EC2 rightsizing observation window",
                        "issue_type": "cost-optimization",
                        "resource_name": name,
                        "resource_type": "ec2_rightsizing_downsize",
                        "severity": "medium",
                        "confidence": "medium",
                        "description": (
                            "Early utilization is low, but fewer than 12 daily samples "
                            "were available. Keep this as a validation candidate until "
                            "the 14-day observation window is substantially complete."
                        ),
                        "estimated_savings": "Not quantified until utilization evidence is complete",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"{resource_id}: rightsizing lookback window incomplete "
                            f"({cpu_points}/14 daily samples); average CPU={cpu_average:.2f}%."
                        ),
                        "target_instance_type": downsize_target,
                        "fix_commands": [],
                    }
                )

            family = instance_type.split(".", 1)[0]
            if family in {
                "t1", "t2", "m1", "m2", "m3", "m4", "c1", "c3", "c4",
                "r3", "r4", "i2", "d2",
            }:
                findings.append(
                    {
                        "title": "Evaluate migration from a previous-generation EC2 family",
                        "issue_type": "cost-optimization",
                        "resource_name": name,
                        "resource_type": "ec2_instance",
                        "severity": "medium",
                        "confidence": "medium",
                        "description": (
                            "This instance uses a previous-generation family. Newer "
                            "generation or Graviton options may improve price-performance; "
                            "benchmark application compatibility before migration."
                        ),
                        "estimated_savings": "Requires target-instance validation",
                        "evidence_type": "configuration",
                        "evidence": f"{resource_id} currently uses {resource.get('sku')}.",
                        "fix_commands": [
                            f"aws ec2 describe-instances --instance-ids {resource_id} --region {region}"
                        ],
                    }
                )
            if (
                str(resource.get("architecture") or "").lower() == "x86_64"
                and family
                and not str(resource.get("platform") or "").lower().startswith("windows")
            ):
                findings.append(
                    {
                        "title": "Assess Graviton price-performance for an x86 workload",
                        "issue_type": "cost-optimization",
                        "resource_name": name,
                        "resource_type": "ec2_graviton_candidate",
                        "severity": "medium",
                        "confidence": "medium",
                        "description": (
                            "The instance uses x86_64 Linux. A Graviton migration can "
                            "improve price-performance, but application and dependency "
                            "compatibility must be tested before changing architecture."
                        ),
                        "estimated_savings": "Requires compatible Graviton target pricing",
                        "evidence_type": "configuration",
                        "evidence": f"{resource_id} uses architecture=x86_64 and {resource.get('sku')}.",
                        "fix_commands": [],
                    }
                )
            schedule_profile = resource.get("business_hours_profile_14d")
            if (
                isinstance(schedule_profile, dict)
                and int(schedule_profile.get("off_hours_datapoints") or 0) >= 100
                and schedule_profile.get("off_hours_cpu_average") is not None
                and float(schedule_profile.get("off_hours_cpu_average") or 0) < 10
            ):
                findings.append(
                    {
                        "title": "Schedule a development instance outside business hours",
                        "issue_type": "cost-optimization",
                        "resource_name": name,
                        "resource_type": "ec2_schedule",
                        "severity": "medium",
                        "confidence": "medium",
                        "description": (
                            "The owner supplied a UTC business-hours schedule, but "
                            "CloudWatch shows the instance remained active during "
                            "more than 100 off-hours with low CPU utilization."
                        ),
                        "estimated_savings": "Depends on the approved stop schedule",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"Configured hours={schedule_profile.get('configured_hours')} UTC; "
                            f"off-hours datapoints={schedule_profile.get('off_hours_datapoints')}; "
                            f"off-hours average CPU={schedule_profile.get('off_hours_cpu_average')}%."
                        ),
                        "fix_commands": [],
                    }
                )
            tags = resource.get("tags") if isinstance(resource.get("tags"), dict) else {}
            interruption_tolerant = str(
                tags.get("cloudcost:spot-compatible")
                or tags.get("workload:interruption-tolerant")
                or ""
            ).lower() in {"true", "yes", "1"}
            if interruption_tolerant:
                findings.append(
                    {
                        "title": "Evaluate Spot capacity for an interruption-tolerant workload",
                        "issue_type": "wrong-pricing-tier",
                        "resource_name": name,
                        "resource_type": "ec2_spot_candidate",
                        "severity": "medium",
                        "confidence": "medium",
                        "description": (
                            "The workload owner explicitly tagged this instance as "
                            "interruption tolerant. Validate recovery behavior and "
                            "capacity diversity before adopting Spot."
                        ),
                        "estimated_savings": "Requires a workload-specific Spot price comparison",
                        "evidence_type": "configuration",
                        "evidence": (
                            f"{resource_id} has an explicit Spot-compatible workload tag."
                        ),
                        "fix_commands": [],
                    }
                )

        if (
            resource_type == "ebs_volume"
            and resource.get("state") == "available"
            and int(resource.get("attachments", 0)) == 0
        ):
            findings.append(
                {
                    "title": "Remove an unattached EBS volume charge",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "ebs_volume",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "AWS reports this volume as available with no attachments. "
                        "It continues to incur storage charges while unattached."
                    ),
                    "estimated_savings": "Current EBS storage charge for this volume",
                    "evidence_type": "resource-state",
                    "evidence": (
                        f"{resource_id} is in state=available with attachments=0 "
                        f"and size={resource.get('size_gib', 'unknown')} GiB."
                    ),
                    "fix_commands": [
                        f"aws ec2 describe-volumes --volume-ids {resource_id} --region {region}"
                    ],
                }
            )
            continue

        if resource_type == "ebs_volume" and resource.get("sku") == "gp2":
            findings.append(
                {
                    "title": "Evaluate gp2 to gp3 EBS migration",
                    "issue_type": "wrong-pricing-tier",
                    "resource_name": name,
                    "resource_type": "ebs_gp2_migration",
                    "severity": "medium",
                    "confidence": "high",
                    "description": (
                        "The volume uses gp2. AWS gp3 decouples performance from "
                        "capacity and is generally priced below gp2; verify provisioned "
                        "IOPS and throughput before conversion."
                    ),
                    "estimated_savings": "AWS gp2-to-gp3 regional price difference",
                    "evidence_type": "configuration",
                    "evidence": (
                        f"{resource_id} is a {resource.get('size_gib')} GiB gp2 volume."
                    ),
                    "fix_commands": [
                        f"aws ec2 describe-volumes --volume-ids {resource_id} --region {region}"
                    ],
                }
            )

        if (
            resource_type == "ebs_snapshot"
            and (age := _age_days(resource)) is not None
            and age >= 90
            and str(resource.get("source_volume_id") or "") not in existing_volume_ids
        ):
            findings.append(
                {
                    "title": "Review an old EBS snapshot whose source volume is absent",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "ebs_snapshot",
                    "severity": "medium",
                    "confidence": "medium",
                    "description": (
                        "The snapshot is older than 90 days and its source volume "
                        "was not found in this Region. Confirm backup and compliance "
                        "requirements before changing retention."
                    ),
                    "estimated_savings": "Current incremental snapshot storage charge",
                    "evidence_type": "resource-age",
                    "evidence": (
                        f"{resource_id} is {age} days old; source volume "
                        f"{resource.get('source_volume_id') or 'unknown'} was not found."
                    ),
                    "fix_commands": [
                        f"aws ec2 describe-snapshots --snapshot-ids {resource_id} --region {region}"
                    ],
                }
            )

        if (
            resource_type == "ebs_snapshot"
            and resource.get("source_volume_id")
            and str(resource.get("source_volume_id")) not in existing_volume_ids
            and (age := _age_days(resource)) is not None
            and age >= 30
        ):
            findings.append(
                {
                    "title": "Review a snapshot whose source volume no longer exists",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "ebs_snapshot",
                    "severity": "medium",
                    "confidence": "medium",
                    "description": (
                        "The source EBS volume was not present in the selected Region. "
                        "Confirm backup retention and recovery requirements before deletion."
                    ),
                    "estimated_savings": "Current snapshot storage charge",
                    "evidence_type": "resource-state",
                    "evidence": (
                        f"{resource_id} is {age} days old and references absent volume "
                        f"{resource.get('source_volume_id')}."
                    ),
                    "fix_commands": [],
                }
            )

        if resource_type == "auto_scaling_group":
            desired = int(resource.get("desired_capacity") or 0)
            in_service = int(resource.get("in_service_count") or 0)
            average = _metric_value(resource, "GroupInServiceInstancesAverage")
            if desired > 0 and in_service == 0:
                findings.append(
                    {
                        "title": "Repair an Auto Scaling group carrying desired capacity without service",
                        "issue_type": "misconfigured",
                        "resource_name": name,
                        "resource_type": "auto_scaling_group",
                        "severity": "high",
                        "confidence": "high",
                        "description": (
                            "The group requests running capacity but currently has no "
                            "in-service instances. Investigate failed launches and whether "
                            "the desired capacity is still required."
                        ),
                        "estimated_savings": "Depends on failed-launch and desired-capacity state",
                        "evidence_type": "resource-state",
                        "evidence": f"desired_capacity={desired}; in_service_count=0.",
                        "fix_commands": [],
                    }
                )
            elif (
                desired > 1
                and average is not None
                and average < desired * 0.5
            ):
                findings.append(
                    {
                        "title": "Review an Auto Scaling group consistently below desired capacity",
                        "issue_type": "over-provisioned",
                        "resource_name": name,
                        "resource_type": "auto_scaling_group",
                        "severity": "medium",
                        "confidence": "medium",
                        "description": (
                            "Observed in-service capacity remained materially below the "
                            "configured desired capacity. Validate scaling policies, health "
                            "replacement, and workload demand."
                        ),
                        "estimated_savings": "Requires instance-level demand validation",
                        "evidence_type": "measured-utilization",
                        "evidence": f"desired_capacity={desired}; 14-day average in-service={average:.2f}.",
                        "fix_commands": [],
                    }
                )

        if (
            resource_type == "ebs_volume"
            and resource.get("state") == "in-use"
            and int(resource.get("attachments", 0)) > 0
            and (age := _age_days(resource)) is not None
            and age >= 14
            and _zero_metric(resource, "VolumeReadOps")
            and _zero_metric(resource, "VolumeWriteOps")
        ):
            findings.append(
                {
                    "title": "Review an attached EBS volume with no measured I/O",
                    "issue_type": "cost-optimization",
                    "resource_name": name,
                    "resource_type": "ebs_volume",
                    "severity": "medium",
                    "confidence": "medium",
                    "description": (
                        "The volume is attached and billable, but CloudWatch recorded "
                        "no read or write operations during the complete 14-day window. "
                        "Confirm application ownership before snapshotting or removing it."
                    ),
                    "estimated_savings": "Current EBS storage charge for this volume",
                    "evidence_type": "measured-utilization",
                    "evidence": (
                        f"{resource_id} is attached, {age} days old, and returned "
                        "0 read operations and 0 write operations over 14 days."
                    ),
                    "fix_commands": [
                        f"aws ec2 describe-volumes --volume-ids {resource_id} --region {region}"
                    ],
                }
            )
            continue

        if resource_type == "elastic_ip" and resource.get("associated") is False:
            findings.append(
                {
                    "title": "Release an unassociated public IPv4 address",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "elastic_ip",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "AWS reports this address as unassociated. The public IPv4 "
                        "charge is avoidable while no resource uses the address."
                    ),
                    "estimated_savings": "Current public IPv4 charge for this address",
                    "evidence_type": "resource-state",
                    "evidence": f"{resource_id} has associated=false in {region}.",
                    "fix_commands": [
                        f"aws ec2 describe-addresses --allocation-ids {resource_id} --region {region}"
                    ],
                }
            )
            continue

        age = _age_days(resource)
        if (
            resource_type == "nat_gateway"
            and resource.get("state") == "available"
            and age is not None
            and age >= 7
            and _zero_metric(resource, "BytesInFromSource")
            and _zero_metric(resource, "BytesOutToDestination")
        ):
            findings.append(
                {
                    "title": "Review an active NAT Gateway with no measured traffic",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "nat_gateway",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "The gateway is active and billable, but CloudWatch recorded "
                        "no inbound or outbound bytes throughout the 14-day window."
                    ),
                    "estimated_savings": "Current NAT Gateway hourly charge",
                    "evidence_type": "measured-utilization",
                    "evidence": (
                        f"{resource_id} is {age} days old and recorded 0 bytes in both "
                        "traffic directions over 14 days."
                    ),
                    "fix_commands": [
                        f"aws ec2 describe-nat-gateways --nat-gateway-ids {resource_id} --region {region}"
                    ],
                }
            )
            continue

        if (
            resource_type == "load_balancer"
            and resource.get("sku") == "application"
            and resource.get("state") == "active"
            and age is not None
            and age >= 7
            and _zero_metric(resource, "RequestCount")
        ):
            findings.append(
                {
                    "title": "Review an Application Load Balancer with no requests",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "load_balancer",
                    "severity": "medium",
                    "confidence": "high",
                    "description": (
                        "The load balancer is active, but CloudWatch recorded no "
                        "requests during the complete 14-day measurement window."
                    ),
                    "estimated_savings": "Current load balancer hourly charge",
                    "evidence_type": "measured-utilization",
                    "evidence": (
                        f"{resource_id} is {age} days old with RequestCount=0 over 14 days."
                    ),
                    "fix_commands": [
                        f"aws elbv2 describe-load-balancers --load-balancer-arns {resource_id} --region {region}"
                    ],
                }
            )

        if (
            resource_type == "eks_cluster"
            and str(resource.get("version_status") or "").upper()
            == "EXTENDED_SUPPORT"
        ):
            monthly_savings = (
                EKS_EXTENDED_SUPPORT_INCREMENTAL_HOURLY_USD * HOURS_PER_MONTH
            )
            annual_savings = monthly_savings * Decimal("12")
            findings.append(
                {
                    "title": "Plan an EKS version upgrade to leave extended support",
                    "issue_type": "wrong-pricing-tier",
                    "resource_name": name,
                    "resource_type": "eks_cluster",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "AWS reports this Kubernetes version in extended support. "
                        "Upgrading to a standard-support version avoids the extended "
                        "support premium and reduces lifecycle risk."
                    ),
                    "estimated_savings": (
                        f"USD {monthly_savings:.2f}/month - "
                        f"USD {annual_savings:.2f}/year"
                    ),
                    "estimated_monthly_savings": f"{monthly_savings:.2f}",
                    "estimated_annual_savings": f"{annual_savings:.2f}",
                    "savings_currency": "USD",
                    "savings_basis": (
                        "AWS-published $0.50 per cluster-hour incremental EKS "
                        "extended-support premium x 730 hours per month."
                    ),
                    "evidence_type": "configuration",
                    "evidence": (
                        f"{resource_id} runs Kubernetes {resource.get('version')} "
                        f"with version_status=EXTENDED_SUPPORT; standard support "
                        f"ended {resource.get('end_of_standard_support') or 'previously'}."
                    ),
                    "fix_commands": [
                        f"aws eks describe-cluster --name {name} --region {region}"
                    ],
                }
            )

        if resource_type == "eks_cluster":
            cpu_reserved = _advanced_metric_value(
                resource, "pod_cpu_reserved_capacity"
            )
            cpu_used = _advanced_metric_value(resource, "pod_cpu_utilization")
            memory_reserved = _advanced_metric_value(
                resource, "pod_memory_reserved_capacity"
            )
            memory_used = _advanced_metric_value(
                resource, "pod_memory_utilization"
            )
            if (
                cpu_reserved is not None
                and cpu_used is not None
                and cpu_reserved >= 30
                and cpu_reserved >= cpu_used * 2
            ):
                findings.append(
                    {
                        "title": "Review overprovisioned EKS pod CPU requests",
                        "issue_type": "over-provisioned",
                        "resource_name": name,
                        "resource_type": "eks_cluster",
                        "severity": "high",
                        "confidence": "medium",
                        "description": (
                            "Container Insights shows pod CPU reservations materially "
                            "above observed CPU utilization. Validate peak and autoscaling "
                            "requirements before reducing requests."
                        ),
                        "estimated_savings": "Requires node-capacity and workload validation",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"14-day pod CPU reserved capacity={cpu_reserved:.2f}% "
                            f"versus utilization={cpu_used:.2f}%."
                        ),
                        "fix_commands": [],
                    }
                )
            if (
                memory_reserved is not None
                and memory_used is not None
                and memory_reserved >= 30
                and memory_reserved >= memory_used * 2
            ):
                findings.append(
                    {
                        "title": "Review overprovisioned EKS pod memory requests",
                        "issue_type": "over-provisioned",
                        "resource_name": name,
                        "resource_type": "eks_cluster",
                        "severity": "high",
                        "confidence": "medium",
                        "description": (
                            "Container Insights shows pod memory reservations materially "
                            "above observed use. Validate peak working-set behavior before "
                            "reducing requests."
                        ),
                        "estimated_savings": "Requires node-capacity and workload validation",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"14-day pod memory reserved capacity={memory_reserved:.2f}% "
                            f"versus utilization={memory_used:.2f}%."
                        ),
                        "fix_commands": [],
                    }
                )

        if resource_type == "msk_cluster" and resource.get("broker_ids"):
            broker_ids = [str(value) for value in resource.get("broker_ids") or []]
            cpu_idle = [
                _advanced_metric_value(resource, f"broker_{broker}_cpu_idle")
                for broker in broker_ids
            ]
            bytes_in = [
                _advanced_metric_value(resource, f"broker_{broker}_bytes_in")
                for broker in broker_ids
            ]
            bytes_out = [
                _advanced_metric_value(resource, f"broker_{broker}_bytes_out")
                for broker in broker_ids
            ]
            if (
                cpu_idle
                and all(value is not None for value in cpu_idle + bytes_in + bytes_out)
                and sum(float(value or 0) for value in cpu_idle) / len(cpu_idle) > 80
                and sum(float(value or 0) for value in bytes_in + bytes_out) < 2048
            ):
                findings.append(
                    {
                        "title": "Review an MSK cluster with very low broker activity",
                        "issue_type": "over-provisioned",
                        "resource_name": name,
                        "resource_type": "msk_cluster",
                        "severity": "high",
                        "confidence": "medium",
                        "description": (
                            "All discovered brokers showed high CPU idle time and "
                            "very low aggregate ingress and egress. Validate throughput "
                            "peaks, partition count, and resilience before resizing."
                        ),
                        "estimated_savings": "Requires broker-size and resilience validation",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"{len(broker_ids)} brokers averaged more than 80% CPU idle "
                            "with less than 2 KiB/s combined measured traffic."
                        ),
                        "fix_commands": [],
                    }
                )
        if (
            resource_type == "transfer_server"
            and str(resource.get("state") or "").upper() == "ONLINE"
            and _zero_metric(resource, "BytesIn")
            and _zero_metric(resource, "BytesOut")
        ):
            findings.append(
                {
                    "title": "Review an online Transfer Family server with no data transfer",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "transfer_server",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "The server endpoint is online and incurs protocol-hour "
                        "charges, but CloudWatch recorded zero bytes transferred "
                        "in either direction during the complete 14-day window."
                    ),
                    "estimated_savings": (
                        "Current AWS Transfer Family endpoint protocol-hour charge"
                    ),
                    "evidence_type": "measured-utilization",
                    "evidence": (
                        f"{resource_id} is ONLINE and returned BytesIn=0 and "
                        "BytesOut=0 over 14 days."
                    ),
                    "fix_commands": [
                        f"aws transfer describe-server --server-id {resource_id} --region {region}"
                    ],
                }
            )

        if (
            resource_type == "s3_bucket"
            and resource.get("current_objects_empty") is True
            and resource.get("inspection_complete") is True
        ):
            findings.append(
                {
                    "title": "Review an S3 bucket with no current objects",
                    "issue_type": "cost-optimization",
                    "resource_name": name,
                    "resource_type": "s3_bucket",
                    "severity": "low",
                    "confidence": "high",
                    "description": (
                        "The bucket currently contains no visible objects. An empty "
                        "bucket has no current-object storage savings by itself, but "
                        "it may be removable after checking versions, incomplete "
                        "uploads, policies, and application dependencies."
                    ),
                    "estimated_savings": "No current-object storage savings confirmed",
                    "evidence_type": "resource-state",
                    "evidence": (
                        f"ListObjectsV2 returned KeyCount=0 for {resource_id}."
                    ),
                    "fix_commands": [
                        f"aws s3api list-objects-v2 --bucket {resource_id} --max-keys 1"
                    ],
                }
            )

        if resource_type == "s3_bucket":
            standard_bytes = _advanced_metric_value(
                resource, "bucket_size_StandardStorage"
            )
            if (
                standard_bytes is not None
                and standard_bytes >= 50 * 1024**3
                and int(resource.get("lifecycle_rule_count") or 0) == 0
                and int(resource.get("intelligent_tiering_configuration_count") or 0) == 0
            ):
                findings.append(
                    {
                        "title": "Analyze Standard-class S3 data for tiering or archive",
                        "issue_type": "cost-optimization",
                        "resource_name": name,
                        "resource_type": "s3_bucket",
                        "severity": "medium",
                        "confidence": "medium",
                        "description": (
                            "CloudWatch reports substantial Standard-class storage, "
                            "while the bucket has neither lifecycle rules nor an "
                            "Intelligent-Tiering configuration. Use S3 Storage Class "
                            "Analysis or Inventory to validate object age before transition."
                        ),
                        "estimated_savings": "Requires object-age and access-frequency analysis",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"{standard_bytes / 1024**3:.2f} GiB is reported in "
                            "StandardStorage with no lifecycle or Intelligent-Tiering configuration."
                        ),
                        "fix_commands": [],
                    }
                )

        if (
            resource_type == "s3_bucket"
            and resource.get("current_objects_empty") is False
            and int(resource.get("lifecycle_rule_count") or 0) == 0
        ):
            findings.append(
                {
                    "title": "Assess an S3 bucket without lifecycle management",
                    "issue_type": "cost-optimization",
                    "resource_name": name,
                    "resource_type": "s3_bucket",
                    "severity": "low",
                    "confidence": "medium",
                    "description": (
                        "The bucket contains current objects but has no lifecycle "
                        "rules. Analyze object age and access patterns before moving "
                        "data to Intelligent-Tiering or archive classes."
                    ),
                    "estimated_savings": "Requires S3 storage-age and access analysis",
                    "evidence_type": "configuration",
                    "evidence": f"{resource_id} has objects and lifecycle_rule_count=0.",
                    "fix_commands": [
                        f"aws s3api get-bucket-lifecycle-configuration --bucket {resource_id}"
                    ],
                }
            )

        if (
            resource_type == "s3_bucket"
            and int(resource.get("incomplete_multipart_uploads_sample") or 0) > 0
        ):
            findings.append(
                {
                    "title": "Clean up incomplete S3 multipart uploads",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "s3_bucket",
                    "severity": "medium",
                    "confidence": "high",
                    "description": (
                        "AWS returned at least one incomplete multipart upload. "
                        "Uploaded parts incur storage charges until completed or aborted."
                    ),
                    "estimated_savings": "Current storage charge for incomplete parts",
                    "evidence_type": "resource-state",
                    "evidence": (
                        f"{resource_id} returned an incomplete multipart upload sample."
                    ),
                    "fix_commands": [
                        f"aws s3api list-multipart-uploads --bucket {resource_id}"
                    ],
                }
            )

        if (
            resource_type == "rds_instance"
            and resource.get("state") == "available"
            and (age := _age_days(resource)) is not None
            and age >= 14
            and _zero_metric(resource, "DatabaseConnectionsMaximum")
            and _metric_value(resource, "CPUUtilizationAverage") is not None
            and float(_metric_value(resource, "CPUUtilizationAverage") or 0) < 5
        ):
            findings.append(
                {
                    "title": "Review an RDS instance with no measured connections",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "rds_instance",
                    "severity": "high",
                    "confidence": "medium",
                    "description": (
                        "The database remained available and billable while CloudWatch "
                        "recorded no database connections during the 14-day window."
                    ),
                    "estimated_savings": "Current RDS instance charge",
                    "evidence_type": "measured-utilization",
                    "evidence": (
                        f"{resource_id} returned DatabaseConnections maximum=0 and "
                        "average CPU below 5% over 14 days."
                    ),
                    "fix_commands": [
                        f"aws rds describe-db-instances --db-instance-identifier {name} --region {region}"
                    ],
                }
            )

        if (
            resource_type == "rds_instance"
            and resource.get("read_replica_source")
            and resource.get("state") == "available"
            and _zero_metric(resource, "DatabaseConnectionsMaximum")
            and (_metric_value(resource, "ReadReplicaLagMaximum") or 0) == 0
        ):
            findings.append(
                {
                    "title": "Review an unused RDS read replica",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "rds_instance",
                    "severity": "high",
                    "confidence": "medium",
                    "description": (
                        "The read replica had no measured client connections during "
                        "the 14-day window. Confirm failover, reporting, and recovery "
                        "dependencies before removal."
                    ),
                    "estimated_savings": "Current RDS replica instance charge",
                    "evidence_type": "measured-utilization",
                    "evidence": (
                        f"{name} is a replica of {resource.get('read_replica_source')} "
                        "with DatabaseConnections maximum=0."
                    ),
                    "fix_commands": [],
                }
            )

        if (
            resource_type == "rds_instance"
            and int(resource.get("backup_retention_days") or 0) > 14
        ):
            findings.append(
                {
                    "title": "Validate extended RDS backup retention",
                    "issue_type": "cost-optimization",
                    "resource_name": name,
                    "resource_type": "rds_instance",
                    "severity": "low",
                    "confidence": "medium",
                    "description": (
                        "Automated backup retention exceeds 14 days. Retention may be "
                        "intentional; confirm recovery and compliance requirements before "
                        "reducing it."
                    ),
                    "estimated_savings": "Depends on backup storage above the free allocation",
                    "evidence_type": "configuration",
                    "evidence": f"backup_retention_days={resource.get('backup_retention_days')}.",
                    "fix_commands": [],
                }
            )

        if (
            resource_type == "rds_instance"
            and str(resource.get("engine") or "").startswith("aurora")
            and "serverless" not in str(resource.get("sku") or "").lower()
            and (_metric_value(resource, "CPUUtilizationAverage") or 100) < 10
            and (_metric_value(resource, "DatabaseConnectionsMaximum") or 1) <= 5
        ):
            findings.append(
                {
                    "title": "Assess Aurora Serverless for a low-activity database",
                    "issue_type": "cost-optimization",
                    "resource_name": name,
                    "resource_type": "rds_instance",
                    "severity": "medium",
                    "confidence": "medium",
                    "description": (
                        "The provisioned Aurora instance showed low CPU and few "
                        "connections. Compare workload variability, minimum ACUs, and "
                        "availability requirements before migration."
                    ),
                    "estimated_savings": "Requires Aurora Serverless capacity modeling",
                    "evidence_type": "measured-utilization",
                    "evidence": (
                        f"CPU average={_metric_value(resource, 'CPUUtilizationAverage'):.2f}%; "
                        f"maximum connections={_metric_value(resource, 'DatabaseConnectionsMaximum'):.0f}."
                    ),
                    "fix_commands": [],
                }
            )

        if (
            resource_type == "lambda_function"
            and _zero_metric(resource, "Invocations")
            and int(resource.get("provisioned_concurrency") or 0) > 0
        ):
            findings.append(
                {
                    "title": "Remove unused Lambda provisioned concurrency",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "lambda_function",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "Provisioned concurrency is configured, but the function had "
                        "zero invocations during the complete 14-day window."
                    ),
                    "estimated_savings": "Current provisioned concurrency charge",
                    "evidence_type": "measured-utilization",
                    "evidence": (
                        f"{name} has provisioned_concurrency="
                        f"{resource.get('provisioned_concurrency')} and Invocations=0."
                    ),
                    "fix_commands": [
                        f"aws lambda list-provisioned-concurrency-configs --function-name {name} --region {region}"
                    ],
                }
            )

        if (
            resource_type == "lambda_function"
            and _zero_metric(resource, "Invocations")
            and (age := _age_days(resource)) is not None
            and age >= 30
        ):
            findings.append(
                {
                    "title": "Review a Lambda function with no invocations",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "lambda_function",
                    "severity": "low",
                    "confidence": "medium",
                    "description": (
                        "CloudWatch recorded no invocations during the complete "
                        "14-day window. Confirm event-source, deployment, and rollback "
                        "dependencies before removal."
                    ),
                    "estimated_savings": "No request charge observed; potential operational cleanup",
                    "evidence_type": "measured-utilization",
                    "evidence": f"{name} is at least {age} days old and Invocations=0 over 14 days.",
                    "fix_commands": [],
                }
            )

        if resource_type == "lambda_function":
            invocations = _metric_value(resource, "Invocations")
            duration = _metric_value(resource, "DurationAverage")
            timeout_ms = int(resource.get("timeout_seconds") or 0) * 1000
            if (
                invocations is not None
                and invocations >= 50
                and duration is not None
                and timeout_ms > 0
                and duration >= timeout_ms * 0.8
            ):
                findings.append(
                    {
                        "title": "Investigate a consistently long-running Lambda function",
                        "issue_type": "over-provisioned",
                        "resource_name": name,
                        "resource_type": "lambda_function",
                        "severity": "medium",
                        "confidence": "medium",
                        "description": (
                            "Average duration is close to the configured timeout. "
                            "Profile external calls, CPU-bound work, memory allocation, "
                            "and architecture before changing configuration."
                        ),
                        "estimated_savings": "Requires duration and memory tuning benchmark",
                        "evidence_type": "measured-utilization",
                        "evidence": (
                            f"Average duration={duration:.0f} ms across {invocations:.0f} "
                            f"invocations; configured timeout={timeout_ms} ms."
                        ),
                        "fix_commands": [],
                    }
                )

        if (
            resource_type == "cloudwatch_log_group"
            and int(resource.get("stored_bytes") or 0) >= 1024**3
            and (
                resource.get("retention_days") is None
                or int(resource.get("retention_days") or 0) > 365
            )
        ):
            findings.append(
                {
                    "title": "Set a deliberate CloudWatch Logs retention period",
                    "issue_type": "cost-optimization",
                    "resource_name": name,
                    "resource_type": "cloudwatch_log_group",
                    "severity": "medium",
                    "confidence": "medium",
                    "description": (
                        "This log group stores at least 1 GiB and retains logs "
                        "indefinitely or for more than one year. Align retention "
                        "with operational and compliance requirements."
                    ),
                    "estimated_savings": "Depends on approved retention period",
                    "evidence_type": "configuration",
                    "evidence": (
                        f"{name} stores {int(resource.get('stored_bytes') or 0) / 1024**3:.2f} GiB "
                        f"with retention_days={resource.get('retention_days')}."
                    ),
                    "fix_commands": [
                        f"aws logs describe-log-groups --log-group-name-prefix {name} --region {region}"
                    ],
                }
            )

        if (
            resource_type == "ecr_repository"
            and int(resource.get("image_count") or 0) >= 10
            and resource.get("lifecycle_policy_present") is False
        ):
            findings.append(
                {
                    "title": "Add lifecycle management to an ECR repository",
                    "issue_type": "cost-optimization",
                    "resource_name": name,
                    "resource_type": "ecr_repository",
                    "severity": "low",
                    "confidence": "medium",
                    "description": (
                        "The repository contains multiple images without a lifecycle "
                        "policy. Define retention for old and untagged images after "
                        "confirming deployment rollback requirements."
                    ),
                    "estimated_savings": "Depends on image sizes and retention policy",
                    "evidence_type": "configuration",
                    "evidence": (
                        f"{name} contains {resource.get('image_count')} images, "
                        f"{resource.get('untagged_image_count')} untagged, and no lifecycle policy."
                    ),
                    "fix_commands": [
                        f"aws ecr get-lifecycle-policy --repository-name {name} --region {region}"
                    ],
                }
            )

        if (
            resource_type == "ecr_repository"
            and int(resource.get("images_older_than_90_days") or 0) > 0
            and int(resource.get("total_image_bytes") or 0) >= 1024**3
        ):
            findings.append(
                {
                    "title": "Review old container images consuming ECR storage",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "ecr_repository",
                    "severity": "medium",
                    "confidence": "medium",
                    "description": (
                        "The repository contains images older than 90 days and at "
                        "least 1 GiB of image data. Preserve rollback and release "
                        "requirements when setting retention."
                    ),
                    "estimated_savings": "Current storage charge for removable images",
                    "evidence_type": "resource-age",
                    "evidence": (
                        f"{resource.get('images_older_than_90_days')} images are older "
                        f"than 90 days; total image data={int(resource.get('total_image_bytes') or 0) / 1024**3:.2f} GiB."
                    ),
                    "fix_commands": [],
                }
            )

        if (
            resource_type == "cloudwatch_alarm"
            and resource.get("actions_enabled") is False
            and str(resource.get("state") or "") == "INSUFFICIENT_DATA"
            and (age := _age_days({"created_at": resource.get("state_updated_at")})) is not None
            and age >= 30
        ):
            findings.append(
                {
                    "title": "Review a disabled CloudWatch alarm with stale data",
                    "issue_type": "unused",
                    "resource_name": name,
                    "resource_type": "cloudwatch_alarm",
                    "severity": "low",
                    "confidence": "medium",
                    "description": (
                        "Alarm actions are disabled and the alarm has remained in "
                        "INSUFFICIENT_DATA for at least 30 days. Confirm it is no "
                        "longer part of an operational control before removal."
                    ),
                    "estimated_savings": "Current alarm metric charge, if billable",
                    "evidence_type": "resource-state",
                    "evidence": f"actions_enabled=false; state=INSUFFICIENT_DATA for {age} days.",
                    "fix_commands": [],
                }
            )

        if (
            resource_type == "cloudwatch_metric_inventory"
            and int(resource.get("custom_metric_count") or 0) >= 100
        ):
            findings.append(
                {
                    "title": "Review a large active custom-metric footprint",
                    "issue_type": "cost-optimization",
                    "resource_name": "CloudWatch custom metrics",
                    "resource_type": "cloudwatch_metric_inventory",
                    "severity": "medium",
                    "confidence": "medium",
                    "description": (
                        "A large number of recently active non-AWS metrics was "
                        "discovered. Attribute metrics by namespace and producer "
                        "before reducing cardinality or collection frequency."
                    ),
                    "estimated_savings": "Requires CloudWatch billing and namespace attribution",
                    "evidence_type": "resource-state",
                    "evidence": (
                        f"{resource.get('custom_metric_count')} distinct custom "
                        "namespace/metric pairs were active in the last three hours."
                    ),
                    "fix_commands": [],
                }
            )

    recommendation = (
        cost_summary.get("savings_plan_recommendation")
        if isinstance(cost_summary, dict)
        else None
    )
    if isinstance(recommendation, dict) and recommendation.get("available") is True:
        try:
            monthly_savings = Decimal(
                str(recommendation.get("estimated_monthly_savings", "0"))
            )
            percentage = Decimal(
                str(recommendation.get("estimated_savings_percentage", "0"))
            )
        except InvalidOperation:
            monthly_savings = Decimal("0")
            percentage = Decimal("0")
        if monthly_savings > 0:
            annual_savings = monthly_savings * Decimal("12")
            currency = str(recommendation.get("currency") or "USD")
            findings.append(
                {
                    "title": "Evaluate AWS's one-year Compute Savings Plan recommendation",
                    "issue_type": "wrong-pricing-tier",
                    "resource_name": "Eligible AWS compute usage",
                    "resource_type": "savings_plan_recommendation",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "AWS Cost Explorer generated a one-year, no-upfront Compute "
                        "Savings Plan recommendation from the last 30 days of usage. "
                        "Confirm that the workload will remain steady before making "
                        "the commitment."
                    ),
                    "estimated_savings": (
                        f"{currency} {monthly_savings.quantize(Decimal('0.01')):.2f}/month "
                        f"· {currency} {annual_savings.quantize(Decimal('0.01')):.2f}/year"
                    ),
                    "estimated_monthly_savings": (
                        f"{monthly_savings.quantize(Decimal('0.01')):.2f}"
                    ),
                    "estimated_annual_savings": (
                        f"{annual_savings.quantize(Decimal('0.01')):.2f}"
                    ),
                    "savings_currency": currency,
                    "savings_basis": (
                        "AWS Cost Explorer purchase recommendation; one-year term, "
                        "no upfront, 30-day lookback."
                    ),
                    "evidence_type": "measured-spend",
                    "evidence": (
                        f"AWS estimates {percentage.quantize(Decimal('0.01')):.2f}% "
                        f"savings with hourly commitment "
                        f"{recommendation.get('hourly_commitment', 'not supplied')} "
                        f"{currency}."
                    ),
                    "fix_commands": [],
                }
            )

    rds_recommendation = (
        cost_summary.get("rds_reservation_recommendation")
        if isinstance(cost_summary, dict)
        else None
    )
    if (
        isinstance(rds_recommendation, dict)
        and rds_recommendation.get("available") is True
    ):
        try:
            monthly_savings = Decimal(
                str(rds_recommendation.get("estimated_monthly_savings", "0"))
            )
            percentage = Decimal(
                str(rds_recommendation.get("estimated_savings_percentage", "0"))
            )
        except InvalidOperation:
            monthly_savings = Decimal("0")
            percentage = Decimal("0")
        if monthly_savings > 0:
            annual_savings = monthly_savings * Decimal("12")
            currency = str(rds_recommendation.get("currency") or "USD")
            findings.append(
                {
                    "title": "Evaluate AWS's one-year RDS reservation recommendation",
                    "issue_type": "wrong-pricing-tier",
                    "resource_name": "Eligible RDS database usage",
                    "resource_type": "rds_reservation_recommendation",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "AWS Cost Explorer generated a one-year, no-upfront RDS "
                        "reservation recommendation from the last 30 days of usage. "
                        "Confirm the database engine, size, Region, and expected "
                        "lifetime before purchasing."
                    ),
                    "estimated_savings": (
                        f"{currency} {monthly_savings.quantize(Decimal('0.01')):.2f}/month "
                        f"· {currency} {annual_savings.quantize(Decimal('0.01')):.2f}/year"
                    ),
                    "estimated_monthly_savings": (
                        f"{monthly_savings.quantize(Decimal('0.01')):.2f}"
                    ),
                    "estimated_annual_savings": (
                        f"{annual_savings.quantize(Decimal('0.01')):.2f}"
                    ),
                    "savings_currency": currency,
                    "savings_basis": (
                        "AWS Cost Explorer RDS reservation recommendation; "
                        "one-year term, no upfront, 30-day lookback."
                    ),
                    "evidence_type": "measured-spend",
                    "evidence": (
                        f"AWS estimates {percentage.quantize(Decimal('0.01')):.2f}% "
                        "monthly savings for the recommended RDS reservation."
                    ),
                    "fix_commands": [],
                }
            )

    optimizer_recommendations = (
        cost_summary.get("rightsizing_recommendations")
        if isinstance(cost_summary, dict)
        else None
    )
    for recommendation in (
        optimizer_recommendations
        if isinstance(optimizer_recommendations, list)
        else []
    ):
        if not isinstance(recommendation, dict):
            continue
        try:
            monthly_savings = Decimal(
                str(recommendation.get("estimated_monthly_savings", "0"))
            )
        except InvalidOperation:
            continue
        if monthly_savings <= 0:
            continue
        annual_savings = monthly_savings * Decimal("12")
        currency = str(recommendation.get("currency") or "USD")
        service = str(recommendation.get("service") or "AWS resource")
        resource_name = str(
            recommendation.get("resource_name")
            or recommendation.get("resource_arn")
            or service
        )
        if service.upper() == "EC2":
            resource_identifier = str(
                recommendation.get("resource_arn") or resource_name
            ).rsplit("/", 1)[-1]
            findings[:] = [
                existing
                for existing in findings
                if not (
                    existing.get("resource_type")
                    in {"ec2_rightsizing_downsize", "ec2_rightsizing_upsize"}
                    and (
                        resource_identifier
                        in str(existing.get("evidence") or "")
                        or resource_name == str(existing.get("resource_name") or "")
                    )
                )
            ]
        findings.append(
            {
                "title": f"Apply AWS's {service} rightsizing recommendation",
                "issue_type": "over-provisioned",
                "resource_name": resource_name,
                "resource_type": f"compute_optimizer_{service.lower()}",
                "severity": "high" if monthly_savings >= 100 else "medium",
                "confidence": "high",
                "description": (
                    "AWS Compute Optimizer identified a lower-cost configuration "
                    "from measured utilization. Review the stated performance risk "
                    "and test the target configuration before changing production."
                ),
                "estimated_savings": (
                    f"{currency} {monthly_savings:.2f}/month - "
                    f"{currency} {annual_savings:.2f}/year"
                ),
                "estimated_monthly_savings": f"{monthly_savings:.2f}",
                "estimated_annual_savings": f"{annual_savings:.2f}",
                "savings_currency": currency,
                "savings_basis": (
                    f"AWS Compute Optimizer recommendation using "
                    f"{recommendation.get('lookback_days') or 'its configured'}-day "
                    "utilization lookback."
                ),
                "evidence_type": "measured-utilization",
                "evidence": (
                    f"AWS finding={recommendation.get('finding')}; current="
                    f"{recommendation.get('current_configuration')}; recommended="
                    f"{recommendation.get('recommended_configuration')}; "
                    f"performance risk={recommendation.get('performance_risk')}; "
                    f"reason codes={recommendation.get('reason_codes') or []}."
                ),
                "fix_commands": [],
            }
        )

    by_day = (
        cost_summary.get("by_day")
        if isinstance(cost_summary, dict)
        else None
    )
    daily_values: list[tuple[str, Decimal]] = []
    for item in by_day if isinstance(by_day, list) else []:
        if not isinstance(item, dict):
            continue
        try:
            daily_values.append(
                (str(item.get("date") or ""), Decimal(str(item.get("cost", "0"))))
            )
        except InvalidOperation:
            continue
    if len(daily_values) >= 8:
        latest_date, latest_cost = daily_values[-1]
        baseline_values = [amount for _, amount in daily_values[-8:-1]]
        baseline = sum(baseline_values) / Decimal(len(baseline_values))
        increase = latest_cost - baseline
        if baseline > 0 and latest_cost >= baseline * Decimal("1.5") and increase >= 20:
            currency = str(cost_summary.get("currency") or "USD")
            findings.append(
                {
                    "title": "Investigate a material daily AWS spend increase",
                    "issue_type": "cost-optimization",
                    "resource_name": "AWS account spend",
                    "resource_type": "cost_anomaly",
                    "severity": "high",
                    "confidence": "medium",
                    "description": (
                        "The latest completed billing day was at least 50% above "
                        "the preceding seven-day average. Identify the service and "
                        "owner responsible before the increase becomes the new run rate."
                    ),
                    "estimated_savings": (
                        f"Potential daily variance: {currency} {increase.quantize(Decimal('0.01')):.2f}"
                    ),
                    "evidence_type": "measured-spend",
                    "evidence": (
                        f"{latest_date} spend={currency} {latest_cost:.2f}; prior "
                        f"7-day average={currency} {baseline:.2f}."
                    ),
                    "fix_commands": [],
                }
            )

    transfer = (
        cost_summary.get("data_transfer")
        if isinstance(cost_summary, dict)
        else None
    )
    if isinstance(transfer, dict) and transfer.get("available") is True:
        try:
            transfer_cost = Decimal(str(transfer.get("cross_az_cost_30d", "0")))
        except InvalidOperation:
            transfer_cost = Decimal("0")
        if transfer_cost >= 20:
            currency = str(transfer.get("currency") or "USD")
            findings.append(
                {
                    "title": "Investigate material cross-AZ data-transfer charges",
                    "issue_type": "cost-optimization",
                    "resource_name": str(transfer.get("region") or "Selected Region"),
                    "resource_type": "cross_az_transfer",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "AWS billing data shows material same-Region Availability "
                        "Zone transfer charges. Use CUR resource IDs or VPC Flow Logs "
                        "to attribute the traffic before changing architecture."
                    ),
                    "estimated_savings": (
                        f"Cost exposure: {currency} {transfer_cost:.2f} over 30 days"
                    ),
                    "evidence_type": "measured-spend",
                    "evidence": (
                        "Cost Explorer returned DataTransfer-Regional-Bytes usage "
                        f"costing {currency} {transfer_cost:.2f} in the selected Region."
                    ),
                    "fix_commands": [],
                }
            )
        try:
            egress_cost = Decimal(str(transfer.get("internet_egress_cost_30d", "0")))
        except InvalidOperation:
            egress_cost = Decimal("0")
        if egress_cost >= 50:
            currency = str(transfer.get("currency") or "USD")
            findings.append(
                {
                    "title": "Review material internet data-egress charges",
                    "issue_type": "cost-optimization",
                    "resource_name": str(transfer.get("region") or "Selected Region"),
                    "resource_type": "internet_egress",
                    "severity": "high",
                    "confidence": "high",
                    "description": (
                        "AWS billing data shows material internet egress charges in "
                        "the selected Region. Attribute traffic by workload before "
                        "evaluating CloudFront, compression, caching, or architecture changes."
                    ),
                    "estimated_savings": f"Cost exposure: {currency} {egress_cost:.2f} over 30 days",
                    "evidence_type": "measured-spend",
                    "evidence": (
                        f"Cost Explorer returned internet data-transfer usage costing "
                        f"{currency} {egress_cost:.2f}."
                    ),
                    "fix_commands": [],
                }
            )

    nat_resources = [
        item for item in resources if item.get("type") == "nat_gateway"
    ]
    endpoint_resources = [
        item for item in resources if item.get("type") == "vpc_endpoint"
    ]
    nat_bytes = sum(
        (_metric_value(item, "BytesInFromSource") or 0)
        + (_metric_value(item, "BytesOutToDestination") or 0)
        for item in nat_resources
    )
    if nat_resources and not endpoint_resources and nat_bytes >= 100 * 1024**3:
        findings.append(
            {
                "title": "Evaluate VPC endpoints for high NAT Gateway data volume",
                "issue_type": "cost-optimization",
                "resource_name": "Selected Region network",
                "resource_type": "vpc_endpoint",
                "severity": "medium",
                "confidence": "medium",
                "description": (
                    "The selected Region transferred substantial data through NAT "
                    "Gateways and no VPC endpoints were discovered. Identify traffic "
                    "to supported AWS services before comparing endpoint and NAT economics."
                ),
                "estimated_savings": "Requires service-level traffic attribution and endpoint pricing",
                "evidence_type": "measured-utilization",
                "evidence": (
                    f"NAT Gateways transferred {nat_bytes / 1024**3:.2f} GiB over "
                    "14 days; no VPC endpoints were inventoried."
                ),
                "fix_commands": [],
            }
        )

    return findings


def _public_price(
    session: Any,
    service_code: str,
    filters: dict[str, str],
    accepted_units: set[str],
) -> Decimal | None:
    """Read one public on-demand AWS rate; never guess when no rate matches."""
    pricing = session.client("pricing", region_name="us-east-1")
    response = pricing.get_products(
        ServiceCode=service_code,
        Filters=[
            {"Type": "TERM_MATCH", "Field": field, "Value": value}
            for field, value in filters.items()
            if value
        ],
        MaxResults=100,
    )
    rates: list[Decimal] = []
    for raw_product in response.get("PriceList", []):
        product = json.loads(raw_product) if isinstance(raw_product, str) else raw_product
        terms = product.get("terms", {}).get("OnDemand", {})
        for term in terms.values():
            for dimension in term.get("priceDimensions", {}).values():
                if str(dimension.get("unit")) not in accepted_units:
                    continue
                try:
                    rate = Decimal(str(dimension.get("pricePerUnit", {}).get("USD", "")))
                except InvalidOperation:
                    continue
                if rate >= 0:
                    rates.append(rate)
    return min(rates) if rates else None


def quantify_confirmed_savings(
    session: Any,
    resources: list[dict[str, Any]],
    findings: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Add conservative monthly figures backed by AWS public regional prices.

    Only fixed infrastructure charges are quantified. Variable usage charges
    (for example NAT data processing or load-balancer capacity units) are
    intentionally excluded, so displayed figures are conservative.
    """
    resources_by_id: dict[str, dict[str, Any]] = {}
    for resource in resources:
        for identity in (resource.get("id"), resource.get("name")):
            if identity:
                resources_by_id[str(identity)] = resource
    cache: dict[tuple[str, tuple[tuple[str, str], ...], tuple[str, ...]], Decimal | None] = {}

    def rate(
        service_code: str,
        filters: dict[str, str],
        units: set[str],
    ) -> Decimal | None:
        key = (service_code, tuple(sorted(filters.items())), tuple(sorted(units)))
        if key not in cache:
            cache[key] = _public_price(session, service_code, filters, units)
        return cache[key]

    quantified: list[dict[str, Any]] = []
    for original in findings:
        finding = dict(original)
        resource = resources_by_id.get(str(finding.get("resource_name"))) or {}
        resource_type = str(finding.get("resource_type") or "")
        region = str(resource.get("region") or resource.get("location") or "")
        monthly: Decimal | None = None
        basis: str | None = None
        try:
            if resource_type == "ebs_volume":
                unit_rate = rate(
                    "AmazonEC2",
                    {
                        "productFamily": "Storage",
                        "regionCode": region,
                        "volumeApiName": str(resource.get("sku") or ""),
                    },
                    {"GB-Mo"},
                )
                size = Decimal(str(resource.get("size_gib") or "0"))
                if unit_rate is not None and size > 0:
                    monthly = unit_rate * size
                    basis = (
                        f"{size} GiB × AWS public {region} on-demand storage rate "
                        f"of ${unit_rate}/GB-month."
                    )
            elif resource_type == "ebs_gp2_migration":
                current_rate = rate(
                    "AmazonEC2",
                    {
                        "productFamily": "Storage",
                        "regionCode": region,
                        "volumeApiName": "gp2",
                    },
                    {"GB-Mo"},
                )
                target_rate = rate(
                    "AmazonEC2",
                    {
                        "productFamily": "Storage",
                        "regionCode": region,
                        "volumeApiName": "gp3",
                    },
                    {"GB-Mo"},
                )
                size = Decimal(str(resource.get("size_gib") or "0"))
                if (
                    current_rate is not None
                    and target_rate is not None
                    and current_rate > target_rate
                    and size > 0
                ):
                    monthly = (current_rate - target_rate) * size
                    basis = (
                        f"{size} GiB x AWS public {region} gp2/gp3 storage-rate "
                        "difference; additional gp3 IOPS or throughput excluded."
                    )
            elif resource_type == "ec2_rightsizing_downsize":
                current_type = str(resource.get("sku") or "")
                target_type = str(finding.get("target_instance_type") or "")
                operating_system = (
                    "Windows"
                    if str(resource.get("platform") or "").lower().startswith("windows")
                    else "Linux"
                )
                base_filters = {
                    "productFamily": "Compute Instance",
                    "regionCode": region,
                    "operatingSystem": operating_system,
                    "tenancy": "Shared",
                    "preInstalledSw": "NA",
                    "capacitystatus": "Used",
                }
                current_rate = rate(
                    "AmazonEC2",
                    {**base_filters, "instanceType": current_type},
                    {"Hrs", "Hours"},
                )
                target_rate = rate(
                    "AmazonEC2",
                    {**base_filters, "instanceType": target_type},
                    {"Hrs", "Hours"},
                )
                if (
                    current_rate is not None
                    and target_rate is not None
                    and current_rate > target_rate
                ):
                    monthly = (current_rate - target_rate) * HOURS_PER_MONTH
                    basis = (
                        f"AWS public {operating_system} on-demand price difference "
                        f"between {current_type} and {target_type} in {region} × "
                        f"{HOURS_PER_MONTH} hours. Existing discounts excluded."
                    )
            elif (
                resource_type == "ec2_instance"
                and finding.get("issue_type") == "unused"
            ):
                unit_rate = rate(
                    "AmazonEC2",
                    {
                        "productFamily": "Compute Instance",
                        "regionCode": region,
                        "instanceType": str(resource.get("sku") or ""),
                        "operatingSystem": "Linux",
                        "tenancy": "Shared",
                        "preInstalledSw": "NA",
                        "capacitystatus": "Used",
                    },
                    {"Hrs", "Hours"},
                )
                if unit_rate is not None:
                    monthly = unit_rate * HOURS_PER_MONTH
                    basis = (
                        f"AWS public Linux on-demand rate for {resource.get('sku')} "
                        f"in {region} x {HOURS_PER_MONTH} hours. Existing discounts excluded."
                    )
            elif resource_type == "nat_gateway":
                unit_rate = rate(
                    "AmazonEC2",
                    {"productFamily": "NAT Gateway", "regionCode": region},
                    {"Hrs", "Hours"},
                )
                if unit_rate is not None:
                    monthly = unit_rate * HOURS_PER_MONTH
                    basis = (
                        f"AWS public {region} hourly NAT Gateway rate × "
                        f"{HOURS_PER_MONTH} hours. Data-processing charges excluded."
                    )
            elif resource_type == "load_balancer":
                unit_rate = rate(
                    "AWSELB",
                    {
                        "productFamily": "Load Balancer-Application",
                        "regionCode": region,
                    },
                    {"Hrs", "Hours"},
                )
                if unit_rate is not None:
                    monthly = unit_rate * HOURS_PER_MONTH
                    basis = (
                        f"AWS public {region} ALB hourly rate × {HOURS_PER_MONTH} "
                        "hours. LCU charges excluded."
                    )
            elif resource_type == "elastic_ip":
                unit_rate = rate(
                    "AmazonEC2",
                    {"productFamily": "IP Address", "regionCode": region},
                    {"Hrs", "Hours"},
                )
                if unit_rate is not None:
                    monthly = unit_rate * HOURS_PER_MONTH
                    basis = (
                        f"AWS public {region} IPv4 hourly rate × "
                        f"{HOURS_PER_MONTH} hours."
                    )
        except Exception:
            logger.warning(
                "AWS Pricing lookup failed for %s in %s",
                resource_type,
                region,
                exc_info=True,
            )

        if monthly is not None and monthly > 0 and basis:
            monthly = monthly.quantize(Decimal("0.01"))
            annual = (monthly * Decimal("12")).quantize(Decimal("0.01"))
            finding.update(
                {
                    "estimated_monthly_savings": f"{monthly:.2f}",
                    "estimated_annual_savings": f"{annual:.2f}",
                    "savings_currency": "USD",
                    "savings_basis": basis,
                    "estimated_savings": f"USD {monthly:.2f}/month · USD {annual:.2f}/year",
                }
            )
        quantified.append(finding)
    return quantified


def _savings_overlap_key(finding: dict[str, Any], index: int) -> str:
    """Group mutually exclusive savings so totals never double count them."""
    explicit = finding.get("savings_overlap_group")
    if explicit:
        return str(explicit)
    resource_name = str(finding.get("resource_name") or "")
    resource_type = str(finding.get("resource_type") or "")
    if resource_name and resource_type.startswith(("ec2_", "compute_optimizer_ec2")):
        return f"ec2:{resource_name}"
    if resource_name and resource_type.startswith(("rds_", "compute_optimizer_rds")):
        return f"rds:{resource_name}"
    return f"finding:{index}"


def _optional_float(value: Any) -> float | None:
    try:
        return float(value) if value not in (None, "") else None
    except (TypeError, ValueError):
        return None


def enrich_findings_for_report(
    findings: list[dict[str, Any]], region: str
) -> list[dict[str, Any]]:
    """Add execution metadata without changing evidence or savings calculations."""
    category_by_type = {
        "ec2": "compute",
        "ebs": "storage",
        "s3": "storage",
        "rds": "database",
        "eks": "kubernetes",
        "nat": "networking",
        "elastic_ip": "networking",
        "load_bal": "networking",
        "lambda": "compute",
        "cloudwatch": "observability",
    }
    enriched: list[dict[str, Any]] = []
    for index, source in enumerate(findings):
        finding = dict(source)
        resource_type = str(finding.get("resource_type") or "")
        monthly_value = _optional_float(finding.get("estimated_monthly_savings"))
        annual_value = _optional_float(finding.get("estimated_annual_savings"))
        quantified = monthly_value is not None and monthly_value > 0
        severity = str(finding.get("severity") or "medium")
        confidence = str(finding.get("confidence") or "medium")
        category = next(
            (
                value
                for prefix, value in category_by_type.items()
                if prefix in resource_type
            ),
            "compute",
        )
        priority = (
            "P1"
            if quantified and (severity == "high" or confidence == "high")
            else "P2"
            if quantified or severity == "high"
            else "P3"
        )
        timing = (
            "now" if priority == "P1" else
            "this_sprint" if priority == "P2" else
            "within_30_days"
        )
        owner = (
            "Platform / Infrastructure"
            if category == "kubernetes"
            else "Database / Application owner"
            if category == "database"
            else "Storage or workload owner"
            if category == "storage"
            else "Observability owner"
            if category == "observability"
            else "Workload engineering owner"
        )
        difficulty = (
            "high" if category == "kubernetes"
            else "low" if category in {"storage", "observability"}
            else "medium"
        )
        operational_risk = (
            "medium" if category in {"compute", "database", "kubernetes"}
            else "low"
        )
        finding.update(
            {
                "id": str(finding.get("id") or f"{resource_type}:{finding.get('resource_name') or index}"),
                "scope": {
                    "type": "region",
                    "region": region,
                    "account_id": None,
                },
                "priority": priority,
                "status": "confirmed_savings" if quantified else "requires_validation",
                "category": category,
                "monthly_savings": monthly_value,
                "annual_savings": annual_value,
                "confidence": "moderate" if confidence == "medium" else confidence,
                "difficulty": difficulty,
                "operational_risk": operational_risk,
                "estimated_effort": (
                    "1–2 hours" if difficulty == "low"
                    else "1–3 days" if difficulty == "medium"
                    else "One sprint"
                ),
                "owner": owner,
                "timing": timing,
                "roi_label": (
                    "very_high" if quantified and difficulty == "low"
                    else "high" if quantified
                    else "strategic"
                ),
                "customer_impact": "unknown",
                "downtime_expected": "possible" if operational_risk != "low" else "no",
                "rollback_difficulty": operational_risk,
                "calculation": {
                    "basis": str(finding.get("savings_basis") or ""),
                    "period_days": 30,
                    "pricing_source": str(finding.get("savings_basis") or "Not quantified"),
                    "assumptions": [],
                    "limitations": [] if quantified else ["Savings require validation before they can be booked."],
                },
                "recommended_action": str(finding.get("description") or ""),
                "expected_outcome": (
                    "Reduce the evidenced monthly AWS charge."
                    if quantified
                    else "Produce enough evidence to make a safe optimization decision."
                ),
                "missing_evidence": [] if quantified else ["A defensible monetary basis"],
                "savings_overlap_group": _savings_overlap_key(finding, index),
            }
        )
        enriched.append(finding)
    return enriched


def aggregate_confirmed_savings(findings: list[dict[str, Any]]) -> dict[str, str] | None:
    """Sum quantified findings, taking only the largest overlapping saving."""
    monthly = Decimal("0")
    grouped: dict[str, Decimal] = {}
    for index, finding in enumerate(findings):
        try:
            amount = Decimal(str(finding.get("estimated_monthly_savings", "")))
        except InvalidOperation:
            continue
        if amount > 0:
            key = _savings_overlap_key(finding, index)
            grouped[key] = max(grouped.get(key, Decimal("0")), amount)
    for amount in grouped.values():
        monthly += amount
    quantified = len(grouped)
    if not quantified:
        return None
    annual = monthly * Decimal("12")
    return {
        "monthly": f"{monthly.quantize(Decimal('0.01')):.2f}",
        "annual": f"{annual.quantize(Decimal('0.01')):.2f}",
        "currency": "USD",
        "findings_quantified": str(quantified),
    }
