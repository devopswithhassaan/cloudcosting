from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from cost_detector import (
    aggregate_confirmed_savings,
    detect_confirmed_issues,
    quantify_confirmed_savings,
)


class CostDetectorTests(unittest.TestCase):
    def test_confirms_only_unattached_ebs_volume(self) -> None:
        findings = detect_confirmed_issues(
            [
                {"type": "ebs_volume", "id": "vol-attached", "state": "in-use", "attachments": 1},
                {"type": "ebs_volume", "id": "vol-unused", "state": "available", "attachments": 0, "size_gib": 20},
            ]
        )
        self.assertEqual([item["resource_name"] for item in findings], ["vol-unused"])

    def test_confirms_only_unassociated_elastic_ip(self) -> None:
        findings = detect_confirmed_issues(
            [
                {"type": "elastic_ip", "id": "eip-associated", "associated": True},
                {"type": "elastic_ip", "id": "eip-unused", "associated": False},
            ]
        )
        self.assertEqual([item["resource_name"] for item in findings], ["eip-unused"])

    def test_zero_traffic_requires_complete_metric_evidence(self) -> None:
        created_at = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        findings = detect_confirmed_issues(
            [
                {
                    "type": "nat_gateway",
                    "id": "nat-no-data",
                    "state": "available",
                    "created_at": created_at,
                    "metrics_14d": {
                        "BytesInFromSource": {"value": 0, "datapoints": 0},
                        "BytesOutToDestination": {"value": 0, "datapoints": 0},
                    },
                },
                {
                    "type": "nat_gateway",
                    "id": "nat-idle",
                    "state": "available",
                    "created_at": created_at,
                    "metrics_14d": {
                        "BytesInFromSource": {"value": 0, "datapoints": 14},
                        "BytesOutToDestination": {"value": 0, "datapoints": 14},
                    },
                },
            ]
        )
        self.assertEqual([item["resource_name"] for item in findings], ["nat-idle"])

    def test_protected_resources_are_never_findings(self) -> None:
        findings = detect_confirmed_issues(
            [{"type": "ebs_volume", "id": "vol-protected", "state": "available", "attachments": 0, "protected": True}]
        )
        self.assertEqual(findings, [])

    def test_attached_ebs_with_complete_zero_io_is_a_review(self) -> None:
        created_at = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        findings = detect_confirmed_issues(
            [
                {
                    "type": "ebs_volume",
                    "id": "vol-idle",
                    "state": "in-use",
                    "attachments": 1,
                    "created_at": created_at,
                    "metrics_14d": {
                        "VolumeReadOps": {"value": 0, "datapoints": 14},
                        "VolumeWriteOps": {"value": 0, "datapoints": 14},
                    },
                }
            ]
        )
        self.assertEqual(findings[0]["resource_name"], "vol-idle")
        self.assertEqual(findings[0]["confidence"], "medium")

    def test_empty_s3_bucket_is_reported_without_fabricated_savings(self) -> None:
        findings = detect_confirmed_issues(
            [
                {
                    "type": "s3_bucket",
                    "id": "empty-bucket",
                    "current_objects_empty": True,
                    "inspection_complete": True,
                }
            ]
        )
        self.assertEqual(findings[0]["resource_name"], "empty-bucket")
        self.assertIn("No current-object", findings[0]["estimated_savings"])

    def test_aws_savings_plan_recommendation_retains_aws_amount(self) -> None:
        findings = detect_confirmed_issues(
            [],
            {
                "savings_plan_recommendation": {
                    "available": True,
                    "currency": "USD",
                    "estimated_monthly_savings": "125.50",
                    "estimated_savings_percentage": "18.2",
                    "hourly_commitment": "1.25",
                }
            },
        )
        self.assertEqual(findings[0]["estimated_monthly_savings"], "125.50")
        self.assertEqual(findings[0]["estimated_annual_savings"], "1506.00")

    def test_eks_extended_support_has_published_incremental_cost(self) -> None:
        findings = detect_confirmed_issues(
            [
                {
                    "type": "eks_cluster",
                    "id": "arn:aws:eks:ap-southeast-1:123456789012:cluster/old",
                    "name": "old",
                    "region": "ap-southeast-1",
                    "version": "1.30",
                    "version_status": "EXTENDED_SUPPORT",
                }
            ]
        )
        self.assertEqual(findings[0]["estimated_monthly_savings"], "365.00")
        self.assertEqual(findings[0]["estimated_annual_savings"], "4380.00")

    def test_online_transfer_server_with_zero_bytes_is_reported(self) -> None:
        findings = detect_confirmed_issues(
            [
                {
                    "type": "transfer_server",
                    "id": "s-1234567890abcdef0",
                    "state": "ONLINE",
                    "region": "ap-southeast-1",
                    "metrics_14d": {
                        "BytesIn": {"value": 0, "datapoints": 14},
                        "BytesOut": {"value": 0, "datapoints": 14},
                    },
                }
            ]
        )
        self.assertEqual(findings[0]["resource_type"], "transfer_server")

    def test_compute_optimizer_recommendation_keeps_aws_savings(self) -> None:
        findings = detect_confirmed_issues(
            [],
            {
                "rightsizing_recommendations": [
                    {
                        "service": "EC2",
                        "resource_name": "i-123",
                        "finding": "Overprovisioned",
                        "current_configuration": "m5.large",
                        "recommended_configuration": "m7g.medium",
                        "performance_risk": 1,
                        "lookback_days": 14,
                        "estimated_monthly_savings": "42.25",
                        "currency": "USD",
                    }
                ]
            },
        )
        self.assertEqual(findings[0]["estimated_monthly_savings"], "42.25")
        self.assertEqual(findings[0]["estimated_annual_savings"], "507.00")

    def test_idle_ec2_requires_cpu_and_network_evidence(self) -> None:
        created_at = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        findings = detect_confirmed_issues(
            [
                {
                    "type": "ec2_instance",
                    "id": "i-idle",
                    "name": "i-idle",
                    "state": "running",
                    "sku": "m7g.large",
                    "created_at": created_at,
                    "tags": {"Owner": "platform"},
                    "metrics_14d": {
                        "CPUUtilizationAverage": {"value": 1.5, "datapoints": 14},
                        "CPUUtilizationMaximum": {"value": 8, "datapoints": 14},
                        "NetworkIn": {"value": 1024, "datapoints": 14},
                        "NetworkOut": {"value": 2048, "datapoints": 14},
                    },
                }
            ]
        )
        self.assertEqual(findings[0]["resource_type"], "ec2_instance")

    def test_ec2_downsize_requires_complete_cpu_evidence(self) -> None:
        created_at = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        findings = detect_confirmed_issues(
            [
                {
                    "type": "ec2_instance",
                    "id": "i-rightsize",
                    "name": "i-rightsize",
                    "state": "running",
                    "sku": "m7i.xlarge",
                    "architecture": "x86_64",
                    "platform": "Linux/UNIX",
                    "created_at": created_at,
                    "tags": {"Owner": "platform"},
                    "metrics_14d": {
                        "CPUUtilizationAverage": {"value": 8, "datapoints": 14},
                        "CPUUtilizationP95": {"value": 22, "datapoints": 14},
                        "CPUUtilizationMaximum": {"value": 45, "datapoints": 14},
                        "NetworkIn": {"value": 1024, "datapoints": 14},
                        "NetworkOut": {"value": 2048, "datapoints": 14},
                    },
                }
            ]
        )
        downsize = next(
            item
            for item in findings
            if item["resource_type"] == "ec2_rightsizing_downsize"
        )
        self.assertEqual(downsize["target_instance_type"], "m7i.large")

    def test_ec2_incomplete_rightsizing_window_is_a_candidate(self) -> None:
        created_at = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        findings = detect_confirmed_issues(
            [
                {
                    "type": "ec2_instance",
                    "id": "i-young-data",
                    "name": "i-young-data",
                    "state": "running",
                    "sku": "m7i.large",
                    "architecture": "x86_64",
                    "platform": "Linux/UNIX",
                    "created_at": created_at,
                    "tags": {"Owner": "platform"},
                    "metrics_14d": {
                        "CPUUtilizationAverage": {"value": 5, "datapoints": 7},
                        "CPUUtilizationP95": {"value": 10, "datapoints": 7},
                        "CPUUtilizationMaximum": {"value": 20, "datapoints": 7},
                    },
                }
            ]
        )
        candidate = next(
            item
            for item in findings
            if item["resource_type"] == "ec2_rightsizing_downsize"
        )
        self.assertIn("(7/14", candidate["evidence"])

    def test_ec2_downsize_is_quantified_from_public_price_delta(self) -> None:
        class PricingClient:
            def get_products(self, **kwargs):
                filters = {
                    item["Field"]: item["Value"]
                    for item in kwargs.get("Filters", [])
                }
                hourly = {
                    "m7i.xlarge": "0.20",
                    "m7i.large": "0.10",
                }[filters["instanceType"]]
                return {
                    "PriceList": [
                        {
                            "terms": {
                                "OnDemand": {
                                    "term": {
                                        "priceDimensions": {
                                            "rate": {
                                                "unit": "Hrs",
                                                "pricePerUnit": {"USD": hourly},
                                            }
                                        }
                                    }
                                }
                            }
                        }
                    ]
                }

        class Session:
            def client(self, service, region_name=None):
                self.assertEqual(service, "pricing")
                return PricingClient()

            def assertEqual(self, left, right):
                if left != right:
                    raise AssertionError(f"{left} != {right}")

        findings = quantify_confirmed_savings(
            Session(),
            [
                {
                    "type": "ec2_instance",
                    "id": "i-price",
                    "name": "i-price",
                    "sku": "m7i.xlarge",
                    "platform": "Linux/UNIX",
                    "region": "us-east-1",
                }
            ],
            [
                {
                    "resource_name": "i-price",
                    "resource_type": "ec2_rightsizing_downsize",
                    "target_instance_type": "m7i.large",
                }
            ],
        )
        self.assertEqual(findings[0]["estimated_monthly_savings"], "73.00")

    def test_gp2_volume_is_an_optimization_candidate(self) -> None:
        findings = detect_confirmed_issues(
            [
                {
                    "type": "ebs_volume",
                    "id": "vol-gp2",
                    "name": "vol-gp2",
                    "state": "in-use",
                    "attachments": 1,
                    "sku": "gp2",
                    "size_gib": 100,
                    "tags": {"Owner": "platform"},
                }
            ]
        )
        self.assertEqual(findings[0]["resource_type"], "ebs_gp2_migration")

    def test_cost_anomaly_uses_daily_cost_evidence(self) -> None:
        daily = [
            {"date": f"2026-07-{day:02d}", "cost": "100.00"}
            for day in range(1, 8)
        ]
        daily.append({"date": "2026-07-08", "cost": "180.00"})
        findings = detect_confirmed_issues(
            [],
            {"currency": "USD", "by_day": daily},
        )
        self.assertEqual(findings[0]["resource_type"], "cost_anomaly")

    def test_eks_request_candidate_requires_container_insights_evidence(self) -> None:
        findings = detect_confirmed_issues(
            [
                {
                    "type": "eks_cluster",
                    "id": "arn:aws:eks:us-east-1:123456789012:cluster/platform",
                    "name": "platform",
                    "tags": {"Owner": "platform"},
                    "advanced_metrics_14d": {
                        "pod_cpu_reserved_capacity": {"value": 70, "datapoints": 14},
                        "pod_cpu_utilization": {"value": 20, "datapoints": 14},
                    },
                }
            ]
        )
        self.assertTrue(
            any(
                finding["title"] == "Review overprovisioned EKS pod CPU requests"
                for finding in findings
            )
        )

    def test_spot_candidate_requires_explicit_owner_tag(self) -> None:
        created_at = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        base = {
            "type": "ec2_instance",
            "id": "i-spot",
            "name": "i-spot",
            "state": "running",
            "sku": "m7g.large",
            "created_at": created_at,
            "tags": {"Owner": "platform"},
        }
        without_tag = detect_confirmed_issues([base])
        with_tag = detect_confirmed_issues(
            [{**base, "tags": {"Owner": "platform", "cloudcost:spot-compatible": "true"}}]
        )
        self.assertFalse(
            any(item["resource_type"] == "ec2_spot_candidate" for item in without_tag)
        )
        self.assertTrue(
            any(item["resource_type"] == "ec2_spot_candidate" for item in with_tag)
        )

    def test_governance_only_untagged_finding_is_not_returned(self) -> None:
        findings = detect_confirmed_issues(
            [{"type": "ecs_cluster", "id": "cluster-1", "name": "cluster-1", "tags": {}}]
        )
        self.assertFalse(
            any(item.get("resource_type") == "cost_governance" for item in findings)
        )

    def test_linux_x86_instance_is_a_graviton_assessment_candidate(self) -> None:
        findings = detect_confirmed_issues(
            [
                {
                    "type": "ec2_instance",
                    "id": "i-x86",
                    "name": "i-x86",
                    "state": "running",
                    "sku": "m6i.large",
                    "architecture": "x86_64",
                    "platform": "Linux/UNIX",
                    "created_at": (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),
                    "tags": {"Owner": "platform"},
                }
            ]
        )
        self.assertTrue(
            any(item.get("resource_type") == "ec2_graviton_candidate" for item in findings)
        )

    def test_unused_rds_read_replica_requires_connection_evidence(self) -> None:
        findings = detect_confirmed_issues(
            [
                {
                    "type": "rds_instance",
                    "id": "arn:rds:replica",
                    "name": "reporting-replica",
                    "state": "available",
                    "read_replica_source": "primary",
                    "created_at": (datetime.now(timezone.utc) - timedelta(days=30)).isoformat(),
                    "tags": {"Owner": "data"},
                    "metrics_14d": {
                        "DatabaseConnectionsMaximum": {"value": 0, "datapoints": 14},
                        "ReadReplicaLagMaximum": {"value": 0, "datapoints": 14},
                        "CPUUtilizationAverage": {"value": 1, "datapoints": 14},
                    },
                }
            ]
        )
        self.assertTrue(
            any(item.get("title") == "Review an unused RDS read replica" for item in findings)
        )

    def test_auto_scaling_capacity_mismatch_is_reported(self) -> None:
        findings = detect_confirmed_issues(
            [
                {
                    "type": "auto_scaling_group",
                    "id": "arn:asg:test",
                    "name": "web",
                    "desired_capacity": 2,
                    "in_service_count": 0,
                    "tags": {"Owner": "platform"},
                }
            ]
        )
        self.assertTrue(
            any(item.get("resource_type") == "auto_scaling_group" for item in findings)
        )

    def test_cross_az_candidate_uses_cost_explorer_charge(self) -> None:
        findings = detect_confirmed_issues(
            [],
            {
                "data_transfer": {
                    "available": True,
                    "region": "us-east-1",
                    "cross_az_cost_30d": "72.15",
                    "currency": "USD",
                }
            },
        )
        self.assertEqual(findings[0]["resource_type"], "cross_az_transfer")
        self.assertIn("72.15", findings[0]["estimated_savings"])

    def test_aggregate_savings_uses_only_numeric_backend_estimates(self) -> None:
        aggregate = aggregate_confirmed_savings(
            [
                {"estimated_monthly_savings": "8.50"},
                {"estimated_monthly_savings": "3.25"},
                {"estimated_savings": "Current storage charge"},
            ]
        )
        self.assertEqual(
            aggregate,
            {
                "monthly": "11.75",
                "annual": "141.00",
                "currency": "USD",
                "findings_quantified": "2",
            },
        )


if __name__ == "__main__":
    unittest.main()
