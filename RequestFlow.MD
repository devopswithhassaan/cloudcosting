# CloudCost Analyzer Request Flows

## Authentication

```text
1. React posts email + password to POST /api/auth/signup or /api/auth/login.
2. FastAPI hashes (signup) or verifies (login) the password with scrypt against
   the `users` table in PostgreSQL (Amazon RDS).
3. Signup creates the user and a pending AWS connection (with a fresh External
   ID) in one transaction.
4. FastAPI returns an HS256 JWT signed with JWT_SECRET (default 12h expiry).
5. React stores the token in localStorage and sends it as a Bearer token on
   every API call and as a WebSocket subprotocol for progress updates.
6. FastAPI verifies signature, issuer, and expiry on every request. There is
   no refresh token; users sign in again after expiry.
```

## AWS connection

```text
1. React requests the authenticated customer's connection metadata.
2. FastAPI builds a URL-encoded AWS Quick Create link containing:
   - public S3 template URL
   - customer External ID
   - CloudCost backend role ARN
3. Customer creates CloudCostReadOnlyRole in AWS.
4. Customer copies RoleArn from the stack Outputs tab.
5. React validates the ARN shape before sending it.
6. FastAPI obtains a CloudCostBackendRole session.
7. FastAPI assumes the customer role using the stored External ID.
8. STS GetCallerIdentity confirms the customer account.
9. FastAPI runs isolated, non-billable capability probes. Cost Explorer is not
   called during verification.
10. PostgreSQL saves role/account, observed permissions, template version, and
    marks the connection connected.
11. React redirects to the dashboard.
```

## AWS permission update

```text
1. A connected v1 customer sees a non-blocking update notice.
2. React opens the customer's CloudFormation stack list in a new tab.
3. The customer updates the existing stack using the immutable recommended URL
   and retains the existing RoleName, backend principal, and External ID.
4. React calls POST /api/aws-connections/verify-upgrade.
5. FastAPI re-assumes the stored role and confirms the saved AWS account ID.
6. FastAPI probes inventory, CloudWatch, and public Pricing independently.
7. PostgreSQL records the observed permissions version from server-side probes.
8. If the optional update is incomplete, the existing v1 scan remains usable.
```

## Cost audit

```text
1. User starts an audit and React creates an analysis UUID.
2. React opens the authenticated progress WebSocket.
3. React posts the analysis UUID to FastAPI.
4. FastAPI assumes the customer role again.
5. Cost Explorer is called for 30-day spend grouped by service and Region. The
   backend derives both account-wide and selected-region service totals from
   that same response, then
   once more for selected-region cross-AZ usage-type charges.
6. With current permissions, AWS's one-year Compute Savings Plans purchase
   recommendation is retrieved once. If RDS is present, its one-year
   reservation recommendation is also retrieved.
7. S3 is scanned once because it is account-wide, including a one-object
   emptiness check per bucket.
8. FastAPI validates the selected enabled region and scans that one region,
   including Auto Scaling, VPC endpoints, CloudWatch alarms/custom metrics,
   EKS version lifecycle, MSK, and AWS Transfer Family.
9. Each regional service scanner is isolated; failures are accumulated.
10. AWS Compute Optimizer is queried for EC2, EBS, Lambda, and RDS rightsizing
    recommendations. Enrollment, enhanced metrics, resource evaluation, and
    lookback completeness are retained so an empty response is never mistaken
    for a clean result.
11. FastAPI collects batched 14-day CloudWatch evidence plus optional EKS
    Container Insights, MSK broker, S3 storage-class, and explicitly tagged
    business-hours telemetry. It then runs deterministic cost rules against
    inventory state, age, measured utilization, and measured spend. EC2
    rightsizing runs independently using CPU average/p95/maximum, network,
    burst credits, and optional CloudWatch Agent memory.
12. FastAPI sends normalized resources, Cost Explorer spend, utilization data,
    and rule findings to OpenRouter for a structured AWS cost analysis.
13. Rule findings are always retained. Additional AI findings are accepted only
    when they contain supporting AWS evidence and usable confidence.
14. FastAPI stores the report, cost summary, and scan errors in PostgreSQL.
15. React displays an optimization-first report. Regional spend and findings
    remain in the main decision flow; account-wide commitment inputs appear in
    a separate Organization-wide Opportunities section.

The WebSocket presents exactly these five normal user-facing stages:

```text
Fetching AWS regions...
Scanning resources in <region>...
Analyzing costs with AI...
Storing results...
Analysis complete
```

Failures add an `Analysis failed: ...` terminal event.
```

The MVP does not poll CloudFormation, accept callbacks, automatically execute
fix commands, or poll Cost Explorer in the background.
