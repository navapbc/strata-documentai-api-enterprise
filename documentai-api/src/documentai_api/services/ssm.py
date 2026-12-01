"""SSM Parameter Store service methods."""

import contextlib

from documentai_api.services.aws_client_factory import AWSClientFactory


def get_parameter(name: str) -> str:
    """Get SSM parameter value."""
    response = AWSClientFactory.get_ssm_client().get_parameter(Name=name)
    return response["Parameter"]["Value"]


def put_parameter(name: str, value: str) -> None:
    """Set SSM parameter value (String type, overwrite)."""
    AWSClientFactory.get_ssm_client().put_parameter(
        Name=name, Value=value, Type="String", Overwrite=True
    )


def delete_parameter(name: str) -> None:
    """Delete an SSM parameter. A parameter that does not exist is treated as already deleted."""
    client = AWSClientFactory.get_ssm_client()
    with contextlib.suppress(client.exceptions.ParameterNotFound):
        client.delete_parameter(Name=name)
