# tests/e2e/conftest.py
import json
import os
import secrets
import time
from collections.abc import Generator
from dataclasses import dataclass
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any

import boto3
import jwt
import pytest
import requests
import xdist  # type: ignore[import-untyped]
from _pytest.monkeypatch import MonkeyPatch

from documentai_api.config.env import get_env_config
from documentai_api.constants.features import FeatureFlags
from documentai_api.logging import get_logger
from documentai_api.schemas.api_key import ApiKeyRecord
from documentai_api.schemas.document_metadata import DocumentMetadata
from documentai_api.services import ddb as ddb_service
from documentai_api.services import ssm as ssm_service
from documentai_api.services.aws_client_factory import AWSClientFactory
from documentai_api.utils.auth import _hash_key, deactivate_api_key, generate_api_key
from documentai_api.utils.cache import get_cache
from documentai_api.utils.s3 import parse_s3_uri
from tests.e2e.http import api_request

E2E_TENANT_BASE = "e2e-test-tenant"
logger = get_logger(__name__)


@pytest.fixture(scope="session")
def worker_id(request: pytest.FixtureRequest) -> str:
    """Override xdist's worker_id, remapping 'master' to 'local' for serial runs.

    xdist reports 'master' for any process that isn't a worker, including a plain run without
    `-n`. (`is_xdist_master` is False when distribution is off, so it can't be used to detect that.)
    """
    worker = xdist.get_xdist_worker_id(request)
    return "local" if worker == "master" else worker


@dataclass(frozen=True)
class SmokeTestIds:
    suffix: str
    tenant_id: str
    category_id: str


@pytest.fixture(scope="session")
def smoke_test_ids(worker_id: str) -> SmokeTestIds:
    """Per-worker smoke names, so parallel xdist workers don't create the same tenant.

    Workers starting in the same second would otherwise pick the same name and collide on create
    (409), or delete each other's tenant at teardown.
    """
    suffix = f"{worker_id}-{datetime.now(UTC).strftime('%Y%m%d-%H%M%S')}"
    return SmokeTestIds(
        suffix=suffix,
        tenant_id=f"smoke-tenant-{suffix}",
        category_id=f"smoke-category-{suffix}",
    )


_E2E_DIR = Path(__file__).parent


@pytest.fixture(scope="session")
def e2e_tenant_id(worker_id):
    """Per-worker tenant so parallel xdist workers don't wipe each other's data.

    `worker_id` is "local" for a serial run, or "gw0"/"gw1"/... under `-n`.
    Each worker creates its key + documents under this tenant and wipes only it.
    """
    return f"{E2E_TENANT_BASE}-{worker_id}"


def pytest_collection_modifyitems(items):
    """Mark tests under tests/e2e/ as e2e so the default suite skips them.

    Also applies flaky(reruns=1) to retry environmental failures (cold starts,
    BDA latency spikes, network blips). Skipped if the test already has a flaky
    marker (e.g. per-case reruns_override in expected.json).
    """
    for item in items:
        if _E2E_DIR in Path(item.fspath).parents:
            item.add_marker(pytest.mark.e2e)

            if Path(item.fspath).name == "test_e2e_preclassification_routing.py":
                item.add_marker(pytest.mark.e2e_routing)

            if not item.get_closest_marker("flaky"):
                item.add_marker(pytest.mark.flaky(reruns=1))


@pytest.fixture(scope="session")
def monkeypatch_session():
    mp = MonkeyPatch()
    yield mp
    mp.undo()


@pytest.fixture(scope="session")
def env_setup(reset_env: dict[str, str], monkeypatch_session: MonkeyPatch) -> None:
    for k in (
        "API_KEYS_TABLE_NAME",
        "API_KEYS_TENANT_INDEX_NAME",
        "AWS_REGION",
        "AWS_PROFILE",
        "AWS_ACCESS_KEY_ID",
        "AWS_SECRET_ACCESS_KEY",
        "AWS_SESSION_TOKEN",
        "DOCUMENTAI_DOCUMENT_METADATA_TABLE_NAME",
        "DOCUMENTAI_DOCUMENT_METADATA_JOB_ID_INDEX_NAME",
        "DOCUMENTAI_DOCUMENT_METADATA_TENANT_INDEX_NAME",
        "DOCUMENTAI_INPUT_LOCATION",
        "DOCUMENTAI_OUTPUT_LOCATION",
        "EXTRACTION_RULES_TABLE_NAME",
    ):
        if v := reset_env.get(k):
            monkeypatch_session.setenv(k, v)

    get_env_config.cache_clear()


def _make_api_key(tenant_id: str, key_name: str) -> tuple[str, str]:
    raw_key, _ = generate_api_key(
        api_key_name=key_name,
        environment="dev",
        tenant_id=tenant_id,
        created_by="e2e-suite",
    )
    return raw_key, _hash_key(raw_key)


def _make_client(base_url: str, api_key: str) -> Any:
    class Client:
        def __call__(
            self, method: str, path: str, expected_status: int = 200, **kwargs: Any
        ) -> requests.Response:
            return api_request(method, base_url, path, api_key, expected_status, **kwargs)

        def upload_and_wait(
            self, file_path: Path, timeout: int = 75, interval: int = 2
        ) -> dict[str, Any]:
            with file_path.open("rb") as f:
                r = self("POST", "/v1/documents", expected_status=202, files={"file": f})
            job_id = r.json()["jobId"]

            deadline = time.monotonic() + timeout
            while time.monotonic() < deadline:
                body = self("GET", f"/v1/documents/{job_id}").json()
                if body.get("responseCode") is not None:
                    return body
                time.sleep(interval)

            pytest.fail(f"job {job_id} did not complete within {timeout}s")

    return Client()


@pytest.fixture(scope="session")
def api_key(env_setup: None, e2e_tenant_id: str) -> Generator[str, None, None]:
    raw_key, key_hash = _make_api_key(e2e_tenant_id, f"e2e-{secrets.token_hex(4)}")
    try:
        yield raw_key
    finally:
        deactivate_api_key(key_hash)


@pytest.fixture(scope="session")
def base_url(reset_env):
    return reset_env.get("BASE_URL", "http://localhost:8000")


@pytest.fixture(scope="session")
def smoke_tenant(
    env_setup: None, jwt_client: Any, smoke_test_ids: SmokeTestIds
) -> Generator[str, None, None]:
    """Create the smoke tenant once for the session, shared across all smoke test modules."""
    jwt_client(
        "POST",
        "/v1/admin/tenants",
        expected_status=201,
        json={"tenant_id": smoke_test_ids.tenant_id, "display_name": "Smoke Test Tenant"},
    )
    try:
        yield smoke_test_ids.tenant_id
    finally:
        jwt_client("DELETE", f"/v1/admin/tenants/{smoke_test_ids.tenant_id}")


@pytest.fixture(scope="session")
def smoke_api_key(
    env_setup: None, smoke_test_ids: SmokeTestIds, smoke_tenant: str
) -> Generator[str, None, None]:
    raw_key, key_hash = _make_api_key(smoke_test_ids.tenant_id, f"smoke-{smoke_test_ids.suffix}")
    try:
        yield raw_key
    finally:
        deactivate_api_key(key_hash)


@pytest.fixture(scope="session")
def client(base_url, api_key):
    return _make_client(base_url, api_key)


@pytest.fixture(scope="session")
def smoke_client(base_url, smoke_api_key):
    return _make_client(base_url, smoke_api_key)


@pytest.fixture(scope="session", autouse=True)
def cleanup_smoke_tenant(smoke_test_ids):
    _wipe_test_tenant(smoke_test_ids.tenant_id)
    yield
    _wipe_test_tenant(smoke_test_ids.tenant_id)


@pytest.fixture(scope="session")
def _sweep_stale_e2e_users(env_setup: None, reset_env: dict[str, str]) -> None:
    """Delete e2e Cognito users orphaned by prior crashed runs.

    Looks for users with email matching 'e2e-admin-*@example.com' created
    more than 1 hour ago.
    """
    user_pool_id = reset_env.get("COGNITO_USER_POOL_ID")
    if not user_pool_id:
        return

    cognito = boto3.client("cognito-idp", region_name=reset_env.get("AWS_REGION", "us-east-1"))
    cutoff = datetime.now(UTC) - timedelta(hours=1)
    swept = 0

    paginator = cognito.get_paginator("list_users")
    for page in paginator.paginate(UserPoolId=user_pool_id, Filter='email ^= "e2e-admin-"'):
        for user in page["Users"]:
            if user["UserCreateDate"].replace(tzinfo=UTC) < cutoff:
                try:
                    cognito.admin_delete_user(UserPoolId=user_pool_id, Username=user["Username"])
                    swept += 1
                except Exception as e:
                    logger.warning(f"e2e: failed to sweep Cognito user {user['Username']}: {e}")

    if swept:
        logger.info(f"e2e: swept {swept} orphaned Cognito users")


@pytest.fixture(scope="session")
def jwt_client(_sweep_stale_e2e_users, base_url, reset_env):
    """Client fixture that authenticates via Cognito JWT instead of API key.

    Creates a temporary super-admin Cognito user for the session and deletes it
    on teardown. Requires COGNITO_USER_POOL_ID and COGNITO_CLIENT_ID in the
    environment (both present in .env.e2e). Skipped if either is missing.
    """
    user_pool_id = reset_env.get("COGNITO_USER_POOL_ID")
    client_id = reset_env.get("COGNITO_CLIENT_ID")

    if not (user_pool_id and client_id):
        pytest.skip("COGNITO_USER_POOL_ID / COGNITO_CLIENT_ID not set")

    region = reset_env.get("AWS_REGION", "us-east-1")
    cognito = boto3.client("cognito-idp", region_name=region)

    username = f"e2e-admin-{secrets.token_hex(4)}@example.com"
    password = secrets.token_urlsafe(16) + "!1Aa"

    try:
        cognito.admin_create_user(
            UserPoolId=user_pool_id,
            Username=username,
            UserAttributes=[
                {"Name": "email", "Value": username},
                {"Name": "email_verified", "Value": "true"},
            ],
            MessageAction="SUPPRESS",
        )
        cognito.admin_set_user_password(
            UserPoolId=user_pool_id, Username=username, Password=password, Permanent=True
        )
        cognito.admin_add_user_to_group(
            UserPoolId=user_pool_id, Username=username, GroupName="super-admin"
        )

        resp = cognito.initiate_auth(
            AuthFlow="USER_PASSWORD_AUTH",
            AuthParameters={"USERNAME": username, "PASSWORD": password},
            ClientId=client_id,
        )
        id_token = resp["AuthenticationResult"]["IdToken"]
        headers = {"Authorization": f"Bearer {id_token}"}

        class Client:
            def __init__(self, username: str) -> None:
                self.username = username

            def __call__(
                self, method: str, path: str, expected_status: int = 200, **kwargs: Any
            ) -> requests.Response:
                return api_request(
                    method,
                    base_url,
                    path,
                    expected_status=expected_status,
                    headers=headers,
                    **kwargs,
                )

        yield Client(username=username)
    finally:
        try:
            cognito.admin_delete_user(UserPoolId=user_pool_id, Username=username)
        except Exception as e:
            logger.warning(f"e2e: failed to delete Cognito user {username}: {e}")


@pytest.fixture(scope="session")
def delete_e2e_item_if_configured(reset_env):
    """DDB delete helper that respects E2E_KEEP_RECORDS for post-run inspection."""

    def _delete(table, key):
        if not reset_env.get("E2E_KEEP_RECORDS"):
            table.delete_item(Key=key)

    return _delete


@pytest.fixture(scope="session")
def lambda_client(reset_env):
    """Boto3 Lambda invoke wrapper for direct worker smoke tests.

    Requires LAMBDA_FUNCTION_PREFIX in the environment (e.g. docai-dev-123456789012).
    Fails the test if not set. Invokes synchronously and fails the test on FunctionError.
    """
    prefix = reset_env.get("LAMBDA_FUNCTION_PREFIX")
    if not prefix:
        pytest.fail("LAMBDA_FUNCTION_PREFIX not set - run 'make .env.e2e' first")

    region = reset_env.get("AWS_REGION", "us-east-1")
    lam = boto3.client("lambda", region_name=region)

    def invoke(worker: str, payload: dict[str, Any]) -> dict[str, Any]:
        resp = lam.invoke(
            FunctionName=f"{prefix}-{worker}",
            InvocationType="RequestResponse",
            Payload=json.dumps(payload).encode(),
        )
        if resp.get("FunctionError"):
            body = resp["Payload"].read().decode()
            pytest.fail(f"{worker} invocation error: {body}")
        return dict(json.loads(resp["Payload"].read()))

    return invoke


@pytest.fixture(scope="session")
def ephemeral_cognito_user(jwt_client, reset_env):
    """Create a bare (no group) Cognito user for write-permission tests, delete on teardown.

    Uses the runner's credentials directly - the API has no user-creation endpoint.
    Named e2e-ephemeral-* so _sweep_stale_e2e_users won't touch it (different prefix).
    """
    user_pool_id = reset_env.get("COGNITO_USER_POOL_ID")
    region = reset_env.get("AWS_REGION", "us-east-1")
    cognito = boto3.client("cognito-idp", region_name=region)

    username = f"e2e-ephemeral-{secrets.token_hex(4)}@example.com"
    try:
        cognito.admin_create_user(
            UserPoolId=user_pool_id,
            Username=username,
            UserAttributes=[
                {"Name": "email", "Value": username},
                {"Name": "email_verified", "Value": "true"},
            ],
            MessageAction="SUPPRESS",
        )
        yield username
    finally:
        try:
            cognito.admin_delete_user(UserPoolId=user_pool_id, Username=username)
        except cognito.exceptions.UserNotFoundException:
            pass  # test already deleted the user through the API
        except Exception as e:
            logger.warning(f"e2e: failed to delete ephemeral Cognito user {username}: {e}")


def _wipe_test_tenant(tenant_id: str) -> None:
    """Delete every document and S3 object owned by the given e2e tenant.

    Best-effort: logs warnings on individual failures rather than raising,
    so a partial cleanup doesn't break the test session.
    """
    if not os.environ.get("E2E_WIPE_TENANT"):
        logger.info("e2e wipe skipped - E2E_WIPE_TENANT not set")
        return

    if os.environ.get("E2E_KEEP_RECORDS"):
        logger.info("e2e wipe skipped - E2E_KEEP_RECORDS set")
        return

    cfg = get_env_config()
    table_name = cfg.documentai_document_metadata_table_name
    tenant_index_name = cfg.documentai_document_metadata_tenant_index_name
    input_location = cfg.documentai_input_location

    if not (table_name and tenant_index_name and input_location):
        logger.warning("e2e wipe skipped - required AWS config missing")
        return

    bucket, prefix = parse_s3_uri(input_location)
    s3 = boto3.client("s3")
    deleted_docs = 0
    deleted_objects = 0

    items = ddb_service.query_by_key(
        table_name, tenant_index_name, DocumentMetadata.TENANT_ID, tenant_id
    )

    for record in items:
        object_key = record.get(DocumentMetadata.FILE_NAME) or record.get("objectKey")
        if object_key:
            # Objects are stored under the tenant prefix; FILE_NAME is the bare key.
            tenant_object_key = f"{tenant_id}/{object_key}"
            s3_key = f"{prefix}/{tenant_object_key}" if prefix else tenant_object_key
            try:
                s3.delete_object(Bucket=bucket, Key=s3_key)
                deleted_objects += 1
            except Exception as e:
                logger.warning(f"e2e wipe: failed to delete s3://{bucket}/{s3_key}: {e}")

        try:
            ddb_service.delete_item(
                table_name,
                {DocumentMetadata.FILE_NAME: record[DocumentMetadata.FILE_NAME]},
            )
            deleted_docs += 1
        except Exception as e:
            logger.warning(
                f"e2e wipe: failed to delete doc {record.get(DocumentMetadata.FILE_NAME)}: {e}"
            )

    logger.info(f"e2e wipe: deleted {deleted_docs} doc records, {deleted_objects} s3 objects")

    # Extraction rules are seeded per-case (see payslip_extraction_rule in
    # test_app_documents_probes.py); sweep any left behind by a crashed run.
    if cfg.extraction_rules_table_name:
        from documentai_api.utils import extraction_rules

        for rule in extraction_rules.get_rules(tenant_id):
            document_type = rule.get("documentType")
            try:
                extraction_rules.delete_rule(tenant_id, document_type)
                logger.info(f"e2e wipe: deleted extraction rule {tenant_id}/{document_type}")
            except Exception as e:
                logger.warning(
                    f"e2e wipe: failed to delete extraction rule {tenant_id}/{document_type}: {e}"
                )


@pytest.fixture(scope="session", autouse=True)
def _sweep_stale_e2e_documents(_sweep_stale_e2e_keys, e2e_tenant_id):
    """Wipe this worker's e2e tenant before the run starts.

    Belt-and-suspenders - `cleanup_e2e_tenant` handles the happy path; this
    handles 'previous run crashed and left documents behind.'
    """
    _wipe_test_tenant(e2e_tenant_id)
    return


@pytest.fixture(scope="session", autouse=True)
def cleanup_e2e_tenant(e2e_tenant_id):
    """Delete every document this worker created in its e2e tenant."""
    yield
    _wipe_test_tenant(e2e_tenant_id)


@pytest.fixture(scope="session")
def compare_tenant_id() -> str | None:
    """The compare-{sub} tenant /v1/admin/extraction-compare writes to for this COMPARE_JWT.

    None when COMPARE_JWT isn't set - the extraction-compare e2e tests are skipped
    in that case, so there's nothing to clean up.
    """
    token = os.environ.get("COMPARE_JWT")
    if not token:
        return None

    claims = jwt.decode(token, options={"verify_signature": False})
    return f"compare-{claims.get('sub', 'unknown')}"


@pytest.fixture(scope="session", autouse=True)
def cleanup_compare_tenant(compare_tenant_id):
    """Wipe the compare-{sub} tenant used by /v1/admin/extraction-compare e2e tests.

    Sweeps before the run too (belt-and-suspenders for a previous run that
    crashed mid-session) and is a no-op when COMPARE_JWT isn't set.
    """
    if not compare_tenant_id:
        yield
        return

    _wipe_test_tenant(compare_tenant_id)
    yield
    _wipe_test_tenant(compare_tenant_id)


@pytest.fixture(scope="session", autouse=True)
def _ensure_multipage_flagging_enabled(monkeypatch_session):
    """Force FLAG_MULTIPLE_DOCUMENTS_IN_MULTIPAGE to true for the e2e session.

    Restores the original value (or deletes the parameter if it didn't exist)
    after the session. Ensures the 401 multipage test is not sensitive to
    whatever the flag is set to in the target environment.
    """
    get_env_config.cache_clear()
    config = get_env_config()

    if not config.ssm_prefix:
        yield
        return

    param = f"{config.ssm_prefix}/feature-flags/{FeatureFlags.FLAG_MULTIPLE_DOCUMENTS_IN_MULTIPAGE}"

    try:
        original = ssm_service.get_parameter(param)
    except Exception:
        original = None

    ssm_service.put_parameter(param, "true")
    get_cache().invalidate(f"ssm:{param}")

    try:
        yield
    finally:
        if original is not None:
            ssm_service.put_parameter(param, original)
        else:
            AWSClientFactory.get_ssm_client().delete_parameter(Name=param)

        get_cache().invalidate(f"ssm:{param}")


@pytest.fixture(scope="session", autouse=True)
def _sweep_stale_e2e_keys():
    """Delete e2e api keys orphaned by prior crashed runs.

    Runs once before any tests. Looks for keys named 'e2e-*' older than 1 hour.
    """
    table_name = get_env_config().api_keys_table_name
    if not table_name:
        return

    cutoff = (datetime.now(UTC) - timedelta(hours=1)).isoformat()
    swept = 0

    # API keys table is small - full scan is fine; no GSI on api_key_name
    items = ddb_service.scan(table_name)

    for record in items:
        name = record.get(ApiKeyRecord.API_KEY_NAME, "")
        created = record.get(ApiKeyRecord.CREATED_AT, "")
        if name.startswith("e2e-") and created and created < cutoff:
            ddb_service.delete_item(
                table_name,
                {ApiKeyRecord.KEY_HASH: record[ApiKeyRecord.KEY_HASH]},
            )
            swept += 1

    if swept:
        logger.info(f"e2e: swept {swept} orphaned api keys")
