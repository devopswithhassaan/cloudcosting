"""AWS resource discovery through an explicitly supplied boto3 session."""

from __future__ import annotations

import os
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation
from typing import Any, Callable

import boto3
from botocore.exceptions import (
    BotoCoreError,
    ClientError,
    NoCredentialsError,
    PartialCredentialsError,
)


class AWSScannerError(RuntimeError):
    """Base exception for AWS inventory failures."""


class AWSCredentialsError(AWSScannerError):
    """Raised when AWS credentials are missing or invalid."""


class AWSAccessDeniedError(AWSScannerError):
    """Raised when the IAM identity cannot read the requested inventory."""


class AWSRegionError(AWSScannerError):
    """Raised when an AWS Region is invalid or unavailable."""


AUTH_CODES = {
    "AuthFailure",
    "ExpiredToken",
    "InvalidAccessKeyId",
    "InvalidClientTokenId",
    "SignatureDoesNotMatch",
    "UnrecognizedClientException",
}
ACCESS_CODES = {"AccessDenied", "AccessDeniedException", "UnauthorizedOperation"}


def _default_region() -> str:
    return os.getenv("AWS_DEFAULT_REGION", "us-east-1")


def _translate_error(exc: Exception) -> AWSScannerError:
    if isinstance(exc, (NoCredentialsError, PartialCredentialsError)):
        return AWSCredentialsError(
            "AWS credentials are not configured. Set AWS credentials or attach an IAM role."
        )
    if isinstance(exc, ClientError):
        error = exc.response.get("Error", {})
        code = str(error.get("Code", ""))
        message = str(error.get("Message", exc))
        if code in AUTH_CODES:
            return AWSCredentialsError(f"AWS authentication failed: {message}")
        if code in ACCESS_CODES:
            return AWSAccessDeniedError(f"AWS access denied: {message}")
        if code in {"InvalidParameterValue", "InvalidParameterCombination"}:
            return AWSRegionError(message)
        return AWSScannerError(f"AWS API error ({code or 'unknown'}): {message}")
    return AWSScannerError(f"AWS SDK error: {exc}")


def _run(operation: Callable[[], Any]) -> Any:
    try:
        return operation()
    except (BotoCoreError, ClientError) as exc:
        raise _translate_error(exc) from exc


def _tags(items: list[dict[str, Any]] | None) -> dict[str, str]:
    return {
        str(item.get("Key")): str(item.get("Value", ""))
        for item in (items or [])
        if item.get("Key") is not None
    }


def _name(tags: dict[str, str], fallback: str) -> str:
    return tags.get("Name") or fallback


def _iso(value: Any) -> str | None:
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, str) and value:
        return value
    return None


def list_regions(session: boto3.Session) -> list[dict[str, str]]:
    """Return Regions enabled for the authenticated AWS account."""
    ec2 = session.client("ec2", region_name=_default_region())
    response = _run(lambda: ec2.describe_regions(AllRegions=False))
    return sorted(
        [
            {
                "name": region["RegionName"],
                "endpoint": region.get("Endpoint", ""),
            }
            for region in response.get("Regions", [])
        ],
        key=lambda region: region["name"],
    )


def get_cost_summary(
    session: boto3.Session, selected_region: str | None = None
) -> dict[str, Any]:
    """Return account and selected-region spend using one Cost Explorer request.

    Cost Explorer is deliberately called once per manual analysis. Grouping the
    same request by service and region lets the report show useful regional
    context without doubling the customer's Cost Explorer API requests.
    """
    end = date.today()
    start = end - timedelta(days=30)
    client = session.client("ce", region_name="us-east-1")
    response = client.get_cost_and_usage(
        TimePeriod={"Start": start.isoformat(), "End": end.isoformat()},
        Granularity="DAILY",
        Metrics=["UnblendedCost"],
        GroupBy=[
            {"Type": "DIMENSION", "Key": "SERVICE"},
            {"Type": "DIMENSION", "Key": "REGION"},
        ],
    )

    totals: dict[str, Decimal] = {}
    regional_totals: dict[str, Decimal] = {}
    selected_region_services: dict[str, Decimal] = {}
    selected_region_total = Decimal("0")
    daily_totals: dict[str, Decimal] = {}
    currency = "USD"
    for period in response.get("ResultsByTime", []):
        period_start = str(period.get("TimePeriod", {}).get("Start") or "")
        for group in period.get("Groups", []):
            keys = group.get("Keys") or []
            metric = group.get("Metrics", {}).get("UnblendedCost", {})
            if not keys:
                continue
            try:
                amount = Decimal(str(metric.get("Amount", "0")))
            except InvalidOperation:
                continue
            service = str(keys[0])
            region = str(keys[1]) if len(keys) > 1 else ""
            totals[service] = totals.get(service, Decimal("0")) + amount
            if period_start:
                daily_totals[period_start] = (
                    daily_totals.get(period_start, Decimal("0")) + amount
                )
            if region:
                regional_totals[region] = regional_totals.get(
                    region, Decimal("0")
                ) + amount
            if selected_region and region == selected_region:
                selected_region_total += amount
                selected_region_services[service] = (
                    selected_region_services.get(service, Decimal("0")) + amount
                )
            currency = str(metric.get("Unit") or currency)

    by_service = [
        {"service": service, "cost": f"{amount.quantize(Decimal('0.01')):.2f}"}
        for service, amount in sorted(
            totals.items(), key=lambda item: item[1], reverse=True
        )
    ]
    total = sum(totals.values(), Decimal("0"))
    return {
        "total_cost_30d": f"{total.quantize(Decimal('0.01')):.2f}",
        "selected_region": selected_region,
        "selected_region_cost_30d": (
            f"{selected_region_total.quantize(Decimal('0.01')):.2f}"
            if selected_region
            else None
        ),
        "currency": currency,
        "by_service": by_service,
        "selected_region_by_service": [
            {
                "service": service,
                "cost": f"{amount.quantize(Decimal('0.01')):.2f}",
            }
            for service, amount in sorted(
                selected_region_services.items(),
                key=lambda item: item[1],
                reverse=True,
            )
        ],
        "by_region": [
            {"region": region, "cost": f"{amount.quantize(Decimal('0.01')):.2f}"}
            for region, amount in sorted(
                regional_totals.items(), key=lambda item: item[1], reverse=True
            )
        ],
        "by_day": [
            {"date": day, "cost": f"{amount.quantize(Decimal('0.01')):.2f}"}
            for day, amount in sorted(daily_totals.items())
        ],
        "period_days": 30,
        "source": "AWS Cost Explorer",
    }


def get_savings_plan_recommendation(session: boto3.Session) -> dict[str, Any]:
    """Return AWS-generated one-year Compute Savings Plans economics.

    This is a separate Cost Explorer request made only during a user-started
    audit. AWS, not the language model, calculates the commitment and savings.
    """
    client = session.client("ce", region_name="us-east-1")
    response = client.get_savings_plans_purchase_recommendation(
        SavingsPlansType="COMPUTE_SP",
        TermInYears="ONE_YEAR",
        PaymentOption="NO_UPFRONT",
        LookbackPeriodInDays="THIRTY_DAYS",
    )
    recommendation = response.get("SavingsPlansPurchaseRecommendation", {})
    summary = recommendation.get(
        "SavingsPlansPurchaseRecommendationSummary", {}
    )
    return {
        "available": True,
        "recommendation_id": response.get("Metadata", {}).get("RecommendationId"),
        "generated_at": response.get("Metadata", {}).get("GenerationTimestamp"),
        "plan_type": recommendation.get("SavingsPlansType", "COMPUTE_SP"),
        "term": recommendation.get("TermInYears", "ONE_YEAR"),
        "payment_option": recommendation.get("PaymentOption", "NO_UPFRONT"),
        "lookback": recommendation.get(
            "LookbackPeriodInDays", "THIRTY_DAYS"
        ),
        "currency": summary.get("CurrencyCode", "USD"),
        "current_on_demand_spend": summary.get("CurrentOnDemandSpend", "0"),
        "estimated_monthly_savings": summary.get(
            "EstimatedMonthlySavingsAmount", "0"
        ),
        "estimated_savings_percentage": summary.get(
            "EstimatedSavingsPercentage", "0"
        ),
        "hourly_commitment": summary.get("HourlyCommitmentToPurchase", "0"),
        "recommendation_count": summary.get("TotalRecommendationCount", "0"),
        "source": "AWS Cost Explorer Savings Plans recommendation",
    }


def get_data_transfer_cost_summary(
    session: boto3.Session, selected_region: str
) -> dict[str, Any]:
    """Return measured cross-AZ transfer charges for the selected Region."""
    end = date.today()
    start = end - timedelta(days=30)
    client = session.client("ce", region_name="us-east-1")
    response = client.get_cost_and_usage(
        TimePeriod={"Start": start.isoformat(), "End": end.isoformat()},
        Granularity="MONTHLY",
        Metrics=["UnblendedCost", "UsageQuantity"],
        Filter={
            "Dimensions": {
                "Key": "REGION",
                "Values": [selected_region],
            }
        },
        GroupBy=[{"Type": "DIMENSION", "Key": "USAGE_TYPE"}],
    )
    cross_az_cost = Decimal("0")
    cross_az_usage = Decimal("0")
    internet_egress_cost = Decimal("0")
    internet_egress_usage = Decimal("0")
    currency = "USD"
    usage_types: list[dict[str, str]] = []
    for period in response.get("ResultsByTime", []):
        for group in period.get("Groups", []):
            usage_type = str((group.get("Keys") or [""])[0])
            cost_metric = group.get("Metrics", {}).get("UnblendedCost", {})
            usage_metric = group.get("Metrics", {}).get("UsageQuantity", {})
            try:
                cost = Decimal(str(cost_metric.get("Amount", "0")))
                usage = Decimal(str(usage_metric.get("Amount", "0")))
            except InvalidOperation:
                continue
            is_cross_az = "DataTransfer-Regional-Bytes" in usage_type
            is_egress = (
                "DataTransfer-Out-Bytes" in usage_type
                and "CloudFront" not in usage_type
            )
            if not is_cross_az and not is_egress:
                continue
            if is_cross_az:
                cross_az_cost += cost
                cross_az_usage += usage
            if is_egress:
                internet_egress_cost += cost
                internet_egress_usage += usage
            currency = str(cost_metric.get("Unit") or currency)
            usage_types.append(
                {
                    "usage_type": usage_type,
                    "cost": f"{cost.quantize(Decimal('0.01')):.2f}",
                    "usage_quantity": f"{usage.quantize(Decimal('0.01')):.2f}",
                    "usage_unit": str(usage_metric.get("Unit") or ""),
                }
            )
    return {
        "available": True,
        "region": selected_region,
        "cross_az_cost_30d": f"{cross_az_cost.quantize(Decimal('0.01')):.2f}",
        "cross_az_usage_30d": f"{cross_az_usage.quantize(Decimal('0.01')):.2f}",
        "internet_egress_cost_30d": f"{internet_egress_cost.quantize(Decimal('0.01')):.2f}",
        "internet_egress_usage_30d": f"{internet_egress_usage.quantize(Decimal('0.01')):.2f}",
        "currency": currency,
        "usage_types": usage_types,
        "source": "AWS Cost Explorer usage-type analysis",
    }


def get_rds_reservation_recommendation(
    session: boto3.Session,
) -> dict[str, Any]:
    """Return AWS-generated one-year RDS reservation savings economics."""
    client = session.client("ce", region_name="us-east-1")
    response = client.get_reservation_purchase_recommendation(
        Service="Amazon Relational Database Service",
        TermInYears="ONE_YEAR",
        PaymentOption="NO_UPFRONT",
        LookbackPeriodInDays="THIRTY_DAYS",
    )
    monthly = Decimal("0")
    percentages: list[Decimal] = []
    currency = "USD"
    for recommendation in response.get("Recommendations", []):
        summary = recommendation.get("RecommendationSummary", {})
        try:
            monthly += Decimal(
                str(summary.get("TotalEstimatedMonthlySavingsAmount", "0"))
            )
            percentages.append(
                Decimal(
                    str(
                        summary.get(
                            "TotalEstimatedMonthlySavingsPercentage", "0"
                        )
                    )
                )
            )
        except InvalidOperation:
            continue
        currency = str(summary.get("CurrencyCode") or currency)
    return {
        "available": True,
        "recommendation_id": response.get("Metadata", {}).get("RecommendationId"),
        "generated_at": response.get("Metadata", {}).get("GenerationTimestamp"),
        "service": "Amazon Relational Database Service",
        "term": "ONE_YEAR",
        "payment_option": "NO_UPFRONT",
        "lookback": "THIRTY_DAYS",
        "currency": currency,
        "estimated_monthly_savings": f"{monthly.quantize(Decimal('0.01')):.2f}",
        "estimated_savings_percentage": (
            f"{(sum(percentages) / len(percentages)).quantize(Decimal('0.01')):.2f}"
            if percentages
            else "0.00"
        ),
        "recommendation_count": str(len(response.get("Recommendations", []))),
        "source": "AWS Cost Explorer RDS reservation recommendation",
    }


def _optimizer_savings(option: dict[str, Any]) -> tuple[Decimal, str, Decimal]:
    savings = (
        option.get("savingsOpportunityAfterDiscounts")
        or option.get("savingsOpportunity")
        or {}
    )
    estimate = savings.get("estimatedMonthlySavings") or {}
    try:
        amount = Decimal(str(estimate.get("value", "0")))
        percentage = Decimal(
            str(
                savings.get("savingsOpportunityPercentage")
                or savings.get("savingsOpportunityPercentageAfterDiscounts")
                or "0"
            )
        )
    except InvalidOperation:
        return Decimal("0"), "USD", Decimal("0")
    return amount, str(estimate.get("currency") or "USD"), percentage


def get_compute_optimizer_recommendations(
    session: boto3.Session, region: str
) -> tuple[list[dict[str, Any]], list[dict[str, str]], dict[str, Any]]:
    """Return AWS-generated rightsizing recommendations with isolated failures."""
    client = session.client("compute-optimizer", region_name=region)
    recommendations: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    optimizer_status: dict[str, Any] = {
        "enrolled": False,
        "enrollment_status": "Unknown",
        "enhanced_infrastructure_metrics": "Unknown",
        "evaluated_resources": [],
    }
    try:
        enrollment = client.get_enrollment_status()
        enrollment_status = str(enrollment.get("status") or "Unknown")
        optimizer_status["enrollment_status"] = enrollment_status
        optimizer_status["enrolled"] = enrollment_status.lower() == "active"
        if optimizer_status["enrolled"]:
            preferences = client.get_recommendation_preferences(
                resourceType="Ec2Instance",
                maxResults=100,
            )
            details = preferences.get("recommendationPreferencesDetails") or []
            optimizer_status["enhanced_infrastructure_metrics"] = (
                "Active"
                if any(
                    str(item.get("enhancedInfrastructureMetrics") or "").lower()
                    == "active"
                    for item in details
                )
                else "Inactive"
            )
    except (BotoCoreError, ClientError) as exc:
        code = (
            str(exc.response.get("Error", {}).get("Code", ""))
            if isinstance(exc, ClientError)
            else ""
        )
        if code in {"OptInRequiredException", "OptInRequired"}:
            optimizer_status["enrollment_status"] = "Inactive"
        else:
            errors.append(
                {
                    "service": "Compute Optimizer status",
                    "region": region,
                    "message": str(_translate_error(exc)),
                }
            )
    specifications = (
        (
            "EC2",
            client.get_ec2_instance_recommendations,
            "instanceRecommendations",
            "instanceArn",
            "instanceName",
            "currentInstanceType",
            "recommendationOptions",
            "instanceType",
        ),
        (
            "EBS",
            client.get_ebs_volume_recommendations,
            "volumeRecommendations",
            "volumeArn",
            "volumeArn",
            "currentConfiguration",
            "volumeRecommendationOptions",
            "configuration",
        ),
        (
            "Lambda",
            client.get_lambda_function_recommendations,
            "lambdaFunctionRecommendations",
            "functionArn",
            "functionArn",
            "currentMemorySize",
            "memorySizeRecommendationOptions",
            "memorySize",
        ),
        (
            "RDS",
            client.get_rds_database_recommendations,
            "rdsDBRecommendations",
            "resourceArn",
            "resourceArn",
            "currentDBInstanceClass",
            "instanceRecommendationOptions",
            "dbInstanceClass",
        ),
    )
    for (
        service,
        operation,
        response_key,
        arn_key,
        name_key,
        current_key,
        options_key,
        target_key,
    ) in specifications:
        try:
            next_token: str | None = None
            while True:
                kwargs = {"nextToken": next_token} if next_token else {}
                response = operation(**kwargs)
                for item in response.get(response_key, []):
                    finding = str(
                        item.get("finding")
                        or item.get("instanceFinding")
                        or ""
                    )
                    options = item.get(options_key) or []
                    if service == "EC2":
                        optimizer_status["evaluated_resources"].append(
                            {
                                "resource_arn": item.get(arn_key),
                                "resource_name": item.get(name_key) or item.get(arn_key),
                                "finding": finding or "Unknown",
                                "lookback_days": (
                                    item.get("lookBackPeriodInDays")
                                    or item.get("lookbackPeriodInDays")
                                    or 0
                                ),
                            }
                        )
                    if finding.lower() in {"optimized", "notapplicable"} or not options:
                        continue
                    option = min(
                        options,
                        key=lambda value: int(value.get("rank") or 999),
                    )
                    amount, currency, percentage = _optimizer_savings(option)
                    if amount <= 0:
                        continue
                    current = item.get(current_key)
                    if isinstance(current, dict):
                        current = json_safe_configuration(current)
                    target = option.get(target_key)
                    if isinstance(target, dict):
                        target = json_safe_configuration(target)
                    recommendations.append(
                        {
                            "service": service,
                            "resource_arn": item.get(arn_key),
                            "resource_name": item.get(name_key) or item.get(arn_key),
                            "finding": finding or "NotOptimized",
                            "reason_codes": (
                                item.get("findingReasonCodes")
                                or item.get("instanceFindingReasonCodes")
                                or item.get("storageFindingReasonCodes")
                                or []
                            ),
                            "current_configuration": current,
                            "recommended_configuration": target,
                            "performance_risk": option.get("performanceRisk"),
                            "lookback_days": (
                                item.get("lookBackPeriodInDays")
                                or item.get("lookbackPeriodInDays")
                            ),
                            "estimated_monthly_savings": f"{amount:.2f}",
                            "estimated_savings_percentage": f"{percentage:.2f}",
                            "currency": currency,
                            "source": "AWS Compute Optimizer",
                        }
                    )
                next_token = response.get("nextToken")
                if not next_token:
                    break
        except (BotoCoreError, ClientError) as exc:
            code = (
                str(exc.response.get("Error", {}).get("Code", ""))
                if isinstance(exc, ClientError)
                else ""
            )
            if code in {"OptInRequiredException", "OptInRequired"}:
                errors.append(
                    {
                        "service": "Compute Optimizer",
                        "region": region,
                        "message": (
                            "AWS Compute Optimizer is not enabled for this account. "
                            "The rest of the analysis completed normally."
                        ),
                    }
                )
                break
            errors.append(
                {
                    "service": f"Compute Optimizer {service}",
                    "region": region,
                    "message": str(_translate_error(exc)),
                }
            )
    return recommendations, errors, optimizer_status


def json_safe_configuration(value: dict[str, Any]) -> str:
    """Render small AWS configuration objects without leaking tags."""
    return ", ".join(
        f"{key}={item}"
        for key, item in sorted(value.items())
        if isinstance(item, (str, int, float, bool))
    )


def _append_ec2_instances(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("ec2", region_name=region)
    paginator = client.get_paginator("describe_instances")
    for page in paginator.paginate():
        for reservation in page.get("Reservations", []):
            for instance in reservation.get("Instances", []):
                tags = _tags(instance.get("Tags"))
                resources.append(
                    {
                        "provider": "aws",
                        "type": "ec2_instance",
                        "name": _name(tags, instance["InstanceId"]),
                        "id": instance["InstanceId"],
                        "location": region,
                        "sku": instance.get("InstanceType"),
                        "state": instance.get("State", {}).get("Name"),
                        "created_at": _iso(instance.get("LaunchTime")),
                        "architecture": instance.get("Architecture"),
                        "platform": instance.get("PlatformDetails"),
                        "tags": tags,
                    }
                )


def _append_auto_scaling_groups(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("autoscaling", region_name=region)
    for page in client.get_paginator("describe_auto_scaling_groups").paginate():
        for group in page.get("AutoScalingGroups", []):
            instances = group.get("Instances") or []
            resources.append(
                {
                    "provider": "aws",
                    "type": "auto_scaling_group",
                    "name": group.get("AutoScalingGroupName"),
                    "id": group.get("AutoScalingGroupARN"),
                    "location": region,
                    "region": region,
                    "minimum_size": group.get("MinSize"),
                    "maximum_size": group.get("MaxSize"),
                    "desired_capacity": group.get("DesiredCapacity"),
                    "instance_count": len(instances),
                    "in_service_count": sum(
                        1 for item in instances if item.get("LifecycleState") == "InService"
                    ),
                    "created_at": _iso(group.get("CreatedTime")),
                    "tags": _tags(group.get("Tags")),
                }
            )


def _append_vpc_endpoints(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("ec2", region_name=region)
    for endpoint in client.describe_vpc_endpoints().get("VpcEndpoints", []):
        tags = _tags(endpoint.get("Tags"))
        resources.append(
            {
                "provider": "aws",
                "type": "vpc_endpoint",
                "name": _name(tags, endpoint.get("VpcEndpointId", "unknown")),
                "id": endpoint.get("VpcEndpointId"),
                "location": region,
                "region": region,
                "service_name": endpoint.get("ServiceName"),
                "endpoint_type": endpoint.get("VpcEndpointType"),
                "state": endpoint.get("State"),
                "vpc_id": endpoint.get("VpcId"),
                "created_at": _iso(endpoint.get("CreationTimestamp")),
                "tags": tags,
            }
        )


def _append_cloudwatch_alarms(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("cloudwatch", region_name=region)
    for page in client.get_paginator("describe_alarms").paginate():
        for alarm in page.get("MetricAlarms", []):
            resources.append(
                {
                    "provider": "aws",
                    "type": "cloudwatch_alarm",
                    "name": alarm.get("AlarmName"),
                    "id": alarm.get("AlarmArn"),
                    "location": region,
                    "region": region,
                    "state": alarm.get("StateValue"),
                    "state_updated_at": _iso(alarm.get("StateUpdatedTimestamp")),
                    "actions_enabled": alarm.get("ActionsEnabled"),
                    "namespace": alarm.get("Namespace"),
                    "metric_name": alarm.get("MetricName"),
                    "tags": {},
                }
            )
    custom_metrics: set[tuple[str, str]] = set()
    for page in client.get_paginator("list_metrics").paginate(RecentlyActive="PT3H"):
        for metric in page.get("Metrics", []):
            namespace = str(metric.get("Namespace") or "")
            if namespace and not namespace.startswith("AWS/"):
                custom_metrics.add((namespace, str(metric.get("MetricName") or "")))
        if len(custom_metrics) >= 10000:
            break
    resources.append(
        {
            "provider": "aws",
            "type": "cloudwatch_metric_inventory",
            "name": "Custom metrics active in the last 3 hours",
            "id": f"cloudwatch-custom-metrics:{region}",
            "location": region,
            "region": region,
            "custom_metric_count": len(custom_metrics),
            "truncated": len(custom_metrics) >= 10000,
            "tags": {},
        }
    )



def _append_ebs_volumes(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("ec2", region_name=region)
    for page in client.get_paginator("describe_volumes").paginate():
        for volume in page.get("Volumes", []):
            tags = _tags(volume.get("Tags"))
            resources.append(
                {
                    "provider": "aws",
                    "type": "ebs_volume",
                    "name": _name(tags, volume["VolumeId"]),
                    "id": volume["VolumeId"],
                    "location": volume.get("AvailabilityZone", region),
                    "region": region,
                    "sku": volume.get("VolumeType"),
                    "state": volume.get("State"),
                    "size_gib": volume.get("Size"),
                    "attachments": len(volume.get("Attachments", [])),
                    "created_at": _iso(volume.get("CreateTime")),
                    "tags": tags,
                }
            )



def _append_elastic_ips(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("ec2", region_name=region)
    for address in client.describe_addresses().get("Addresses", []):
        tags = _tags(address.get("Tags"))
        identifier = address.get("AllocationId") or address.get("PublicIp", "unknown")
        resources.append(
            {
                "provider": "aws",
                "type": "elastic_ip",
                "name": _name(tags, identifier),
                "id": identifier,
                "location": region,
                "sku": "standard",
                "associated": bool(address.get("AssociationId")),
                "tags": tags,
            }
        )



def _append_nat_gateways(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("ec2", region_name=region)
    for page in client.get_paginator("describe_nat_gateways").paginate():
        for gateway in page.get("NatGateways", []):
            tags = _tags(gateway.get("Tags"))
            resources.append(
                {
                    "provider": "aws",
                    "type": "nat_gateway",
                    "name": _name(tags, gateway["NatGatewayId"]),
                    "id": gateway["NatGatewayId"],
                    "location": region,
                    "sku": "nat-gateway",
                    "state": gateway.get("State"),
                    "created_at": _iso(gateway.get("CreateTime")),
                    "tags": tags,
                }
            )


def _append_rds(session: boto3.Session, resources: list[dict[str, Any]], region: str) -> None:
    client = session.client("rds", region_name=region)
    for page in client.get_paginator("describe_db_instances").paginate():
        for database in page.get("DBInstances", []):
            tags = _tags(database.get("TagList"))
            resources.append(
                {
                    "provider": "aws",
                    "type": "rds_instance",
                    "name": database["DBInstanceIdentifier"],
                    "id": database.get("DBInstanceArn"),
                    "location": database.get("AvailabilityZone", region),
                    "sku": database.get("DBInstanceClass"),
                    "engine": database.get("Engine"),
                    "state": database.get("DBInstanceStatus"),
                    "multi_az": database.get("MultiAZ"),
                    "storage_gib": database.get("AllocatedStorage"),
                    "storage_type": database.get("StorageType"),
                    "backup_retention_days": database.get("BackupRetentionPeriod"),
                    "read_replica_source": database.get(
                        "ReadReplicaSourceDBInstanceIdentifier"
                    ),
                    "read_replica_ids": database.get(
                        "ReadReplicaDBInstanceIdentifiers", []
                    ),
                    "created_at": _iso(database.get("InstanceCreateTime")),
                    "tags": tags,
                }
            )


def _append_load_balancers(session: boto3.Session, resources: list[dict[str, Any]], region: str) -> None:
    client = session.client("elbv2", region_name=region)
    for page in client.get_paginator("describe_load_balancers").paginate():
        for load_balancer in page.get("LoadBalancers", []):
            resources.append(
                {
                    "provider": "aws",
                    "type": "load_balancer",
                    "name": load_balancer["LoadBalancerName"],
                    "id": load_balancer.get("LoadBalancerArn"),
                    "location": region,
                    "sku": load_balancer.get("Type"),
                    "state": load_balancer.get("State", {}).get("Code"),
                    "created_at": _iso(load_balancer.get("CreatedTime")),
                    "tags": {},
                }
            )


def _append_lambda(session: boto3.Session, resources: list[dict[str, Any]], region: str) -> None:
    client = session.client("lambda", region_name=region)
    for page in client.get_paginator("list_functions").paginate():
        for function in page.get("Functions", []):
            function_name = function["FunctionName"]
            provisioned_concurrency = 0
            try:
                for config_page in client.get_paginator(
                    "list_provisioned_concurrency_configs"
                ).paginate(FunctionName=function_name):
                    provisioned_concurrency += sum(
                        int(config.get("RequestedProvisionedConcurrentExecutions", 0))
                        for config in config_page.get(
                            "ProvisionedConcurrencyConfigs", []
                        )
                    )
            except ClientError:
                provisioned_concurrency = -1
            resources.append(
                {
                    "provider": "aws",
                    "type": "lambda_function",
                    "name": function_name,
                    "id": function.get("FunctionArn"),
                    "location": region,
                    "sku": f"{function.get('MemorySize', 0)} MB",
                    "runtime": function.get("Runtime"),
                    "memory_mb": function.get("MemorySize"),
                    "timeout_seconds": function.get("Timeout"),
                    "provisioned_concurrency": provisioned_concurrency,
                    "created_at": _iso(function.get("LastModified")),
                    "tags": {},
                }
            )


def _append_ecs(session: boto3.Session, resources: list[dict[str, Any]], region: str) -> None:
    client = session.client("ecs", region_name=region)
    cluster_arns: list[str] = []
    for page in client.get_paginator("list_clusters").paginate():
        cluster_arns.extend(page.get("clusterArns", []))
    for offset in range(0, len(cluster_arns), 100):
        response = client.describe_clusters(
            clusters=cluster_arns[offset : offset + 100], include=["TAGS"]
        )
        for cluster in response.get("clusters", []):
            resources.append(
                {
                    "provider": "aws",
                    "type": "ecs_cluster",
                    "name": cluster["clusterName"],
                    "id": cluster.get("clusterArn"),
                    "location": region,
                    "sku": "ecs",
                    "state": cluster.get("status"),
                    "running_tasks": cluster.get("runningTasksCount"),
                    "registered_instances": cluster.get("registeredContainerInstancesCount"),
                    "tags": _tags(cluster.get("tags")),
                }
            )


def _append_eks(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("eks", region_name=region)
    cluster_names: list[str] = []
    for page in client.get_paginator("list_clusters").paginate():
        cluster_names.extend(page.get("clusters", []))

    clusters: list[dict[str, Any]] = []
    versions: set[str] = set()
    for cluster_name in cluster_names:
        cluster = client.describe_cluster(name=cluster_name).get("cluster", {})
        if not cluster:
            continue
        clusters.append(cluster)
        if cluster.get("version"):
            versions.add(str(cluster["version"]))

    lifecycle_by_version: dict[str, dict[str, Any]] = {}
    if versions:
        lifecycle_response = client.describe_cluster_versions(
            clusterVersions=sorted(versions),
        )
        lifecycle_by_version = {
            str(item.get("clusterVersion")): item
            for item in lifecycle_response.get("clusterVersions", [])
            if item.get("clusterVersion")
        }

    for cluster in clusters:
        version = str(cluster.get("version") or "")
        lifecycle = lifecycle_by_version.get(version, {})
        resources.append(
            {
                "provider": "aws",
                "type": "eks_cluster",
                "name": cluster.get("name"),
                "id": cluster.get("arn"),
                "location": region,
                "region": region,
                "sku": version,
                "state": cluster.get("status"),
                "created_at": _iso(cluster.get("createdAt")),
                "version": version,
                "version_status": str(
                    lifecycle.get("versionStatus")
                    or lifecycle.get("status")
                    or ""
                ).upper().replace("-", "_").replace(" ", "_"),
                "end_of_standard_support": _iso(
                    lifecycle.get("endOfStandardSupportDate")
                ),
                "end_of_extended_support": _iso(
                    lifecycle.get("endOfExtendedSupportDate")
                ),
                "support_type": cluster.get("upgradePolicy", {}).get("supportType"),
                "tags": cluster.get("tags") or {},
            }
        )
        for page in client.get_paginator("list_nodegroups").paginate(
            clusterName=cluster.get("name")
        ):
            for nodegroup_name in page.get("nodegroups", []):
                nodegroup = client.describe_nodegroup(
                    clusterName=cluster.get("name"),
                    nodegroupName=nodegroup_name,
                ).get("nodegroup", {})
                scaling = nodegroup.get("scalingConfig") or {}
                resources.append(
                    {
                        "provider": "aws",
                        "type": "eks_node_group",
                        "name": nodegroup_name,
                        "id": nodegroup.get("nodegroupArn"),
                        "location": region,
                        "region": region,
                        "cluster_name": cluster.get("name"),
                        "sku": ",".join(nodegroup.get("instanceTypes") or []),
                        "state": nodegroup.get("status"),
                        "created_at": _iso(nodegroup.get("createdAt")),
                        "desired_size": scaling.get("desiredSize"),
                        "minimum_size": scaling.get("minSize"),
                        "maximum_size": scaling.get("maxSize"),
                        "capacity_type": nodegroup.get("capacityType"),
                        "ami_type": nodegroup.get("amiType"),
                        "tags": nodegroup.get("tags") or {},
                    }
                )


def _append_msk(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("kafka", region_name=region)
    next_token: str | None = None
    while True:
        kwargs = {"NextToken": next_token} if next_token else {}
        response = client.list_clusters_v2(**kwargs)
        for summary in response.get("ClusterInfoList", []):
            cluster_arn = summary.get("ClusterArn")
            details = (
                client.describe_cluster_v2(ClusterArn=cluster_arn).get(
                    "ClusterInfo", {}
                )
                if cluster_arn
                else summary
            )
            provisioned = details.get("Provisioned") or {}
            broker = provisioned.get("BrokerNodeGroupInfo") or {}
            broker_ids: list[str] = []
            if cluster_arn and provisioned:
                node_token: str | None = None
                while True:
                    node_kwargs = {"ClusterArn": cluster_arn}
                    if node_token:
                        node_kwargs["NextToken"] = node_token
                    node_response = client.list_nodes(**node_kwargs)
                    broker_ids.extend(
                        str(node.get("BrokerNodeInfo", {}).get("BrokerId"))
                        for node in node_response.get("NodeInfoList", [])
                        if node.get("BrokerNodeInfo", {}).get("BrokerId") is not None
                    )
                    node_token = node_response.get("NextToken")
                    if not node_token:
                        break
            resources.append(
                {
                    "provider": "aws",
                    "type": "msk_cluster",
                    "name": details.get("ClusterName"),
                    "id": cluster_arn,
                    "location": region,
                    "region": region,
                    "sku": broker.get("InstanceType") or details.get("ClusterType"),
                    "state": details.get("State"),
                    "created_at": _iso(details.get("CreationTime")),
                    "kafka_version": provisioned.get("CurrentBrokerSoftwareInfo", {}).get(
                        "KafkaVersion"
                    ),
                    "broker_count": provisioned.get("NumberOfBrokerNodes"),
                    "broker_ids": broker_ids,
                    "storage_mode": provisioned.get("StorageMode"),
                    "tags": {},
                }
            )
        next_token = response.get("NextToken")
        if not next_token:
            break


def _append_transfer_family(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("transfer", region_name=region)
    for page in client.get_paginator("list_servers").paginate():
        for summary in page.get("Servers", []):
            server_id = summary.get("ServerId")
            details = (
                client.describe_server(ServerId=server_id).get("Server", {})
                if server_id
                else summary
            )
            resources.append(
                {
                    "provider": "aws",
                    "type": "transfer_server",
                    "name": server_id,
                    "id": server_id,
                    "location": region,
                    "region": region,
                    "sku": ",".join(details.get("Protocols", [])),
                    "state": details.get("State"),
                    "endpoint_type": details.get("EndpointType"),
                    "tags": _tags(details.get("Tags")),
                }
            )


def _append_s3(session: boto3.Session, resources: list[dict[str, Any]]) -> None:
    """Append account-wide S3 buckets exactly once per audit."""
    client = session.client("s3", region_name=_default_region())
    protected_prefixes = tuple(
        prefix.strip().lower()
        for prefix in os.getenv(
            "CLOUDCOST_PROTECTED_RESOURCE_PREFIXES", "cloudcost-,cloudcosting-"
        ).split(",")
        if prefix.strip()
    )
    for bucket in client.list_buckets().get("Buckets", []):
        bucket_name = str(bucket["Name"])
        location = client.get_bucket_location(Bucket=bucket["Name"]).get(
            "LocationConstraint"
        ) or "us-east-1"
        inspection_error = False
        try:
            tag_set = client.get_bucket_tagging(Bucket=bucket_name).get("TagSet", [])
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") == "NoSuchTagSet":
                tag_set = []
            else:
                tag_set = []
                inspection_error = True
        try:
            object_sample = client.list_objects_v2(
                Bucket=bucket_name,
                MaxKeys=1,
            )
            current_object_count_sample = int(object_sample.get("KeyCount", 0))
            current_objects_empty: bool | None = current_object_count_sample == 0
        except ClientError:
            current_object_count_sample = 0
            current_objects_empty = None
            inspection_error = True
        try:
            lifecycle_rules = client.get_bucket_lifecycle_configuration(
                Bucket=bucket_name
            ).get("Rules", [])
        except ClientError as exc:
            if exc.response.get("Error", {}).get("Code") in {
                "NoSuchLifecycleConfiguration",
                "NoSuchConfiguration",
            }:
                lifecycle_rules = []
            else:
                lifecycle_rules = []
                inspection_error = True
        try:
            intelligent_tiering = client.list_bucket_intelligent_tiering_configurations(
                Bucket=bucket_name
            ).get("IntelligentTieringConfigurationList", [])
        except ClientError:
            intelligent_tiering = []
            inspection_error = True
        try:
            multipart = client.list_multipart_uploads(
                Bucket=bucket_name,
                MaxUploads=1,
            )
            incomplete_multipart_uploads = len(multipart.get("Uploads", []))
        except ClientError:
            incomplete_multipart_uploads = None
            inspection_error = True
        try:
            versions = client.list_object_versions(Bucket=bucket_name, MaxKeys=1)
            has_noncurrent_versions = bool(
                versions.get("Versions") or versions.get("DeleteMarkers")
            )
        except ClientError:
            has_noncurrent_versions = None
            inspection_error = True
        resources.append(
            {
                "provider": "aws",
                "type": "s3_bucket",
                "name": bucket_name,
                "id": bucket_name,
                "location": location,
                "sku": "s3",
                "tags": _tags(tag_set),
                "protected": bucket_name.lower().startswith(protected_prefixes),
                "current_objects_empty": current_objects_empty,
                "current_object_count_sample": current_object_count_sample,
                "lifecycle_rule_count": len(lifecycle_rules),
                "intelligent_tiering_configuration_count": len(intelligent_tiering),
                "incomplete_multipart_uploads_sample": incomplete_multipart_uploads,
                "has_noncurrent_versions": has_noncurrent_versions,
                "inspection_complete": not inspection_error,
            }
        )


def _append_ebs_snapshots(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("ec2", region_name=region)
    for page in client.get_paginator("describe_snapshots").paginate(OwnerIds=["self"]):
        for snapshot in page.get("Snapshots", []):
            tags = _tags(snapshot.get("Tags"))
            resources.append(
                {
                    "provider": "aws",
                    "type": "ebs_snapshot",
                    "name": _name(tags, snapshot["SnapshotId"]),
                    "id": snapshot["SnapshotId"],
                    "location": region,
                    "region": region,
                    "state": snapshot.get("State"),
                    "size_gib": snapshot.get("VolumeSize"),
                    "source_volume_id": snapshot.get("VolumeId"),
                    "created_at": _iso(snapshot.get("StartTime")),
                    "encrypted": snapshot.get("Encrypted"),
                    "tags": tags,
                }
            )


def _append_cloudwatch_logs(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("logs", region_name=region)
    for page in client.get_paginator("describe_log_groups").paginate():
        for group in page.get("logGroups", []):
            created_ms = group.get("creationTime")
            resources.append(
                {
                    "provider": "aws",
                    "type": "cloudwatch_log_group",
                    "name": group.get("logGroupName"),
                    "id": group.get("logGroupArn") or group.get("arn"),
                    "location": region,
                    "region": region,
                    "retention_days": group.get("retentionInDays"),
                    "stored_bytes": group.get("storedBytes", 0),
                    "created_at": (
                        datetime.fromtimestamp(
                            float(created_ms) / 1000,
                            tz=timezone.utc,
                        ).isoformat()
                        if created_ms
                        else None
                    ),
                    "tags": {},
                }
            )


def _append_ecr(
    session: boto3.Session, resources: list[dict[str, Any]], region: str
) -> None:
    client = session.client("ecr", region_name=region)
    for page in client.get_paginator("describe_repositories").paginate():
        for repository in page.get("repositories", []):
            repository_name = repository.get("repositoryName")
            images: list[dict[str, Any]] = []
            for image_page in client.get_paginator("describe_images").paginate(
                repositoryName=repository_name
            ):
                images.extend(image_page.get("imageDetails", []))
            try:
                client.get_lifecycle_policy(repositoryName=repository_name)
                lifecycle_policy_present = True
            except ClientError as exc:
                if exc.response.get("Error", {}).get("Code") == "LifecyclePolicyNotFoundException":
                    lifecycle_policy_present = False
                else:
                    raise
            pushed_dates = [
                image.get("imagePushedAt")
                for image in images
                if image.get("imagePushedAt")
            ]
            untagged = sum(
                1 for image in images if not image.get("imageTags")
            )
            resources.append(
                {
                    "provider": "aws",
                    "type": "ecr_repository",
                    "name": repository_name,
                    "id": repository.get("repositoryArn"),
                    "location": region,
                    "region": region,
                    "created_at": _iso(repository.get("createdAt")),
                    "image_count": len(images),
                    "untagged_image_count": untagged,
                    "oldest_image_at": _iso(min(pushed_dates)) if pushed_dates else None,
                    "latest_image_at": _iso(max(pushed_dates)) if pushed_dates else None,
                    "total_image_bytes": sum(
                        int(image.get("imageSizeInBytes") or 0) for image in images
                    ),
                    "images_older_than_90_days": sum(
                        1
                        for pushed in pushed_dates
                        if (datetime.now(timezone.utc) - pushed).days >= 90
                    ),
                    "lifecycle_policy_present": lifecycle_policy_present,
                    "tags": {},
                }
            )


REGIONAL_SCANNERS: list[
    tuple[str, Callable[[boto3.Session, list[dict[str, Any]], str], None]]
] = [
    ("EC2 instances", _append_ec2_instances),
    ("Auto Scaling", _append_auto_scaling_groups),
    ("EBS volumes", _append_ebs_volumes),
    ("Elastic IPs", _append_elastic_ips),
    ("NAT gateways", _append_nat_gateways),
    ("RDS", _append_rds),
    ("Elastic Load Balancing", _append_load_balancers),
    ("Lambda", _append_lambda),
    ("ECS", _append_ecs),
    ("EKS", _append_eks),
    ("MSK", _append_msk),
    ("AWS Transfer Family", _append_transfer_family),
    ("EBS snapshots", _append_ebs_snapshots),
    ("CloudWatch Logs", _append_cloudwatch_logs),
    ("ECR", _append_ecr),
    ("VPC endpoints", _append_vpc_endpoints),
    ("CloudWatch alarms", _append_cloudwatch_alarms),
]

AUDIT_SERVICES = [
    "EC2",
    "Auto Scaling",
    "EBS",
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
    "S3",
    "EBS snapshots",
    "CloudWatch Logs",
    "ECR",
    "Cost Explorer",
    "Savings Plans",
    "RDS Reservations",
    "Compute Optimizer",
    "Cost Anomalies",
    "CloudWatch",
    "Cross-AZ transfer",
    "VPC endpoints",
    "CloudWatch alarms",
]


def collect_utilization_metrics(
    session: boto3.Session,
    resources: list[dict[str, Any]],
    region: str,
) -> None:
    """Attach batched 14-day CloudWatch evidence to supported resources."""
    metric_specs: list[tuple[dict[str, Any], str, str, str, str, str]] = []
    dimension_values: dict[int, str] = {}
    for resource in resources:
        resource_type = resource.get("type")
        resource_id = str(resource.get("id") or "")
        if resource_type == "ec2_instance":
            metric_specs.extend(
                [
                    (resource, "CPUUtilizationAverage", "AWS/EC2", "CPUUtilization", "InstanceId", "Average"),
                    (resource, "CPUUtilizationP95", "AWS/EC2", "CPUUtilization", "InstanceId", "p95"),
                    (resource, "CPUUtilizationMaximum", "AWS/EC2", "CPUUtilization", "InstanceId", "Maximum"),
                    (resource, "CPUCreditBalanceMinimum", "AWS/EC2", "CPUCreditBalance", "InstanceId", "Minimum"),
                    (resource, "CPUSurplusCreditsCharged", "AWS/EC2", "CPUSurplusCreditsCharged", "InstanceId", "Sum"),
                    (resource, "NetworkIn", "AWS/EC2", "NetworkIn", "InstanceId", "Sum"),
                    (resource, "NetworkOut", "AWS/EC2", "NetworkOut", "InstanceId", "Sum"),
                    (resource, "MemoryUtilizationAverage", "CWAgent", "mem_used_percent", "InstanceId", "Average"),
                ]
            )
        elif resource_type == "auto_scaling_group":
            resource_id = str(resource.get("name") or "")
            metric_specs.extend(
                [
                    (resource, "GroupDesiredCapacityAverage", "AWS/AutoScaling", "GroupDesiredCapacity", "AutoScalingGroupName", "Average"),
                    (resource, "GroupInServiceInstancesAverage", "AWS/AutoScaling", "GroupInServiceInstances", "AutoScalingGroupName", "Average"),
                    (resource, "GroupTotalInstancesMaximum", "AWS/AutoScaling", "GroupTotalInstances", "AutoScalingGroupName", "Maximum"),
                ]
            )
        elif resource_type == "ebs_volume":
            metric_specs.extend(
                [
                    (resource, "VolumeReadOps", "AWS/EBS", "VolumeReadOps", "VolumeId", "Sum"),
                    (resource, "VolumeWriteOps", "AWS/EBS", "VolumeWriteOps", "VolumeId", "Sum"),
                ]
            )
        elif resource_type == "nat_gateway":
            metric_specs.extend(
                [
                    (resource, "BytesInFromSource", "AWS/NATGateway", "BytesInFromSource", "NatGatewayId", "Sum"),
                    (resource, "BytesOutToDestination", "AWS/NATGateway", "BytesOutToDestination", "NatGatewayId", "Sum"),
                ]
            )
        elif resource_type == "rds_instance":
            resource_id = str(resource.get("name") or "")
            metric_specs.extend(
                [
                    (resource, "CPUUtilizationAverage", "AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", "Average"),
                    (resource, "DatabaseConnectionsMaximum", "AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", "Maximum"),
                    (resource, "FreeableMemoryAverage", "AWS/RDS", "FreeableMemory", "DBInstanceIdentifier", "Average"),
                    (resource, "ReadReplicaLagMaximum", "AWS/RDS", "ReplicaLag", "DBInstanceIdentifier", "Maximum"),
                ]
            )
        elif resource_type == "lambda_function":
            resource_id = str(resource.get("name") or "")
            metric_specs.extend(
                [
                    (resource, "Invocations", "AWS/Lambda", "Invocations", "FunctionName", "Sum"),
                    (resource, "DurationAverage", "AWS/Lambda", "Duration", "FunctionName", "Average"),
                    (resource, "ConcurrentExecutionsMaximum", "AWS/Lambda", "ConcurrentExecutions", "FunctionName", "Maximum"),
                    (resource, "Errors", "AWS/Lambda", "Errors", "FunctionName", "Sum"),
                    (resource, "Throttles", "AWS/Lambda", "Throttles", "FunctionName", "Sum"),
                ]
            )
        elif resource_type == "load_balancer" and resource.get("sku") == "application":
            resource_id = resource_id.split(":loadbalancer/", 1)[-1]
            metric_specs.append(
                (resource, "RequestCount", "AWS/ApplicationELB", "RequestCount", "LoadBalancer", "Sum")
            )
        elif resource_type == "transfer_server":
            metric_specs.extend(
                [
                    (resource, "BytesIn", "AWS/Transfer", "BytesIn", "ServerId", "Sum"),
                    (resource, "BytesOut", "AWS/Transfer", "BytesOut", "ServerId", "Sum"),
                ]
            )
        else:
            continue
        dimension_values[id(resource)] = resource_id

    client = session.client("cloudwatch", region_name=region)
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=14)
    for offset in range(0, len(metric_specs), 400):
        chunk = metric_specs[offset : offset + 400]
        query_map: dict[str, tuple[dict[str, Any], str, str]] = {}
        queries: list[dict[str, Any]] = []
        for index, (resource, key, namespace, metric_name, dimension, stat) in enumerate(chunk):
            query_id = f"m{offset + index}"
            query_map[query_id] = (resource, key, stat)
            queries.append(
                {
                    "Id": query_id,
                    "MetricStat": {
                        "Metric": {
                            "Namespace": namespace,
                            "MetricName": metric_name,
                            "Dimensions": [
                                {
                                    "Name": dimension,
                                    "Value": dimension_values[id(resource)],
                                }
                            ],
                        },
                        "Period": 86400,
                        "Stat": stat,
                    },
                    "ReturnData": True,
                }
            )

        values_by_query: dict[str, list[float]] = {query_id: [] for query_id in query_map}
        next_token: str | None = None
        while True:
            kwargs: dict[str, Any] = {
                "MetricDataQueries": queries,
                "StartTime": start,
                "EndTime": end,
                "ScanBy": "TimestampDescending",
            }
            if next_token:
                kwargs["NextToken"] = next_token
            response = client.get_metric_data(**kwargs)
            for result in response.get("MetricDataResults", []):
                values_by_query.setdefault(str(result.get("Id")), []).extend(
                    float(value) for value in result.get("Values", [])
                )
            next_token = response.get("NextToken")
            if not next_token:
                break

        for query_id, values in values_by_query.items():
            resource, key, stat = query_map[query_id]
            if stat == "Sum":
                value = sum(values)
            elif stat == "Maximum":
                value = max(values) if values else 0.0
            elif stat == "Minimum":
                value = min(values) if values else 0.0
            else:
                value = sum(values) / len(values) if values else 0.0
            resource.setdefault("metrics_14d", {})[key] = {
                "value": round(value, 4),
                "stat": stat.lower(),
                "datapoints": len(values),
                "window_days": 14,
            }


def collect_advanced_finops_metrics(
    session: boto3.Session,
    resources: list[dict[str, Any]],
    region: str,
) -> None:
    """Attach optional EKS, MSK, and S3 telemetry when CloudWatch publishes it."""
    client = session.client("cloudwatch", region_name=region)
    end = datetime.now(timezone.utc)
    start = end - timedelta(days=14)

    for resource in resources:
        resource_type = resource.get("type")
        metric_definitions: list[tuple[str, str, str, list[dict[str, str]]]] = []
        if resource_type == "ec2_instance":
            tags = resource.get("tags") if isinstance(resource.get("tags"), dict) else {}
            schedule = str(tags.get("cloudcost:business-hours-utc") or "")
            try:
                start_hour, end_hour = (
                    int(value) for value in schedule.split("-", 1)
                )
            except (TypeError, ValueError):
                continue
            if not (0 <= start_hour < end_hour <= 24):
                continue
            response = client.get_metric_statistics(
                Namespace="AWS/EC2",
                MetricName="CPUUtilization",
                Dimensions=[
                    {"Name": "InstanceId", "Value": str(resource.get("id") or "")}
                ],
                StartTime=start,
                EndTime=end,
                Period=3600,
                Statistics=["Average"],
            )
            business: list[float] = []
            off_hours: list[float] = []
            for point in response.get("Datapoints", []):
                timestamp = point.get("Timestamp")
                value = point.get("Average")
                if not isinstance(timestamp, datetime) or value is None:
                    continue
                target = (
                    business
                    if timestamp.weekday() < 5
                    and start_hour <= timestamp.hour < end_hour
                    else off_hours
                )
                target.append(float(value))
            resource["business_hours_profile_14d"] = {
                "timezone": "UTC",
                "configured_hours": schedule,
                "business_datapoints": len(business),
                "off_hours_datapoints": len(off_hours),
                "business_cpu_average": (
                    round(sum(business) / len(business), 2) if business else None
                ),
                "off_hours_cpu_average": (
                    round(sum(off_hours) / len(off_hours), 2) if off_hours else None
                ),
            }
            continue
        if resource_type == "eks_cluster":
            cluster_name = str(resource.get("name") or "")
            dimensions = [{"Name": "ClusterName", "Value": cluster_name}]
            metric_definitions = [
                ("pod_cpu_reserved_capacity", "ContainerInsights", "Average", dimensions),
                ("pod_cpu_utilization", "ContainerInsights", "Average", dimensions),
                ("pod_memory_reserved_capacity", "ContainerInsights", "Average", dimensions),
                ("pod_memory_utilization", "ContainerInsights", "Average", dimensions),
                ("node_cpu_utilization", "ContainerInsights", "Average", dimensions),
                ("node_memory_utilization", "ContainerInsights", "Average", dimensions),
            ]
        elif resource_type == "msk_cluster":
            cluster_name = str(resource.get("name") or "")
            for broker_id in resource.get("broker_ids") or []:
                dimensions = [
                    {"Name": "Cluster Name", "Value": cluster_name},
                    {"Name": "Broker ID", "Value": str(broker_id)},
                ]
                metric_definitions.extend(
                    [
                        (f"broker_{broker_id}_cpu_idle", "AWS/Kafka", "Average", dimensions),
                        (f"broker_{broker_id}_disk_used", "AWS/Kafka", "Average", dimensions),
                        (f"broker_{broker_id}_bytes_in", "AWS/Kafka", "Average", dimensions),
                        (f"broker_{broker_id}_bytes_out", "AWS/Kafka", "Average", dimensions),
                    ]
                )
        elif resource_type == "s3_bucket":
            bucket_region = str(
                resource.get("region") or resource.get("location") or "us-east-1"
            )
            if bucket_region != region:
                continue
            bucket_name = str(resource.get("name") or "")
            for storage_type in (
                "StandardStorage",
                "StandardIAStorage",
                "OneZoneIAStorage",
                "IntelligentTieringFAStorage",
                "GlacierStorage",
                "DeepArchiveStorage",
            ):
                metric_definitions.append(
                    (
                        f"bucket_size_{storage_type}",
                        "AWS/S3",
                        "Average",
                        [
                            {"Name": "BucketName", "Value": bucket_name},
                            {"Name": "StorageType", "Value": storage_type},
                        ],
                    )
                )
        if not metric_definitions:
            continue

        queries = []
        key_by_id: dict[str, str] = {}
        for index, (key, namespace, stat, dimensions) in enumerate(metric_definitions):
            metric_name = (
                key.split(f"broker_{resource.get('broker_ids', [''])[0]}_", 1)[-1]
                if resource_type == "msk_cluster"
                else key
            )
            msk_names = {
                "cpu_idle": "CpuIdle",
                "disk_used": "KafkaDataLogsDiskUsed",
                "bytes_in": "BytesInPerSec",
                "bytes_out": "BytesOutPerSec",
            }
            if resource_type == "msk_cluster":
                metric_name = next(
                    (value for suffix, value in msk_names.items() if key.endswith(suffix)),
                    key,
                )
            elif resource_type == "s3_bucket":
                metric_name = "BucketSizeBytes"
            query_id = f"a{index}"
            key_by_id[query_id] = key
            queries.append(
                {
                    "Id": query_id,
                    "MetricStat": {
                        "Metric": {
                            "Namespace": namespace,
                            "MetricName": metric_name,
                            "Dimensions": dimensions,
                        },
                        "Period": 86400,
                        "Stat": stat,
                    },
                    "ReturnData": True,
                }
            )
        response = client.get_metric_data(
            MetricDataQueries=queries,
            StartTime=start,
            EndTime=end,
        )
        metrics: dict[str, dict[str, Any]] = {}
        for result in response.get("MetricDataResults", []):
            values = [float(value) for value in result.get("Values", [])]
            metrics[key_by_id.get(str(result.get("Id")), str(result.get("Id")))] = {
                "value": round(sum(values) / len(values), 4) if values else 0,
                "datapoints": len(values),
                "window_days": 14,
            }
        resource["advanced_metrics_14d"] = metrics



def make_scan_error(service: str, region: str, exc: Exception) -> dict[str, str]:
    return {
        "service": service,
        "region": region,
        "message": str(_translate_error(exc)),
    }


def scan_global_resources(
    session: boto3.Session,
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Scan account-wide resource services once, outside the region loop."""
    resources: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    try:
        _append_s3(session, resources)
    except (BotoCoreError, ClientError) as exc:
        errors.append(make_scan_error("S3", "global", exc))
    return resources, errors


def scan_region(
    session: boto3.Session, region: str
) -> tuple[list[dict[str, Any]], list[dict[str, str]]]:
    """Scan regional services independently and retain partial results."""
    resources: list[dict[str, Any]] = []
    errors: list[dict[str, str]] = []
    for service, scanner in REGIONAL_SCANNERS:
        try:
            scanner(session, resources, region)
        except (BotoCoreError, ClientError) as exc:
            errors.append(make_scan_error(service, region, exc))
    return resources, errors
