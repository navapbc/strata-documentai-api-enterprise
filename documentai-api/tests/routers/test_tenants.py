"""Tests for tenant admin endpoints."""

from decimal import Decimal
from typing import Any

import pytest

from documentai_api.schemas.tenant_request_counts import TenantRequestCountRecord
from documentai_api.schemas.tenants import TenantRecord
from documentai_api.utils.dates import get_month_prefix, get_today_iso
from tests.helpers.fixtures.claims import SUPER_ADMIN, TENANT_ADMIN, make_claims, override_jwt

URL = "/v1/admin/tenants"


@pytest.fixture(autouse=True)
def _disable_auth(disable_auth):
    pass


@pytest.fixture(autouse=True)
def _super_admin_jwt():
    override_jwt(make_claims(groups=[SUPER_ADMIN]))
    return


def _seed_tenant(
    tenants_table: Any,
    tenant_id: str,
    max_per_day: int | None = None,
    max_per_month: int | None = None,
) -> None:
    item = {
        TenantRecord.TENANT_ID: tenant_id,
        TenantRecord.DISPLAY_NAME: "Test Tenant",
        TenantRecord.IS_ACTIVE: True,
    }

    if max_per_day is not None:
        item[TenantRecord.MAX_WRITES_PER_DAY] = max_per_day

    if max_per_month is not None:
        item[TenantRecord.MAX_WRITES_PER_MONTH] = max_per_month

    tenants_table.put_item(Item=item)


def _seed_counts(counts_table: Any, tenant_id: str, date: str, count: int) -> None:
    counts_table.put_item(
        Item={
            TenantRequestCountRecord.TENANT_ID: tenant_id,
            TenantRequestCountRecord.DATE: date,
            TenantRequestCountRecord.COUNT: Decimal(count),
        }
    )


# =============================================================================
# CRUD
# =============================================================================


def test_create_tenant(api_client, tenants_table):
    response = api_client.post(URL, json={"tenant_id": "t1", "display_name": "Tenant One"})
    assert response.status_code == 201
    data = response.json()
    assert data["tenantId"] == "t1"
    assert data["displayName"] == "Tenant One"
    assert data["isActive"] is True


def test_create_tenant_duplicate_returns_409(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "Tenant One"})
    response = api_client.post(URL, json={"tenant_id": "t1", "display_name": "Duplicate"})
    assert response.status_code == 409


def test_create_tenant_with_write_limits(api_client, tenants_table):
    response = api_client.post(
        URL,
        json={
            "tenant_id": "t1",
            "display_name": "T1",
            "max_writes_per_day": 100,
            "max_writes_per_month": 2000,
        },
    )

    assert response.status_code == 201
    data = response.json()
    assert data["maxWritesPerDay"] == 100
    assert data["maxWritesPerMonth"] == 2000


@pytest.mark.parametrize(
    ("max_per_day", "max_per_month", "expected_http_response_code"),
    [
        (500, 100, 422),
        (101, 100, 422),
        (100, 100, 201),
        (99, 100, 201),
    ],
)
def test_create_tenant_write_limit_validation(
    api_client, tenants_table, max_per_day, max_per_month, expected_http_response_code
):
    response = api_client.post(
        URL,
        json={
            "tenant_id": "t1",
            "display_name": "T1",
            "max_writes_per_day": max_per_day,
            "max_writes_per_month": max_per_month,
        },
    )
    assert response.status_code == expected_http_response_code


def test_list_tenants(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "One"})
    api_client.post(URL, json={"tenant_id": "t2", "display_name": "Two"})
    response = api_client.get(URL)
    assert response.status_code == 200
    assert response.json()["count"] == 2


def test_list_tenants_sorted_by_tenant_id(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "z-tenant", "display_name": "Tenant Z"})
    api_client.post(URL, json={"tenant_id": "a-tenant", "display_name": "Tenant A"})
    api_client.post(URL, json={"tenant_id": "b-tenant", "display_name": "Tenant B"})
    response = api_client.get(URL)
    assert response.status_code == 200
    assert [t["tenantId"] for t in response.json()["tenants"]] == [
        "a-tenant",
        "b-tenant",
        "z-tenant",
    ]


def test_get_tenant(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "One"})
    response = api_client.get(f"{URL}/t1")
    assert response.status_code == 200
    assert response.json()["tenantId"] == "t1"


def test_get_tenant_not_found(api_client, tenants_table):
    response = api_client.get(f"{URL}/nonexistent")
    assert response.status_code == 404


def test_update_tenant(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "Old"})
    response = api_client.patch(f"{URL}/t1", json={"display_name": "New"})
    assert response.status_code == 200
    assert response.json()["displayName"] == "New"


def test_update_tenant_write_limits(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "T1"})
    response = api_client.patch(f"{URL}/t1", json={"max_writes_per_day": 50})
    assert response.status_code == 200
    assert response.json()["maxWritesPerDay"] == 50


@pytest.mark.parametrize(
    ("max_per_day", "max_per_month", "expected_http_response_code"),
    [
        (500, 100, 422),
        (101, 100, 422),
        (100, 100, 200),
        (99, 100, 200),
    ],
)
def test_update_tenant_write_limit_validation(
    api_client, tenants_table, max_per_day, max_per_month, expected_http_response_code
):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "T1"})
    response = api_client.patch(
        f"{URL}/t1",
        json={"max_writes_per_day": max_per_day, "max_writes_per_month": max_per_month},
    )
    assert response.status_code == expected_http_response_code


@pytest.mark.parametrize(
    ("max_per_day", "expected_http_response_code"), [(500, 422), (101, 422), (100, 200), (99, 200)]
)
def test_update_tenant_day_against_existing_month(
    api_client, tenants_table, max_per_day, expected_http_response_code
):
    """Setting day alone validates against the stored month limit."""
    _seed_tenant(tenants_table, "t1", max_per_month=100)
    response = api_client.patch(f"{URL}/t1", json={"max_writes_per_day": max_per_day})
    assert response.status_code == expected_http_response_code


@pytest.mark.parametrize(
    ("max_per_month", "expected_http_response_code"),
    [(100, 422), (499, 422), (500, 200), (501, 200)],
)
def test_update_tenant_month_against_existing_day(
    api_client, tenants_table, max_per_month, expected_http_response_code
):
    """Setting month alone validates against the stored day limit."""
    _seed_tenant(tenants_table, "t1", max_per_day=500)
    response = api_client.patch(f"{URL}/t1", json={"max_writes_per_month": max_per_month})
    assert response.status_code == expected_http_response_code


def test_update_tenant_write_limit_omitted_leaves_unchanged(api_client, tenants_table):
    """Omitting a quota field leaves the existing value unchanged."""
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "T1", "max_writes_per_day": 100})
    response = api_client.patch(f"{URL}/t1", json={"display_name": "Updated"})
    assert response.status_code == 200
    assert response.json()["maxWritesPerDay"] == 100


def test_update_tenant_write_limit_null_clears_limit(api_client, tenants_table):
    """Passing null for a quota field removes the limit entirely."""
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "T1", "max_writes_per_day": 100})
    response = api_client.patch(f"{URL}/t1", json={"max_writes_per_day": None})
    assert response.status_code == 200
    assert response.json()["maxWritesPerDay"] is None


def test_update_tenant_disabled_blueprint_list_set(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "T1"})
    response = api_client.patch(f"{URL}/t1", json={"disabled_blueprint_list": ["w2", "1099"]})
    assert response.status_code == 200
    assert response.json()["disabledBlueprintList"] == ["w2", "1099"]


def test_update_tenant_disabled_blueprint_list_cleared(api_client, tenants_table):
    """Passing [] removes the list entirely."""
    _seed_tenant(tenants_table, "t1")
    api_client.patch(f"{URL}/t1", json={"disabled_blueprint_list": ["w2"]})
    response = api_client.patch(f"{URL}/t1", json={"disabled_blueprint_list": []})
    assert response.status_code == 200
    assert response.json()["disabledBlueprintList"] is None


def test_update_tenant_disabled_blueprint_list_omitted_leaves_unchanged(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "T1"})
    api_client.patch(f"{URL}/t1", json={"disabled_blueprint_list": ["w2"]})
    response = api_client.patch(f"{URL}/t1", json={"display_name": "Updated"})
    assert response.status_code == 200
    assert response.json()["disabledBlueprintList"] == ["w2"]


def test_delete_tenant(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "T1"})
    response = api_client.delete(f"{URL}/t1")
    assert response.status_code == 200
    assert response.json()["deleted"] is True


def test_delete_tenant_not_found(api_client, tenants_table):
    response = api_client.delete(f"{URL}/nonexistent")
    assert response.status_code == 404


def test_tenant_admin_cannot_set_quota_field(api_client, tenants_table):
    """Tenant-admin setting a quota field returns 403."""
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "T1"})
    override_jwt(make_claims(groups=[TENANT_ADMIN], tenant_id="t1"))
    response = api_client.patch(f"{URL}/t1", json={"max_writes_per_day": 50})
    assert response.status_code == 403


def test_tenant_admin_cannot_clear_quota_field(api_client, tenants_table):
    """Tenant-admin clearing a quota field returns 403."""
    _seed_tenant(tenants_table, "t1", max_per_day=100)
    override_jwt(make_claims(groups=[TENANT_ADMIN], tenant_id="t1"))
    response = api_client.patch(f"{URL}/t1", json={"max_writes_per_day": None})
    assert response.status_code == 403


# =============================================================================
# GET /{tenant_id}/request-counts
# =============================================================================


def test_request_counts_empty(api_client, tenants_table, tenant_request_counts_table):
    _seed_tenant(tenants_table, "t1")
    response = api_client.get(f"{URL}/t1/request-counts")
    assert response.status_code == 200
    data = response.json()
    assert data["tenantId"] == "t1"
    assert data["monthlyTotal"] == 0
    assert data["daily"] == []


def test_request_counts_current_month_default(
    api_client, tenants_table, tenant_request_counts_table
):
    today = get_today_iso()
    _seed_tenant(tenants_table, "t1")
    _seed_counts(tenant_request_counts_table, "t1", today, 5)
    response = api_client.get(f"{URL}/t1/request-counts")
    assert response.status_code == 200
    data = response.json()
    assert data["month"] == get_month_prefix(today)
    assert data["monthlyTotal"] == 5
    assert len(data["daily"]) == 1
    assert data["daily"][0] == {"date": today, "count": 5}


def test_request_counts_sums_multiple_days(api_client, tenants_table, tenant_request_counts_table):
    today = get_today_iso()
    month = get_month_prefix(today)
    _seed_tenant(tenants_table, "t1")
    _seed_counts(tenant_request_counts_table, "t1", f"{month}-01", 10)
    _seed_counts(tenant_request_counts_table, "t1", f"{month}-02", 7)
    response = api_client.get(f"{URL}/t1/request-counts")
    assert response.status_code == 200
    data = response.json()
    assert data["monthlyTotal"] == 17
    assert len(data["daily"]) == 2


def test_request_counts_explicit_month(api_client, tenants_table, tenant_request_counts_table):
    _seed_tenant(tenants_table, "t1")
    _seed_counts(tenant_request_counts_table, "t1", "2025-03-15", 3)
    response = api_client.get(f"{URL}/t1/request-counts?month=2025-03")
    assert response.status_code == 200
    data = response.json()
    assert data["month"] == "2025-03"
    assert data["monthlyTotal"] == 3
    assert data["daily"][0]["date"] == "2025-03-15"


def test_request_counts_excludes_other_months(
    api_client, tenants_table, tenant_request_counts_table
):
    _seed_tenant(tenants_table, "t1")
    _seed_counts(tenant_request_counts_table, "t1", "2025-03-01", 10)
    _seed_counts(tenant_request_counts_table, "t1", "2025-04-01", 99)
    response = api_client.get(f"{URL}/t1/request-counts?month=2025-03")
    assert response.status_code == 200
    data = response.json()
    assert data["monthlyTotal"] == 10
    assert len(data["daily"]) == 1


def test_request_counts_daily_sorted_by_date(
    api_client, tenants_table, tenant_request_counts_table
):
    _seed_tenant(tenants_table, "t1")
    _seed_counts(tenant_request_counts_table, "t1", "2025-03-10", 1)
    _seed_counts(tenant_request_counts_table, "t1", "2025-03-02", 2)
    _seed_counts(tenant_request_counts_table, "t1", "2025-03-20", 3)
    response = api_client.get(f"{URL}/t1/request-counts?month=2025-03")
    assert response.status_code == 200
    dates = [d["date"] for d in response.json()["daily"]]
    assert dates == sorted(dates)


# =============================================================================
# Hide sensitive data masking
# =============================================================================


def test_list_tenants_hide_sensitive_data_masks_display_name(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "Acme Corp"})
    response = api_client.get(URL, headers={"X-Hide-Sensitive-Data": "true"})
    assert response.status_code == 200
    assert response.json()["tenants"][0]["displayName"] != "Acme Corp"


def test_list_tenants_no_hide_sensitive_data_preserves_display_name(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "Acme Corp"})
    response = api_client.get(URL)
    assert response.status_code == 200
    assert response.json()["tenants"][0]["displayName"] == "Acme Corp"


def test_get_tenant_hide_sensitive_data_masks_display_name(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "Acme Corp"})
    response = api_client.get(f"{URL}/t1", headers={"X-Hide-Sensitive-Data": "true"})
    assert response.status_code == 200
    assert response.json()["displayName"] != "Acme Corp"


def test_get_tenant_hide_sensitive_data_masks_primary_contact(api_client, tenants_table):
    api_client.post(
        URL,
        json={"tenant_id": "t1", "display_name": "Acme Corp", "primary_contact": "real@acme.com"},
    )
    response = api_client.get(f"{URL}/t1", headers={"X-Hide-Sensitive-Data": "true"})
    assert response.status_code == 200
    assert response.json()["primaryContact"] != "real@acme.com"


def test_demo_masking_is_deterministic(api_client, tenants_table):
    api_client.post(URL, json={"tenant_id": "t1", "display_name": "Acme Corp"})
    r1 = api_client.get(f"{URL}/t1", headers={"X-Hide-Sensitive-Data": "true"}).json()[
        "displayName"
    ]
    r2 = api_client.get(f"{URL}/t1", headers={"X-Hide-Sensitive-Data": "true"}).json()[
        "displayName"
    ]
    assert r1 == r2
