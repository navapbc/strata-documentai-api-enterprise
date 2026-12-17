"""Daily usage digest send time, stored in SSM so admins can change it without a deploy."""

from __future__ import annotations

import json

from botocore.exceptions import ClientError
from pydantic import ValidationError

from documentai_api.config.env import get_env_config
from documentai_api.constants.email import UsageDigestDefaults
from documentai_api.logging import get_logger
from documentai_api.models.settings import UsageDigestSchedule
from documentai_api.services import ssm as ssm_service

logger = get_logger(__name__)


def default_schedule() -> UsageDigestSchedule:
    return UsageDigestSchedule(hour=UsageDigestDefaults.HOUR, timezone=UsageDigestDefaults.TIMEZONE)


def schedule_param_name() -> str | None:
    """SSM parameter holding the schedule, or None when SSM_PREFIX is not configured."""
    prefix = get_env_config().ssm_prefix
    return f"{prefix}/{UsageDigestDefaults.SCHEDULE_SSM_SUFFIX}" if prefix else None


def get_digest_schedule() -> UsageDigestSchedule:
    """The saved schedule, or the default when none is saved or the stored value is unreadable.

    Not cached: the API must show a saved change at once, and the job reads it once per run.
    Errors other than a missing parameter propagate.
    """
    param = schedule_param_name()
    if not param:
        return default_schedule()
    try:
        raw = ssm_service.get_parameter(param)
    except ClientError as e:
        if e.response["Error"]["Code"] == "ParameterNotFound":
            return default_schedule()
        raise
    try:
        return UsageDigestSchedule.model_validate(json.loads(raw))
    except (json.JSONDecodeError, ValidationError, TypeError):
        logger.warning(f"Stored usage digest schedule at {param} is invalid; using the default")
        return default_schedule()


def put_digest_schedule(schedule: UsageDigestSchedule) -> None:
    param = schedule_param_name()
    if not param:
        raise RuntimeError("SSM_PREFIX is not configured")
    ssm_service.put_parameter(param, schedule.model_dump_json())
