"""FastAPI entry point for the CloudCost Analyzer (DevOps capstone edition)."""

from __future__ import annotations

import asyncio
from collections import defaultdict
from contextlib import asynccontextmanager
import json
import logging
import os
from pathlib import Path
from urllib.parse import urlencode, urlparse
from uuid import UUID, uuid4

from fastapi import Depends, FastAPI, HTTPException, Request, WebSocket, WebSocketDisconnect
from fastapi.concurrency import run_in_threadpool
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.trustedhost import TrustedHostMiddleware
from fastapi.responses import FileResponse
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from pydantic import BaseModel, Field, field_validator
from botocore.exceptions import BotoCoreError, ClientError

from aws_scanner import (
    AUDIT_SERVICES,
    AWSAccessDeniedError,
    AWSCredentialsError,
    AWSRegionError,
    AWSScannerError,
    collect_utilization_metrics,
    collect_advanced_finops_metrics,
    get_cost_summary,
    get_data_transfer_cost_summary,
    get_compute_optimizer_recommendations,
    get_rds_reservation_recommendation,
    get_savings_plan_recommendation,
    list_regions,
    make_scan_error,
    scan_global_resources,
    scan_region,
)
from ai_analyzer import analyze_resources
from cost_detector import (
    aggregate_confirmed_savings,
    detect_confirmed_issues,
    enrich_findings_for_report,
    quantify_confirmed_savings,
)
from aws_session import (
    AWSAssumeRoleError,
    AWSAssumeRoleNetworkError,
    AssumeRoleDeniedError,
    BackendIdentityError,
    ExternalIdMismatchError,
    InvalidExternalIdError,
    InvalidRoleArnError,
    RoleNotFoundError,
    generate_external_id,
    get_customer_session,
    probe_customer_capabilities,
)
from auth import (
    AuthenticationError,
    create_access_token,
    decode_access_token,
    hash_password,
    verify_password,
)
from db import (
    AnalysisAlreadyRunningError,
    DuplicateAWSAccountError,
    DuplicateUserError,
    analysis_job_belongs_to,
    connect_aws_account,
    connect,
    count_completed_scans,
    create_feedback,
    create_user,
    disconnect,
    ensure_aws_connection,
    finish_analysis_job,
    get_analysis_history,
    get_aws_connection,
    get_public_feedback,
    get_platform_stats,
    get_user_by_email,
    get_user_by_id,
    mark_aws_connection_disconnected,
    reserve_analysis_job,
    save_analysis,
    start_analysis_job,
    update_aws_connection_capabilities,
)

logger = logging.getLogger(__name__)
CURRENT_AWS_TEMPLATE_VERSION = "v4"
# CloudFormation quick-create links need a publicly reachable HTTPS template
# URL. Upload backend/cloudformation/*.yaml to your own S3 bucket and set the
# AWS_CLOUDFORMATION_TEMPLATE_*_URL variables. There is intentionally no default.
DEFAULT_AWS_TEMPLATE_URLS = {version: "" for version in ("v1", "v2", "v3", "v4")}


class ProgressManager:
    def __init__(self) -> None:
        self.connections: dict[str, set[WebSocket]] = defaultdict(set)

    async def connect(
        self, analysis_id: str, websocket: WebSocket, subprotocol: str | None = None
    ) -> None:
        await websocket.accept(subprotocol=subprotocol)
        self.connections[analysis_id].add(websocket)

    def disconnect(self, analysis_id: str, websocket: WebSocket) -> None:
        clients = self.connections.get(analysis_id)
        if clients is None:
            return
        clients.discard(websocket)
        if not clients:
            self.connections.pop(analysis_id, None)

    async def send(self, analysis_id: UUID, message: str) -> None:
        key = str(analysis_id)
        stale: list[WebSocket] = []
        payload = {"analysis_id": key, "message": message}
        for websocket in list(self.connections.get(key, set())):
            try:
                await websocket.send_json(payload)
            except Exception:
                stale.append(websocket)
        for websocket in stale:
            self.disconnect(key, websocket)


progress = ProgressManager()
bearer_scheme = HTTPBearer(auto_error=False)


@asynccontextmanager
async def lifespan(_: FastAPI):
    await connect()
    try:
        yield
    finally:
        await disconnect()


app = FastAPI(
    title="CloudCost Analyzer API",
    description="AWS cost intelligence, analysis history, and live progress.",
    version="1.0.0",
    lifespan=lifespan,
    docs_url=None if os.getenv("APP_ENV") == "production" else "/docs",
    redoc_url=None if os.getenv("APP_ENV") == "production" else "/redoc",
    openapi_url=None if os.getenv("APP_ENV") == "production" else "/openapi.json",
)

allowed_origins = list(
    dict.fromkeys(
        origin
        for origin in (
            "http://localhost:5173",
            os.getenv("FRONTEND_URL", "").rstrip("/"),
        )
        if origin
    )
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=allowed_origins,
    allow_credentials=False,
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["Authorization", "Content-Type"],
)
app.add_middleware(
    TrustedHostMiddleware,
    allowed_hosts=[
        host.strip()
        for host in os.getenv(
            "ALLOWED_HOSTS",
            "localhost,127.0.0.1,backend",
        ).split(",")
        if host.strip()
    ],
)


@app.middleware("http")
async def security_headers(request: Request, call_next):
    response = await call_next(request)
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    response.headers["Referrer-Policy"] = "strict-origin-when-cross-origin"
    response.headers["Permissions-Policy"] = "camera=(), microphone=(), geolocation=()"
    if os.getenv("APP_ENV") == "production":
        response.headers["Strict-Transport-Security"] = (
            "max-age=31536000; includeSubDomains"
        )
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    return response


class AnalyzeRequest(BaseModel):
    region: str = Field(min_length=1, max_length=32)
    analysis_id: UUID = Field(default_factory=uuid4)

    @field_validator("region")
    @classmethod
    def normalize_region(cls, value: str) -> str:
        return value.strip()


class AnalysisJobRequest(BaseModel):
    region: str = Field(min_length=1, max_length=32)

    @field_validator("region")
    @classmethod
    def normalize_region(cls, value: str) -> str:
        return value.strip()


class CredentialsRequest(BaseModel):
    email: str = Field(min_length=3, max_length=320)
    password: str = Field(min_length=8, max_length=256)

    @field_validator("email")
    @classmethod
    def normalize_email(cls, value: str) -> str:
        value = value.strip().lower()
        if "@" not in value or value.startswith("@") or value.endswith("@"):
            raise ValueError("Enter a valid email address.")
        return value


class AWSConnectionRequest(BaseModel):
    role_arn: str = Field(min_length=20, max_length=2048)

    @field_validator("role_arn")
    @classmethod
    def normalize_role_arn(cls, value: str) -> str:
        return value.strip()


class FeedbackRequest(BaseModel):
    display_name: str = Field(min_length=1)
    company_name: str | None = None
    message: str = Field(min_length=1)
    rating: int = Field(ge=1, le=5)
    share_publicly: bool = False

    @field_validator("display_name", "message")
    @classmethod
    def normalize_feedback_text(cls, value: str) -> str:
        return " ".join(value.split())

    @field_validator("company_name")
    @classmethod
    def normalize_optional_company(cls, value: str | None) -> str | None:
        normalized = " ".join(value.split()) if value else ""
        return normalized or None


@app.get("/api/health", include_in_schema=False)
async def health() -> dict[str, str]:
    return {"status": "ok"}


def _raise_aws_http_error(exc: AWSScannerError) -> None:
    if isinstance(exc, AWSCredentialsError):
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    if isinstance(exc, AWSAccessDeniedError):
        raise HTTPException(status_code=403, detail=str(exc)) from exc
    if isinstance(exc, AWSRegionError):
        raise HTTPException(status_code=400, detail=str(exc)) from exc
    raise HTTPException(status_code=502, detail=str(exc)) from exc


async def _authenticated_user_id(
    credentials: HTTPAuthorizationCredentials | None = Depends(bearer_scheme),
) -> int:
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(status_code=401, detail="Bearer token is required.")
    try:
        payload = decode_access_token(credentials.credentials)
    except (AuthenticationError, RuntimeError) as exc:
        raise HTTPException(status_code=401, detail=str(exc)) from exc
    user_id = int(payload["user_id"])
    if await get_user_by_id(user_id) is None:
        raise HTTPException(status_code=401, detail="User no longer exists.")
    return user_id


def _session_payload(user: dict[str, object]) -> dict[str, object]:
    return {
        "access_token": create_access_token(int(user["id"]), str(user["email"])),
        "token_type": "bearer",
        "user": {"id": user["id"], "email": user["email"]},
    }


@app.post("/api/auth/signup", status_code=201)
async def signup(payload: CredentialsRequest) -> dict[str, object]:
    password_hash = await run_in_threadpool(hash_password, payload.password)
    try:
        user = await create_user(payload.email, password_hash, generate_external_id())
    except DuplicateUserError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return _session_payload(user)


@app.post("/api/auth/login")
async def login(payload: CredentialsRequest) -> dict[str, object]:
    user = await get_user_by_email(payload.email)
    valid = await run_in_threadpool(
        verify_password, payload.password, user["password_hash"] if user else None
    )
    if user is None or not valid:
        raise HTTPException(status_code=401, detail="The email or password was not accepted.")
    return _session_payload(user)


def _connection_payload(connection: dict[str, object]) -> dict[str, object]:
    capabilities = connection.get("capabilities")
    if isinstance(capabilities, str):
        try:
            capabilities = json.loads(capabilities)
        except json.JSONDecodeError:
            capabilities = {}
    return {
        "aws_account_id": connection.get("aws_account_id"),
        "role_arn": connection.get("role_arn"),
        "external_id": connection["external_id"],
        "status": connection["status"],
        "template_version": connection.get("template_version", "v1"),
        "permissions_version": connection.get("permissions_version", "v1"),
        "capabilities": capabilities if isinstance(capabilities, dict) else {},
        "upgrade_available": bool(connection.get("upgrade_available")),
        "recommended_template_version": CURRENT_AWS_TEMPLATE_VERSION,
        "last_verified_at": (
            connection["last_verified_at"].isoformat()
            if connection.get("last_verified_at")
            else None
        ),
        "last_permission_check_at": (
            connection["last_permission_check_at"].isoformat()
            if connection.get("last_permission_check_at")
            else None
        ),
    }


def _template_url(version: str = CURRENT_AWS_TEMPLATE_VERSION) -> str:
    if version == "v4":
        return (
            os.getenv("AWS_CLOUDFORMATION_TEMPLATE_V4_URL", "").strip()
            or DEFAULT_AWS_TEMPLATE_URLS["v4"]
        )
    if version == "v3":
        return (
            os.getenv("AWS_CLOUDFORMATION_TEMPLATE_V3_URL", "").strip()
            or DEFAULT_AWS_TEMPLATE_URLS["v3"]
        )
    if version == "v2":
        return (
            os.getenv("AWS_CLOUDFORMATION_TEMPLATE_V2_URL", "").strip()
            or DEFAULT_AWS_TEMPLATE_URLS["v2"]
        )
    return (
        os.getenv("AWS_CLOUDFORMATION_TEMPLATE_URL", "").strip()
        or DEFAULT_AWS_TEMPLATE_URLS["v1"]
    )


def _stack_url(
    external_id: str, version: str = CURRENT_AWS_TEMPLATE_VERSION
) -> str | None:
    template_url = _template_url(version)
    backend_role_arn = os.getenv("CLOUDCOST_BACKEND_ROLE_ARN", "").strip()
    parsed_template_url = urlparse(template_url)
    if (
        not template_url
        or parsed_template_url.scheme != "https"
        or not parsed_template_url.netloc
        or not backend_role_arn
    ):
        return None
    query = urlencode(
        {
            "templateURL": template_url,
            "stackName": "CloudCostReadOnlyRole",
            "param_CloudCostBackendRoleArn": backend_role_arn,
            "param_ExternalId": external_id,
        }
    )
    return (
        "https://console.aws.amazon.com/cloudformation/home"
        f"?region=us-east-1#/stacks/quickcreate?{query}"
    )


def _upgrade_console_url() -> str:
    return (
        "https://console.aws.amazon.com/cloudformation/home"
        "?region=us-east-1#/stacks"
    )


def _add_connection_links(
    payload: dict[str, object], connection: dict[str, object]
) -> dict[str, object]:
    version = str(connection.get("template_version") or "v1")
    payload["stack_url"] = _stack_url(
        str(connection["external_id"]),
        CURRENT_AWS_TEMPLATE_VERSION if connection["status"] != "connected" else version,
    )
    payload["upgrade_console_url"] = _upgrade_console_url()
    payload["upgrade_template_url"] = _template_url(CURRENT_AWS_TEMPLATE_VERSION)
    return payload


def _raise_assume_role_http_error(exc: AWSAssumeRoleError) -> None:
    if isinstance(exc, InvalidRoleArnError):
        raise HTTPException(
            status_code=422,
            detail=(
                "That doesn't look like a valid Role ARN — check you copied the "
                "whole thing from the Outputs tab."
            ),
        ) from exc
    if isinstance(exc, ExternalIdMismatchError):
        raise HTTPException(
            status_code=403,
            detail=(
                "That role isn't linked to your account. Try reconnecting from "
                "the button above."
            ),
        ) from exc
    if isinstance(exc, (RoleNotFoundError, AssumeRoleDeniedError)):
        raise HTTPException(
            status_code=403,
            detail=(
                "We couldn't find that role yet. Make sure the AWS stack finished "
                "creating, then try again."
            ),
        ) from exc
    if isinstance(
        exc,
        (
            InvalidExternalIdError,
            BackendIdentityError,
            AWSAssumeRoleNetworkError,
        ),
    ):
        raise HTTPException(
            status_code=502,
            detail=(
                "Something went wrong connecting to AWS. Please try again, or "
                "contact support."
            ),
        ) from exc
    raise HTTPException(
        status_code=502,
        detail=(
            "Something went wrong connecting to AWS. Please try again, or "
            "contact support."
        ),
    ) from exc


async def _customer_session(user_id: int):
    connection = await get_aws_connection(user_id)
    if connection is None or connection["status"] != "connected":
        raise HTTPException(
            status_code=409,
            detail="Connect and verify an AWS account before scanning resources.",
        )
    try:
        return await run_in_threadpool(
            get_customer_session,
            connection["role_arn"],
            connection["external_id"],
        )
    except AWSAssumeRoleError as exc:
        if isinstance(
            exc,
            (
                RoleNotFoundError,
                AssumeRoleDeniedError,
                ExternalIdMismatchError,
                InvalidExternalIdError,
            ),
        ):
            await mark_aws_connection_disconnected(user_id)
        _raise_assume_role_http_error(exc)


@app.get("/api/me")
async def current_user(
    user_id: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    user = await get_user_by_id(user_id)
    if user is None:
        raise HTTPException(status_code=404, detail="User was not found.")
    return {
        "id": user["id"],
        "email": user["email"],
        "completed_scans": await count_completed_scans(user_id),
        "created_at": user["created_at"].isoformat(),
    }


@app.get("/api/aws-connections/template/v1", include_in_schema=False)
async def aws_connection_template() -> FileResponse:
    return FileResponse(
        Path(__file__).parent
        / "cloudformation"
        / "cloudcost-template-readonly-policy-v1.yaml",
        media_type="application/yaml",
        filename="cloudcost-template-readonly-policy-v1.yaml",
    )


@app.get("/api/aws-connections/template/v2", include_in_schema=False)
async def aws_connection_template_v2() -> FileResponse:
    return FileResponse(
        Path(__file__).parent
        / "cloudformation"
        / "cloudcost-template-readonly-policy-v2.yaml",
        media_type="application/yaml",
        filename="cloudcost-template-readonly-policy-v2.yaml",
    )


@app.get("/api/aws-connections/template/v3", include_in_schema=False)
async def aws_connection_template_v3() -> FileResponse:
    return FileResponse(
        Path(__file__).parent
        / "cloudformation"
        / "cloudcost-template-readonly-policy-v3.yaml",
        media_type="application/yaml",
        filename="cloudcost-template-readonly-policy-v3.yaml",
    )


@app.get("/api/aws-connections/template/v4", include_in_schema=False)
async def aws_connection_template_v4() -> FileResponse:
    return FileResponse(
        Path(__file__).parent
        / "cloudformation"
        / "cloudcost-template-readonly-policy-v4.yaml",
        media_type="application/yaml",
        filename="cloudcost-template-readonly-policy-v4.yaml",
    )


@app.get("/api/aws-connections")
async def aws_connection(
    user_id: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    connection = await ensure_aws_connection(user_id, generate_external_id())
    payload = _connection_payload(connection)
    _add_connection_links(payload, connection)
    payload["backend_role_arn"] = os.getenv("CLOUDCOST_BACKEND_ROLE_ARN", "")
    return payload


@app.post("/api/aws-connections")
async def verify_aws_connection(
    request: AWSConnectionRequest,
    user_id: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    connection = await ensure_aws_connection(user_id, generate_external_id())
    role_account_id = request.role_arn.split(":")[4]
    try:
        session = await run_in_threadpool(
            get_customer_session,
            request.role_arn,
            connection["external_id"],
        )
        identity = await run_in_threadpool(
            lambda: session.client("sts").get_caller_identity()
        )
        capabilities = await run_in_threadpool(
            probe_customer_capabilities, session
        )
    except AWSAssumeRoleError as exc:
        _raise_assume_role_http_error(exc)
    except Exception as exc:
        raise HTTPException(
            status_code=502,
            detail=(
                "Something went wrong connecting to AWS. Please try again, or "
                "contact support."
            ),
        ) from exc

    account_id = str(identity.get("Account", ""))
    if len(account_id) != 12 or not account_id.isdigit() or account_id != role_account_id:
        raise HTTPException(
            status_code=400,
            detail=(
                "We couldn't connect using that role. Make sure the AWS stack "
                "finished creating successfully, then try again."
            ),
        )
    try:
        saved = await connect_aws_account(
            customer_id=user_id,
            role_arn=request.role_arn,
            aws_account_id=account_id,
            capabilities=capabilities,
            template_version=(
                CURRENT_AWS_TEMPLATE_VERSION
                if capabilities.get("finops_inventory_v4") is True
                else (
                    "v3"
                    if capabilities.get("eks_lifecycle") is True
                    else (
                        "v2"
                        if capabilities.get("public_pricing") is True
                        else "v1"
                    )
                )
            ),
            recommended_version=CURRENT_AWS_TEMPLATE_VERSION,
        )
    except DuplicateAWSAccountError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    payload = _connection_payload(saved)
    _add_connection_links(payload, saved)
    payload["backend_role_arn"] = os.getenv("CLOUDCOST_BACKEND_ROLE_ARN", "")
    return payload


@app.post("/api/aws-connections/verify-upgrade")
async def verify_aws_connection_upgrade(
    user_id: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    connection = await get_aws_connection(user_id)
    if (
        connection is None
        or connection["status"] != "connected"
        or not connection.get("role_arn")
    ):
        raise HTTPException(
            status_code=409,
            detail="Connect and verify an AWS account before checking for updates.",
        )
    try:
        session = await run_in_threadpool(
            get_customer_session,
            connection["role_arn"],
            connection["external_id"],
        )
        identity = await run_in_threadpool(
            lambda: session.client("sts").get_caller_identity()
        )
        if str(identity.get("Account", "")) != str(connection["aws_account_id"]):
            raise HTTPException(
                status_code=409,
                detail="The AWS connection no longer matches the saved account.",
            )
        capabilities = await run_in_threadpool(
            probe_customer_capabilities, session
        )
    except AWSAssumeRoleError as exc:
        _raise_assume_role_http_error(exc)
    except HTTPException:
        raise
    except Exception as exc:
        logger.exception("AWS connection capability verification failed")
        raise HTTPException(
            status_code=502,
            detail=(
                "We couldn't verify the AWS connection update right now. "
                "Please try again."
            ),
        ) from exc

    version = (
        CURRENT_AWS_TEMPLATE_VERSION
        if capabilities.get("finops_inventory_v4") is True
        else (
            "v3"
            if capabilities.get("eks_lifecycle") is True
            else ("v2" if capabilities.get("public_pricing") is True else "v1")
        )
    )
    saved = await update_aws_connection_capabilities(
        customer_id=user_id,
        capabilities=capabilities,
        permissions_version=version,
        recommended_version=CURRENT_AWS_TEMPLATE_VERSION,
    )
    payload = _connection_payload(saved)
    _add_connection_links(payload, saved)
    payload["backend_role_arn"] = os.getenv("CLOUDCOST_BACKEND_ROLE_ARN", "")
    if version != CURRENT_AWS_TEMPLATE_VERSION:
        raise HTTPException(
            status_code=409,
            detail={
                "code": "aws_permission_update_incomplete",
                "message": (
                    "The AWS connection is still using the earlier read-only "
                    "permissions. Finish updating the existing stack, then verify again."
                ),
            },
        )
    return payload


@app.get("/api/regions")
async def get_regions(
    user_id: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    try:
        user = await get_user_by_id(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User was not found.")
        session = await _customer_session(user_id)
        regions = await run_in_threadpool(list_regions, session)
    except AWSScannerError as exc:
        _raise_aws_http_error(exc)
    return {
        "access": "freemium",
        "regions": regions,
        "total_regions": len(regions),
    }


@app.post("/api/analysis-jobs", status_code=201)
async def create_analysis_job(
    request: AnalysisJobRequest,
    user_id: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    analysis_id = uuid4()
    try:
        job = await reserve_analysis_job(
            user_id=user_id,
            analysis_id=analysis_id,
            region=request.region,
        )
    except AnalysisAlreadyRunningError as exc:
        raise HTTPException(status_code=409, detail=str(exc)) from exc
    return job


async def _run_analysis(
    request: AnalyzeRequest,
    user_id: int,
) -> dict[str, object]:
    resources: list[dict[str, object]] = []
    scan_errors: list[dict[str, str]] = []
    cost_summary: dict[str, object] = {
        "total_cost_30d": "unavailable",
        "selected_region": request.region,
        "selected_region_cost_30d": "unavailable",
        "currency": "USD",
        "by_service": [],
        "by_region": [],
        "period_days": 30,
        "source": "AWS Cost Explorer",
        "savings_plan_recommendation": {"available": False},
        "rds_reservation_recommendation": {"available": False},
        "rightsizing_recommendations": [],
        "compute_optimizer_status": {
            "enrolled": False,
            "enrollment_status": "Unknown",
            "enhanced_infrastructure_metrics": "Unknown",
            "evaluated_resources": [],
        },
        "data_transfer": {"available": False},
    }
    try:
        user = await get_user_by_id(user_id)
        if user is None:
            raise HTTPException(status_code=404, detail="User was not found.")
        await progress.send(
            request.analysis_id, "10% · Preparing secure read-only access..."
        )
        session = await _customer_session(user_id)
        await progress.send(
            request.analysis_id, "20% · Checking available AWS regions..."
        )
        regions = await run_in_threadpool(list_regions, session)
    except AWSScannerError as exc:
        await progress.send(request.analysis_id, f"Analysis failed: {exc}")
        _raise_aws_http_error(exc)

    all_region_names = {str(region["name"]) for region in regions}
    selected_region = request.region
    if selected_region not in all_region_names:
        raise HTTPException(
            status_code=400,
            detail="Select an AWS region that is enabled for this account.",
        )
    await progress.send(
        request.analysis_id, "32% · Retrieving the last 30 days of AWS spend..."
    )
    try:
        cost_summary = await run_in_threadpool(
            get_cost_summary, session, selected_region
        )
    except (BotoCoreError, ClientError) as exc:
        error_code = (
            str(exc.response.get("Error", {}).get("Code", "unknown"))
            if isinstance(exc, ClientError)
            else type(exc).__name__
        )
        logger.warning("Cost Explorer data unavailable: %s", error_code)
        scan_errors.append(make_scan_error("Cost Explorer", "global", exc))

    await progress.send(
        request.analysis_id,
        "37% · Measuring regional data-transfer charges...",
    )
    try:
        cost_summary["data_transfer"] = await run_in_threadpool(
            get_data_transfer_cost_summary,
            session,
            selected_region,
        )
    except (BotoCoreError, ClientError) as exc:
        scan_errors.append(
            make_scan_error("Cross-AZ data transfer", selected_region, exc)
        )

    await progress.send(
        request.analysis_id,
        "42% · Checking AWS-generated commitment savings...",
    )
    try:
        cost_summary["savings_plan_recommendation"] = await run_in_threadpool(
            get_savings_plan_recommendation, session
        )
    except (BotoCoreError, ClientError) as exc:
        logger.info("Savings Plans recommendation unavailable")
        scan_errors.append(
            make_scan_error("Savings Plans recommendations", "global", exc)
        )

    await progress.send(
        request.analysis_id, "52% · Reviewing account-wide storage..."
    )
    global_resources, global_errors = await run_in_threadpool(
        scan_global_resources, session
    )
    resources.extend(
        resource
        for resource in global_resources
        if resource.get("location") == selected_region
    )
    scan_errors.extend(global_errors)

    await progress.send(
        request.analysis_id,
        f"64% · Reviewing resources in {selected_region}...",
    )
    try:
        regional_resources, regional_errors = await run_in_threadpool(
            scan_region, session, selected_region
        )
        resources.extend(regional_resources)
        scan_errors.extend(regional_errors)
    except Exception:
        logger.exception("Unexpected regional scan failure for %s", selected_region)
        scan_errors.append(
            {
                "service": "Regional scan",
                "region": selected_region,
                "message": "The region could not be scanned.",
            }
        )

    await progress.send(
        request.analysis_id,
        "70% · Checking AWS-generated rightsizing recommendations...",
    )
    (
        optimizer_recommendations,
        optimizer_errors,
        optimizer_status,
    ) = await run_in_threadpool(
        get_compute_optimizer_recommendations,
        session,
        selected_region,
    )
    cost_summary["rightsizing_recommendations"] = optimizer_recommendations
    cost_summary["compute_optimizer_status"] = optimizer_status
    scan_errors.extend(optimizer_errors)

    if any(resource.get("type") == "rds_instance" for resource in resources):
        await progress.send(
            request.analysis_id,
            "71% · Checking AWS-generated database reservation savings...",
        )
        try:
            cost_summary["rds_reservation_recommendation"] = (
                await run_in_threadpool(
                    get_rds_reservation_recommendation, session
                )
            )
        except (BotoCoreError, ClientError) as exc:
            scan_errors.append(
                make_scan_error("RDS reservation recommendations", "global", exc)
            )

    await progress.send(
        request.analysis_id, "76% · Measuring 14-day resource utilization..."
    )
    try:
        await run_in_threadpool(
            collect_utilization_metrics, session, resources, selected_region
        )
    except (BotoCoreError, ClientError) as exc:
        logger.warning("CloudWatch utilization data unavailable")
        scan_errors.append(make_scan_error("CloudWatch metrics", selected_region, exc))

    await progress.send(
        request.analysis_id,
        "80% · Reviewing container, streaming, and storage telemetry...",
    )
    try:
        await run_in_threadpool(
            collect_advanced_finops_metrics,
            session,
            resources,
            selected_region,
        )
    except (BotoCoreError, ClientError) as exc:
        scan_errors.append(
            make_scan_error("Advanced CloudWatch telemetry", selected_region, exc)
        )

    await progress.send(
        request.analysis_id, "84% · Applying evidence-backed FinOps checks..."
    )
    confirmed_findings = detect_confirmed_issues(resources, cost_summary)
    # Commitment purchase recommendations are account-wide planning inputs.
    # They belong in Financial context, not in a selected-region findings list.
    confirmed_findings = [
        finding
        for finding in confirmed_findings
        if finding.get("resource_type")
        not in {
            "savings_plan_recommendation",
            "rds_reservation_recommendation",
        }
    ]
    confirmed_findings = await run_in_threadpool(
        quantify_confirmed_savings,
        session,
        resources,
        confirmed_findings,
    )
    confirmed_findings = enrich_findings_for_report(
        confirmed_findings, selected_region
    )

    try:
        await progress.send(
            request.analysis_id,
            "91% · Preparing the executive analysis with AI...",
        )
        analyzer_deadline = max(
            15,
            min(int(os.getenv("OPENROUTER_TIMEOUT_SECONDS", "40")) + 5, 95),
        )
        analysis = await asyncio.wait_for(
            run_in_threadpool(
                analyze_resources, resources, cost_summary, confirmed_findings
            ),
            timeout=analyzer_deadline,
        )
    except (TimeoutError, ValueError):
        logger.warning("AI analyzer exceeded its deadline; using backend findings")
        analysis = {
            "summary": (
                f"The evidence-based review checked {len(resources)} AWS resources. "
                f"It confirmed {len(confirmed_findings)} current cost "
                f"{'opportunity' if len(confirmed_findings) == 1 else 'opportunities'}."
            ),
            "estimated_savings": (
                "Confirmed avoidable AWS charges identified"
                if confirmed_findings
                else "No confirmed savings identified"
            ),
            "issues": confirmed_findings,
            "methodology": "deterministic-rules-v1",
            "services_scanned": sorted(
                {
                    str(resource.get("type", "")).replace("_", " ")
                    for resource in resources
                    if resource.get("type")
                }
            ),
        }
    except Exception:
        # Provider SDKs occasionally return an unexpected response shape. The
        # scanner's evidence-backed findings are still a valid report, so keep
        # the request usable and record the provider problem server-side.
        logger.exception("Unexpected AI analyzer failure")
        analysis = {
            "summary": (
                f"The evidence-based review checked {len(resources)} AWS resources. "
                f"It confirmed {len(confirmed_findings)} current cost "
                f"{'opportunity' if len(confirmed_findings) == 1 else 'opportunities'}."
            ),
            "estimated_savings": (
                "Confirmed avoidable AWS charges identified"
                if confirmed_findings
                else "No confirmed savings identified"
            ),
            "issues": confirmed_findings,
            "methodology": "deterministic-rules-v1",
            "services_scanned": sorted(
                {
                    str(resource.get("type", "")).replace("_", " ")
                    for resource in resources
                    if resource.get("type")
                }
            ),
        }

    analysis_issues = analysis.get("issues")
    if isinstance(analysis_issues, list):
        analysis["issues"] = enrich_findings_for_report(
            [item for item in analysis_issues if isinstance(item, dict)],
            selected_region,
        )

    quantified_savings = aggregate_confirmed_savings(confirmed_findings)
    analysis["quantified_savings"] = quantified_savings
    if quantified_savings:
        analysis["estimated_savings"] = (
            f"USD {quantified_savings['monthly']}/month · "
            f"USD {quantified_savings['annual']}/year"
        )

    # Coverage describes every service check attempted, including successful
    # scans that found zero resources. Do not let the AI infer this list from
    # inventory alone.
    analysis["services_scanned"] = AUDIT_SERVICES

    await progress.send(request.analysis_id, "97% · Securing the report in your workspace...")
    try:
        await save_analysis(
            analysis_id=request.analysis_id,
            user_id=user_id,
            region=selected_region,
            resources_scanned=len(resources),
            analysis=analysis,
            cost_summary=cost_summary,
            scan_errors=scan_errors,
        )
    except Exception as exc:
        await progress.send(request.analysis_id, f"Analysis failed: {exc}")
        raise HTTPException(status_code=503, detail="Could not store analysis.") from exc

    await progress.send(request.analysis_id, "100% · Analysis complete")

    return {
        "analysis_id": str(request.analysis_id),
        "region": selected_region,
        "access": "freemium",
        "scanned_regions": [selected_region],
        "resource_count": len(resources),
        "resources": resources,
        "cost_summary": cost_summary,
        "scan_errors": scan_errors,
        "analysis": analysis,
    }


@app.post("/api/analyze")
async def analyze(
    request: AnalyzeRequest,
    user_id: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    started = await start_analysis_job(
        user_id=user_id,
        analysis_id=request.analysis_id,
        region=request.region,
    )
    if not started:
        raise HTTPException(
            status_code=409,
            detail="Create an analysis job before starting the scan.",
        )
    try:
        result = await _run_analysis(request, user_id)
    except Exception:
        await finish_analysis_job(
            user_id=user_id,
            analysis_id=request.analysis_id,
            succeeded=False,
        )
        raise
    await finish_analysis_job(
        user_id=user_id,
        analysis_id=request.analysis_id,
        succeeded=True,
    )
    return result


@app.get("/api/history")
async def history(
    user_id: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    return {"analyses": await get_analysis_history(user_id)}


@app.get("/api/feedback")
async def public_feedback(
    _: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    return {"feedback": await get_public_feedback()}


@app.get("/api/platform-stats")
async def platform_stats(
    _: int = Depends(_authenticated_user_id),
) -> dict[str, int]:
    return await get_platform_stats()


@app.post("/api/feedback", status_code=201)
async def submit_feedback(
    request: FeedbackRequest,
    user_id: int = Depends(_authenticated_user_id),
) -> dict[str, object]:
    feedback = await create_feedback(
        user_id=user_id,
        display_name=request.display_name,
        company_name=request.company_name,
        message=request.message,
        rating=request.rating,
        share_publicly=request.share_publicly,
    )
    return {"feedback": feedback}


@app.websocket("/ws/progress/{analysis_id}")
async def analysis_progress(websocket: WebSocket, analysis_id: UUID) -> None:
    key = str(analysis_id)
    protocols = [
        item.strip()
        for item in websocket.headers.get("sec-websocket-protocol", "").split(",")
        if item.strip()
    ]
    token = protocols[1] if len(protocols) == 2 and protocols[0] == "bearer" else None
    try:
        if not token:
            raise AuthenticationError("Access token is required.")
        payload = decode_access_token(token)
    except (AuthenticationError, RuntimeError, ValueError):
        await websocket.close(code=1008, reason="Invalid or expired access token")
        return
    if not await analysis_job_belongs_to(int(payload["user_id"]), analysis_id):
        await websocket.close(code=1008, reason="Analysis does not belong to this user")
        return
    await progress.connect(key, websocket, subprotocol="bearer")
    try:
        while True:
            await websocket.receive_text()
    except WebSocketDisconnect:
        progress.disconnect(key, websocket)
