"""Async PostgreSQL (Amazon RDS) connection management and application queries."""

from __future__ import annotations

import json
import os
import ssl
from typing import Any
from uuid import UUID

import asyncpg
from dotenv import load_dotenv


load_dotenv()

_pool: asyncpg.Pool | None = None


class DuplicateUserError(ValueError):
    """Raised when an email address is already registered."""


class DuplicateAWSAccountError(ValueError):
    """Raised when an AWS account is already connected to another customer."""


class AnalysisAlreadyRunningError(ValueError):
    """Raised when a user already has a reserved or running analysis."""


def _database_url() -> str:
    """Build the connection string.

    Use DATABASE_URL directly, or let it be assembled from DB_HOST/DB_PORT/
    DB_NAME/DB_USER/DB_PASSWORD (handy when the RDS password comes from
    Secrets Manager or a Kubernetes Secret).
    """
    url = os.getenv("DATABASE_URL", "").strip()
    if url:
        return url
    host = os.getenv("DB_HOST", "").strip()
    if not host:
        raise RuntimeError(
            "Database is not configured. Set DATABASE_URL or DB_HOST/DB_USER/"
            "DB_PASSWORD/DB_NAME (see .env.example)."
        )
    from urllib.parse import quote

    user = quote(os.getenv("DB_USER", "postgres"), safe="")
    password = quote(os.getenv("DB_PASSWORD", ""), safe="")
    port = os.getenv("DB_PORT", "5432")
    name = os.getenv("DB_NAME", "cost_analyzer")
    return f"postgresql://{user}:{password}@{host}:{port}/{name}"


def _ssl_context() -> ssl.SSLContext | str | bool | None:
    """TLS settings for Amazon RDS.

    DB_SSLMODE: disable (local Docker Postgres), require (encrypt, default for
    RDS), or verify-full (encrypt and verify against DB_SSLROOTCERT, e.g. the
    RDS global-bundle.pem).
    """
    mode = os.getenv("DB_SSLMODE", "disable").strip().lower()
    if mode in {"", "disable"}:
        return None
    if mode == "verify-full":
        root_cert = os.getenv("DB_SSLROOTCERT", "").strip()
        context = ssl.create_default_context(cafile=root_cert or None)
        return context
    return mode  # asyncpg accepts libpq-style strings such as "require".


async def connect() -> None:
    """Create the shared pool and initialize the application tables."""
    global _pool
    _pool = await asyncpg.create_pool(
        _database_url(), min_size=1, max_size=10, ssl=_ssl_context()
    )
    await create_tables()


async def disconnect() -> None:
    """Close the shared connection pool."""
    global _pool
    if _pool is not None:
        await _pool.close()
        _pool = None


def _get_pool() -> asyncpg.Pool:
    if _pool is None:
        raise RuntimeError("Database connection pool is not initialized.")
    return _pool


async def create_tables() -> None:
    """Create application tables when they do not exist (idempotent)."""
    async with _get_pool().acquire() as connection:
        await connection.execute(
            """
            CREATE TABLE IF NOT EXISTS users (
                id BIGSERIAL PRIMARY KEY,
                email TEXT UNIQUE NOT NULL,
                password_hash TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            DO $$
            BEGIN
                CREATE TYPE aws_connection_status AS ENUM (
                    'pending', 'connected', 'disconnected', 'error'
                );
            EXCEPTION
                WHEN duplicate_object THEN NULL;
            END $$;

            CREATE TABLE IF NOT EXISTS aws_connections (
                id BIGSERIAL PRIMARY KEY,
                customer_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                aws_account_id VARCHAR(12),
                role_arn TEXT,
                external_id TEXT NOT NULL,
                status aws_connection_status NOT NULL DEFAULT 'pending',
                last_verified_at TIMESTAMPTZ,
                template_version TEXT NOT NULL DEFAULT 'v4'
                    CHECK (template_version ~ '^v[0-9]+$'),
                permissions_version TEXT NOT NULL DEFAULT 'v4'
                    CHECK (permissions_version ~ '^v[0-9]+$'),
                capabilities JSONB NOT NULL DEFAULT '{}'::jsonb,
                last_permission_check_at TIMESTAMPTZ,
                upgrade_available BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                CONSTRAINT aws_connections_account_id_unique UNIQUE (aws_account_id),
                CONSTRAINT aws_connections_external_id_unique UNIQUE (external_id),
                CONSTRAINT aws_connections_account_id_format CHECK (
                    aws_account_id IS NULL OR aws_account_id ~ '^[0-9]{12}$'
                ),
                CONSTRAINT aws_connections_role_arn_format CHECK (
                    role_arn IS NULL OR
                    role_arn ~ '^arn:(aws|aws-us-gov|aws-cn):iam::[0-9]{12}:role/.+$'
                )
            );

            CREATE TABLE IF NOT EXISTS analyses (
                id UUID PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                region TEXT NOT NULL,
                resources_scanned INTEGER NOT NULL DEFAULT 0,
                issues_found INTEGER NOT NULL DEFAULT 0,
                estimated_savings TEXT NOT NULL DEFAULT '',
                analysis_result JSONB NOT NULL,
                cost_summary JSONB,
                scan_errors JSONB,
                status TEXT NOT NULL,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE TABLE IF NOT EXISTS analysis_jobs (
                id UUID PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                region TEXT NOT NULL,
                status TEXT NOT NULL CHECK (
                    status IN ('reserved', 'running', 'completed', 'failed')
                ),
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW(),
                started_at TIMESTAMPTZ,
                completed_at TIMESTAMPTZ
            );

            CREATE UNIQUE INDEX IF NOT EXISTS one_active_analysis_per_user
                ON analysis_jobs (user_id)
                WHERE status IN ('reserved', 'running');

            CREATE TABLE IF NOT EXISTS feedback (
                id BIGSERIAL PRIMARY KEY,
                user_id BIGINT NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                display_name TEXT NOT NULL,
                company_name TEXT,
                message TEXT NOT NULL,
                rating SMALLINT NOT NULL CHECK (rating BETWEEN 1 AND 5),
                share_publicly BOOLEAN NOT NULL DEFAULT FALSE,
                created_at TIMESTAMPTZ NOT NULL DEFAULT NOW()
            );

            CREATE INDEX IF NOT EXISTS analyses_user_created_idx
                ON analyses (user_id, created_at DESC);

            CREATE INDEX IF NOT EXISTS aws_connections_customer_idx
                ON aws_connections (customer_id, created_at DESC);

            CREATE INDEX IF NOT EXISTS feedback_public_created_idx
                ON feedback (created_at DESC)
                WHERE share_publicly = TRUE;
            """
        )


async def user_exists(user_id: int) -> bool:
    value = await _get_pool().fetchval(
        "SELECT EXISTS(SELECT 1 FROM users WHERE id = $1)", user_id
    )
    return bool(value)


async def get_user_by_id(user_id: int) -> dict[str, Any] | None:
    row = await _get_pool().fetchrow(
        """
        SELECT id, email, created_at
        FROM users
        WHERE id = $1
        """,
        user_id,
    )
    return dict(row) if row is not None else None


async def count_completed_scans(user_id: int) -> int:
    value = await _get_pool().fetchval(
        "SELECT COUNT(*) FROM analyses WHERE user_id = $1 AND status = 'completed'",
        user_id,
    )
    return int(value or 0)




async def reserve_analysis_job(
    *, user_id: int, analysis_id: UUID, region: str
) -> dict[str, Any]:
    """Atomically reserve one analysis and enforce one-at-a-time concurrency."""
    async with _get_pool().acquire() as connection:
        async with connection.transaction():
            await connection.execute(
                "SELECT pg_advisory_xact_lock($1)", user_id
            )
            await connection.execute(
                """
                UPDATE analysis_jobs
                SET status = 'failed', completed_at = NOW()
                WHERE user_id = $1
                  AND (
                    (status = 'reserved' AND created_at < NOW() - INTERVAL '15 minutes')
                    OR
                    (status = 'running' AND started_at < NOW() - INTERVAL '2 hours')
                  )
                """,
                user_id,
            )
            user = await connection.fetchrow(
                "SELECT id FROM users WHERE id = $1",
                user_id,
            )
            if user is None:
                raise ValueError("User was not found.")
            active = await connection.fetchval(
                """
                SELECT EXISTS(
                    SELECT 1 FROM analysis_jobs
                    WHERE user_id = $1 AND status IN ('reserved', 'running')
                )
                """,
                user_id,
            )
            if active:
                raise AnalysisAlreadyRunningError(
                    "An analysis is already running for this workspace."
                )
            completed = int(
                await connection.fetchval(
                    """
                    SELECT COUNT(*) FROM analyses
                    WHERE user_id = $1 AND status = 'completed'
                    """,
                    user_id,
                )
                or 0
            )
            await connection.execute(
                """
                INSERT INTO analysis_jobs (id, user_id, region, status)
                VALUES ($1, $2, $3, 'reserved')
                """,
                analysis_id,
                user_id,
                region,
            )
            return {
                "analysis_id": str(analysis_id),
                "status": "reserved",
                "completed_scans": completed,
            }


async def start_analysis_job(
    *, user_id: int, analysis_id: UUID, region: str
) -> bool:
    result = await _get_pool().execute(
        """
        UPDATE analysis_jobs
        SET status = 'running', started_at = NOW()
        WHERE id = $1 AND user_id = $2 AND region = $3 AND status = 'reserved'
        """,
        analysis_id,
        user_id,
        region,
    )
    return result == "UPDATE 1"


async def finish_analysis_job(
    *, user_id: int, analysis_id: UUID, succeeded: bool
) -> None:
    await _get_pool().execute(
        """
        UPDATE analysis_jobs
        SET status = $3, completed_at = NOW()
        WHERE id = $1 AND user_id = $2
          AND status IN ('reserved', 'running')
        """,
        analysis_id,
        user_id,
        "completed" if succeeded else "failed",
    )


async def analysis_job_belongs_to(user_id: int, analysis_id: UUID) -> bool:
    value = await _get_pool().fetchval(
        """
        SELECT EXISTS(
            SELECT 1 FROM analysis_jobs WHERE id = $1 AND user_id = $2
        )
        """,
        analysis_id,
        user_id,
    )
    return bool(value)


async def create_user(
    email: str, password_hash: str, aws_external_id: str
) -> dict[str, Any]:
    """Create a user and their initial pending AWS connection atomically."""
    try:
        async with _get_pool().acquire() as connection:
            async with connection.transaction():
                row = await connection.fetchrow(
                    """
                    INSERT INTO users (email, password_hash)
                    VALUES ($1, $2)
                    RETURNING id, email, created_at
                    """,
                    email,
                    password_hash,
                )
                await connection.execute(
                    """
                    INSERT INTO aws_connections (customer_id, external_id, status)
                    VALUES ($1, $2, 'pending')
                    """,
                    row["id"],
                    aws_external_id,
                )
    except asyncpg.UniqueViolationError as exc:
        if exc.constraint_name == "users_email_key":
            raise DuplicateUserError(
                "An account with this email already exists."
            ) from exc
        raise RuntimeError("Could not allocate a unique AWS connection ID.") from exc
    return dict(row)


async def get_user_by_email(email: str) -> dict[str, Any] | None:
    row = await _get_pool().fetchrow(
        """
        SELECT id, email, password_hash, created_at
        FROM users
        WHERE email = $1
        """,
        email,
    )
    return dict(row) if row is not None else None


async def get_aws_connection(customer_id: int) -> dict[str, Any] | None:
    """Return the customer's active or newest pending AWS connection."""
    row = await _get_pool().fetchrow(
        """
        SELECT id, customer_id, aws_account_id, role_arn, external_id,
               status::text AS status, last_verified_at, created_at,
               template_version, permissions_version, capabilities,
               last_permission_check_at, upgrade_available
        FROM aws_connections
        WHERE customer_id = $1
        ORDER BY (status = 'connected') DESC, created_at DESC
        LIMIT 1
        """,
        customer_id,
    )
    return dict(row) if row is not None else None


async def aws_account_is_connected_elsewhere(
    *, customer_id: int, aws_account_id: str
) -> bool:
    """Check account ownership without returning any other customer's data."""
    return bool(
        await _get_pool().fetchval(
            """
            SELECT EXISTS(
                SELECT 1
                FROM aws_connections
                WHERE aws_account_id = $2
                  AND customer_id <> $1
                  AND status = 'connected'
            )
            """,
            customer_id,
            aws_account_id,
        )
    )


async def ensure_aws_connection(
    customer_id: int, external_id: str
) -> dict[str, Any]:
    """Return a connection, creating a pending one for pre-migration users."""
    existing = await get_aws_connection(customer_id)
    if existing is not None:
        return existing
    try:
        row = await _get_pool().fetchrow(
            """
            INSERT INTO aws_connections (customer_id, external_id, status)
            VALUES ($1, $2, 'pending')
            RETURNING id, customer_id, aws_account_id, role_arn, external_id,
                      status::text AS status, last_verified_at, created_at,
                      template_version, permissions_version, capabilities,
                      last_permission_check_at, upgrade_available
            """,
            customer_id,
            external_id,
        )
    except asyncpg.UniqueViolationError as exc:
        raise RuntimeError("Could not allocate a unique AWS connection ID.") from exc
    return dict(row)


async def connect_aws_account(
    *,
    customer_id: int,
    role_arn: str,
    aws_account_id: str,
    capabilities: dict[str, Any],
    template_version: str,
    recommended_version: str,
) -> dict[str, Any]:
    """Persist a verified account; the account uniqueness constraint is final authority."""
    try:
        row = await _get_pool().fetchrow(
            """
            UPDATE aws_connections
            SET role_arn = $2,
                aws_account_id = $3,
                status = 'connected',
                last_verified_at = NOW(),
                template_version = $4,
                permissions_version = $4,
                capabilities = $5::jsonb,
                last_permission_check_at = NOW(),
                upgrade_available = ($4 <> $6)
            WHERE id = (
                SELECT id FROM aws_connections
                WHERE customer_id = $1
                ORDER BY (status = 'connected') DESC, created_at DESC
                LIMIT 1
            )
            RETURNING id, customer_id, aws_account_id, role_arn, external_id,
                      status::text AS status, last_verified_at, created_at,
                      template_version, permissions_version, capabilities,
                      last_permission_check_at, upgrade_available
            """,
            customer_id,
            role_arn,
            aws_account_id,
            template_version,
            json.dumps(capabilities),
            recommended_version,
        )
    except asyncpg.UniqueViolationError as exc:
        if exc.constraint_name == "aws_connections_account_id_unique":
            raise DuplicateAWSAccountError(
                "This AWS account is already connected to another user."
            ) from exc
        raise
    if row is None:
        raise RuntimeError("AWS connection was not initialized for this customer.")
    return dict(row)


async def update_aws_connection_capabilities(
    *,
    customer_id: int,
    capabilities: dict[str, Any],
    permissions_version: str,
    recommended_version: str,
) -> dict[str, Any]:
    """Persist server-observed read capabilities after a safe verification."""
    row = await _get_pool().fetchrow(
        """
        UPDATE aws_connections
        SET capabilities = $2::jsonb,
            permissions_version = $3,
            template_version = CASE
                WHEN $3 = $4 THEN $4
                ELSE template_version
            END,
            last_permission_check_at = NOW(),
            last_verified_at = NOW(),
            upgrade_available = ($3 <> $4)
        WHERE id = (
            SELECT id FROM aws_connections
            WHERE customer_id = $1
            ORDER BY (status = 'connected') DESC, created_at DESC
            LIMIT 1
        )
        RETURNING id, customer_id, aws_account_id, role_arn, external_id,
                  status::text AS status, last_verified_at, created_at,
                  template_version, permissions_version, capabilities,
                  last_permission_check_at, upgrade_available
        """,
        customer_id,
        json.dumps(capabilities),
        permissions_version,
        recommended_version,
    )
    if row is None:
        raise RuntimeError("AWS connection was not initialized for this customer.")
    return dict(row)


async def mark_aws_connection_disconnected(customer_id: int) -> None:
    """Mark a previously verified connection as requiring reconnection."""
    await _get_pool().execute(
        """
        UPDATE aws_connections
        SET status = 'disconnected'
        WHERE id = (
            SELECT id FROM aws_connections
            WHERE customer_id = $1
            ORDER BY (status = 'connected') DESC, created_at DESC
            LIMIT 1
        )
        """,
        customer_id,
    )


async def save_analysis(
    *,
    analysis_id: UUID,
    user_id: int,
    region: str,
    resources_scanned: int,
    analysis: dict[str, Any],
    cost_summary: dict[str, Any],
    scan_errors: list[dict[str, str]],
) -> None:
    issues = analysis.get("issues")
    issues_found = len(issues) if isinstance(issues, list) else 0
    estimated_savings = str(analysis.get("estimated_savings") or "")

    await _get_pool().execute(
        """
        INSERT INTO analyses (
            id, user_id, region, resources_scanned, issues_found,
            estimated_savings, analysis_result, cost_summary, scan_errors, status
        )
        VALUES ($1, $2, $3, $4, $5, $6, $7::jsonb, $8::jsonb, $9::jsonb, 'completed')
        """,
        analysis_id,
        user_id,
        region,
        resources_scanned,
        issues_found,
        estimated_savings,
        json.dumps(analysis),
        json.dumps(cost_summary),
        json.dumps(scan_errors),
    )


async def get_analysis_history(user_id: int) -> list[dict[str, Any]]:
    rows = await _get_pool().fetch(
        """
        SELECT id, region, resources_scanned, issues_found,
               estimated_savings, analysis_result::text AS analysis_result,
               cost_summary::text AS cost_summary,
               scan_errors::text AS scan_errors, status, created_at
        FROM analyses
        WHERE user_id = $1
        ORDER BY created_at DESC
        """,
        user_id,
    )

    return [
        {
            "id": str(row["id"]),
            "region": row["region"],
            "resources_scanned": row["resources_scanned"],
            "issues_found": row["issues_found"],
            "estimated_savings": row["estimated_savings"],
            "analysis_result": json.loads(row["analysis_result"]),
            "cost_summary": (
                json.loads(row["cost_summary"]) if row["cost_summary"] else None
            ),
            "scan_errors": (
                json.loads(row["scan_errors"]) if row["scan_errors"] else []
            ),
            "status": row["status"],
            "created_at": row["created_at"].isoformat(),
        }
        for row in rows
    ]


async def create_feedback(
    *,
    user_id: int,
    display_name: str,
    company_name: str | None,
    message: str,
    rating: int,
    share_publicly: bool,
) -> dict[str, Any]:
    row = await _get_pool().fetchrow(
        """
        INSERT INTO feedback (
            user_id, display_name, company_name, message, rating, share_publicly
        )
        VALUES ($1, $2, $3, $4, $5, $6)
        RETURNING id, display_name, company_name, message, rating,
                  share_publicly, created_at
        """,
        user_id,
        display_name,
        company_name,
        message,
        rating,
        share_publicly,
    )
    return {
        **dict(row),
        "created_at": row["created_at"].isoformat(),
    }


async def get_public_feedback(limit: int = 6) -> list[dict[str, Any]]:
    rows = await _get_pool().fetch(
        """
        SELECT id, display_name, company_name, message, rating, created_at
        FROM feedback
        WHERE share_publicly = TRUE
        ORDER BY created_at DESC
        LIMIT $1
        """,
        limit,
    )
    return [
        {
            **dict(row),
            "created_at": row["created_at"].isoformat(),
        }
        for row in rows
    ]


async def get_platform_stats() -> dict[str, int]:
    """Return privacy-safe aggregate adoption and outcome metrics."""
    row = await _get_pool().fetchrow(
        """
        SELECT
            (SELECT COUNT(*) FROM analyses WHERE status = 'completed') AS completed_reviews,
            (SELECT COALESCE(SUM(resources_scanned), 0) FROM analyses
             WHERE status = 'completed') AS resources_assessed,
            (SELECT COUNT(DISTINCT aws_account_id) FROM aws_connections
             WHERE status = 'connected' AND aws_account_id IS NOT NULL) AS aws_accounts,
            (SELECT COUNT(DISTINCT user_id) FROM analyses
             WHERE status = 'completed') AS clients_served,
            (SELECT COALESCE(SUM(issues_found), 0) FROM analyses
             WHERE status = 'completed'
               AND analysis_result->>'methodology' IN (
                   'confirmed-only-v1',
                   'deterministic-rules-v1',
                   'evidence-led-ai-with-backend-rules-v2',
                   'aws-openrouter-analysis-v1'
               ))
                AS confirmed_opportunities
        """
    )
    return {key: int(value or 0) for key, value in dict(row).items()}
