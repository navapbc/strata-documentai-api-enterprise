import os
from typing import Any

from fastapi import (
    Depends,
    FastAPI,
)
from fastapi.middleware.cors import CORSMiddleware
from fastapi.routing import APIRoute
from mangum import Mangum

from documentai_api.config.env import get_app_config
from documentai_api.constants.api import ApiMetadata, ApiVisualizationTag
from documentai_api.constants.file_validation import FileValidation
from documentai_api.logging import get_logger
from documentai_api.models.config import ConfigResponse, HealthResponse
from documentai_api.routers.admin_documents import router as admin_documents_router
from documentai_api.routers.admin_settings import router as settings_router
from documentai_api.routers.admin_usage import router as admin_usage_router
from documentai_api.routers.api_keys import router as api_keys_router
from documentai_api.routers.audit_log import router as audit_log_router
from documentai_api.routers.auth_events import router as auth_events_router
from documentai_api.routers.batch import router as batch_router
from documentai_api.routers.build import router as build_router
from documentai_api.routers.demo import router as demo_router
from documentai_api.routers.dictionary import router as dictionary_router
from documentai_api.routers.document_categories import router as document_categories_router
from documentai_api.routers.documents import router as documents_router
from documentai_api.routers.evaluation import router as evaluation_router
from documentai_api.routers.extraction_compare import router as extraction_compare_router
from documentai_api.routers.extraction_rules import router as extraction_rules_router
from documentai_api.routers.extraction_test_runner import router as extraction_test_runner_router
from documentai_api.routers.me import router as me_router
from documentai_api.routers.metrics import router as metrics_router
from documentai_api.routers.presigned import router as presigned_router
from documentai_api.routers.search import router as search_router
from documentai_api.routers.tenants import router as tenants_router
from documentai_api.routers.users import router as users_router
from documentai_api.telemetry import setup as setup_otel
from documentai_api.utils.auth import verify_api_key

setup_otel()  # no-op unless OTEL_SDK_DISABLED=false; must run before app is created

logger = get_logger(__name__)

app = FastAPI(
    title=ApiMetadata.TITLE,
    description=ApiMetadata.DESCRIPTION,
    version=ApiMetadata.VERSION,
)
app.include_router(documents_router)
app.include_router(batch_router)
app.include_router(build_router)
app.include_router(presigned_router)
app.include_router(dictionary_router)
app.include_router(extraction_rules_router)
app.include_router(api_keys_router)
app.include_router(tenants_router)
app.include_router(users_router)
app.include_router(audit_log_router)
app.include_router(admin_documents_router)
app.include_router(admin_usage_router)
app.include_router(document_categories_router)
app.include_router(extraction_test_runner_router)
app.include_router(demo_router)
app.include_router(me_router)
app.include_router(metrics_router)
app.include_router(auth_events_router)
app.include_router(extraction_compare_router)
app.include_router(evaluation_router)
app.include_router(search_router)
app.include_router(settings_router)

app.add_middleware(
    CORSMiddleware,
    allow_origins=get_app_config().get_cors_origins(),
    allow_credentials=False,
    allow_methods=["GET", "PUT", "POST", "PATCH", "DELETE", "OPTIONS"],
    allow_headers=[
        "Content-Type",
        "x-api-key",
        "API-Key",
        "Authorization",
        "X-Trace-ID",
        "X-Hide-Sensitive-Data",
    ],
    expose_headers=["X-Trace-ID"],
)

# Lambda entrypoint for the API container. Configure the API Lambda function with
# ImageConfig.Command = ["documentai_api.app.handler"].
handler = Mangum(app, lifespan="off")

# Configure logging when running in Lambda. main() bypassed, so LoggingContext is
# never entered the normal way; without it, INFO logs are silently dropped.
# AWS_LAMBDA_FUNCTION_NAME is set automatically by the Lambda runtime.
if os.environ.get("AWS_LAMBDA_FUNCTION_NAME"):
    from documentai_api.logging.config import LoggingContext

    LoggingContext("documentai_api")


_DEFAULT_API_BASE_URL = "http://localhost:8000"


def _warn_if_api_base_url_unset() -> None:
    """Warn when API_BASE_URL is not configured in a hosted environment.

    The default is localhost:8000, which is correct for local dev but wrong in
    any deployed environment. This produces a visible log warning at startup
    rather than silently returning a useless value from GET /config.
    """
    config = get_app_config()
    if config.is_hosted_env() and config.api_base_url == _DEFAULT_API_BASE_URL:
        logger.warning(
            "API_BASE_URL is not set; /config will return apiUrl=%r. "
            "Set API_BASE_URL to the public URL of this deployment.",
            _DEFAULT_API_BASE_URL,
        )


def _require_auth_in_hosted_envs() -> None:
    """Refuse to start with per-key auth disabled in a hosted environment.

    API_AUTH_ENABLED defaults to false for local dev, where the API falls back to a
    single shared key. Booting a hosted deployment that way would put the entire API
    behind one shared secret, so fail closed instead. Mangum runs with lifespan="off",
    so a FastAPI startup event would not fire in Lambda; this runs at import time.
    """
    config = get_app_config()
    if not config.api_auth_enabled and config.is_hosted_env():
        raise RuntimeError(
            f"API_AUTH_ENABLED is false in a hosted environment (ENVIRONMENT={config.environment!r}). "
            "Per-key DynamoDB auth is required for deployed environments; set API_AUTH_ENABLED=true."
        )


_require_auth_in_hosted_envs()
_warn_if_api_base_url_unset()

CONFIG_EXCLUDED_ROUTES = {"/", "/health", "/config", "/openapi.json", "/docs", "/redoc"}

_cached_endpoints: dict[str, str] | None = None


def iter_api_routes(routes: list[Any]) -> list[APIRoute]:
    """Recursively expand routes, descending into FastAPI's lazily-wrapped included routers."""
    api_routes = []

    for route in routes:
        if isinstance(route, APIRoute):
            api_routes.append(route)
        elif original_router := getattr(route, "original_router", None):
            api_routes.extend(iter_api_routes(original_router.routes))

    return api_routes


def discover_endpoints(app: FastAPI) -> dict[str, str]:
    """Build a sorted map of operation name -> path for all non-excluded routes. Cached after first call."""
    global _cached_endpoints

    if _cached_endpoints is not None:
        return dict(_cached_endpoints)

    endpoints = {}

    for route in iter_api_routes(app.routes):
        if route.name and route.path not in CONFIG_EXCLUDED_ROUTES:
            endpoints[route.name] = route.path

    _cached_endpoints = dict(sorted(endpoints.items()))

    return dict(_cached_endpoints)


# =============================================================================
# Public endpoints (no auth required)
# =============================================================================


@app.get("/", tags=[ApiVisualizationTag.SYSTEM])
def root() -> dict[str, Any]:
    return {"message": ApiMetadata.TITLE, "status": "healthy"}


@app.get("/health", tags=[ApiVisualizationTag.SYSTEM])
async def health() -> HealthResponse:
    return HealthResponse(message="healthy")


@app.get("/config", tags=[ApiVisualizationTag.SYSTEM], dependencies=[Depends(verify_api_key)])
def get_config() -> ConfigResponse:
    endpoints = discover_endpoints(app)
    app_config = get_app_config()

    return ConfigResponse(
        api_url=app_config.api_base_url,
        version=ApiMetadata.VERSION,
        image_tag=app_config.image_tag or None,
        built_at=app_config.built_at or None,
        environment=app_config.environment,
        endpoints=endpoints,
        supported_file_types=list(FileValidation.SUPPORTED_CONTENT_TYPES),
    )
