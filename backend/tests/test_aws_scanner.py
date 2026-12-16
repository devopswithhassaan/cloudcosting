import unittest

from aws_scanner import get_cost_summary


class _CostExplorer:
    def get_cost_and_usage(self, **_kwargs):
        return {
            "ResultsByTime": [
                {
                    "TimePeriod": {"Start": "2026-07-01"},
                    "Groups": [
                        {
                            "Keys": ["Amazon EC2", "us-east-1"],
                            "Metrics": {
                                "UnblendedCost": {"Amount": "10", "Unit": "USD"}
                            },
                        },
                        {
                            "Keys": ["Amazon EC2", "eu-west-1"],
                            "Metrics": {
                                "UnblendedCost": {"Amount": "20", "Unit": "USD"}
                            },
                        },
                        {
                            "Keys": ["Amazon S3", "us-east-1"],
                            "Metrics": {
                                "UnblendedCost": {"Amount": "5", "Unit": "USD"}
                            },
                        },
                    ],
                }
            ]
        }


class _Session:
    def client(self, service, region_name=None):
        self.service = service
        self.region_name = region_name
        return _CostExplorer()


class CostSummaryTests(unittest.TestCase):
    def test_selected_region_service_totals_are_not_account_totals(self):
        summary = get_cost_summary(_Session(), "us-east-1")

        self.assertEqual(summary["total_cost_30d"], "35.00")
        self.assertEqual(summary["selected_region_cost_30d"], "15.00")
        self.assertEqual(
            summary["selected_region_by_service"],
            [
                {"service": "Amazon EC2", "cost": "10.00"},
                {"service": "Amazon S3", "cost": "5.00"},
            ],
        )


if __name__ == "__main__":
    unittest.main()
