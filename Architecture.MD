# CloudCost Analyzer Architecture

This is the concise architecture view. See [README.md](README.md) for setup and
[AWS account migration runbook](docs/AWS_ACCOUNT_MIGRATION.md) for moving the
backend role to another AWS account.

```text
Customer browser
    |
    | JWT (HS256) over HTTP + authenticated WebSocket
    v
React / TypeScript SPA served by Nginx
    |
    | /api + /ws reverse proxy
    v
FastAPI
    |-- Email/password auth (scrypt hashes) + JWT issuing/verification
    |-- AWS connection lifecycle
    |-- STS role chaining
    |-- Boto3 inventory scanner
    |-- OpenRouter AI analyzer
    |-- WebSocket progress
    `-- asyncpg persistence
            |
            v
   Amazon RDS for PostgreSQL 16
   (or a local postgres container via the local-db profile)
```

## AWS trust boundary

Production:

```text
CloudCost workload
  running as CloudCostBackendRole
        |
        | sts:AssumeRole + customer External ID
        v
Customer CloudCostReadOnlyRole
        |
        v
Explicit AWS read APIs
```

Local development:

```text
Dedicated local bootstrap identity
        |
        | sts:AssumeRole
        v
CloudCostBackendRole
        |
        | sts:AssumeRole + customer External ID
        v
Customer CloudCostReadOnlyRole
```

Customer access keys are never requested or stored. Production must use an AWS
workload role. Local keys, when temporarily used, belong only to CloudCost's
operator account and should have permission only to assume the backend role.

## Docker network

All services join `app-network`:

- Nginx resolves the API as `backend:8000`.
- FastAPI connects to Amazon RDS over TLS (`DB_SSLMODE=require`), or to the
  optional local `postgres:5432` container when the `local-db` profile is used.
- Ports 5173, 8000, and 5432 bind only to the host loopback interface. They are
  not directly reachable from the public network.

## Data ownership

- `users`: email + scrypt password hash.
- `aws_connections`: customer role ARN, AWS account ID, External ID, status,
  immutable template/observed permission versions, verified capability state,
  and verification timestamps.
- `analyses`: structured AI reports and audit metadata.
- `analysis_jobs`: one-active-scan-per-user reservations.
- `feedback`: optional user feedback.
- `postgres_data`: Docker named volume (local-db profile only).

## MVP scaling boundaries

- WebSocket state is process-local.
- Analyses run synchronously in an API worker.
- Schema setup runs at application startup.
- Each audit scans one region explicitly selected by the user. Every enabled region is selectable. Per-service failures
  are retained as partial-result metadata.
- CloudWatch utilization is collected in batched 14-day queries. A deterministic
  rule engine guarantees strict state-based findings, while OpenRouter analyzes
  inventory, spend, and utilization for additional evidence-backed opportunities.
  Rule findings cannot be removed by the model.
- No background connection health checker or durable job queue exists yet.
- Permission-template upgrades are customer-approved and backward compatible.
  Existing roles remain usable. v4 adds EKS node groups, snapshots, richer S3
  evidence, CloudWatch Logs, ECR, Lambda provisioned-concurrency reads, EKS
  Container Insights, MSK broker telemetry, S3 storage-class metrics, and
  cross-AZ billing evidence on top of v3's lifecycle, commitment, and Compute
  Optimizer capabilities. The current policy also includes explicit read-only
  Auto Scaling inventory for capacity analysis. The
  backend records capabilities only after harmless read probes through the
  assumed customer role and never trusts a browser-supplied version.
