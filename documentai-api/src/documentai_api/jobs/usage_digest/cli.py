"""CLI entry point for the daily usage digest."""

import json
import re
from typing import Annotated

import typer

import documentai_api.logging
from documentai_api.constants.email import DigestFrequency
from documentai_api.constants.patterns import EMAIL_PATTERN

app = typer.Typer()


@app.command()
def cli(
    respect_schedule: bool = typer.Option(
        False,
        "--respect-schedule",
        help="Send only if due and not yet sent, like the hourly Lambda. "
        "By default a manual run sends now, even if already sent.",
    ),
    date: str | None = typer.Option(
        None,
        "--date",
        help="Completed UTC day to send (YYYY-MM-DD) instead of yesterday; always sends now.",
    ),
    frequency: Annotated[
        DigestFrequency | None,
        typer.Option(
            "--frequency",
            help="Test send: which digest to build (daily, weekly or monthly) for the period "
            "ending on the digest date. Requires --to.",
        ),
    ] = None,
    to: Annotated[
        str | None,
        typer.Option(
            "--to",
            help="Test send: email only this address, ignoring the recipient list, the send "
            "time and the sent markers.",
        ),
    ] = None,
) -> None:
    """Send the usage digest for the previous UTC day, or for --date."""
    from documentai_api.jobs.usage_digest.main import main, parse_digest_date

    if date is not None:
        if respect_schedule:
            raise typer.BadParameter("--date always sends now; drop --respect-schedule")
        try:
            date = parse_digest_date(date)
        except ValueError as e:
            raise typer.BadParameter(str(e), param_hint="--date") from None

    if frequency is not None and to is None:
        raise typer.BadParameter("--frequency is a test send; also pass --to", param_hint="--to")
    if to is not None:
        if respect_schedule:
            raise typer.BadParameter("--to always sends now; drop --respect-schedule")
        if not re.fullmatch(EMAIL_PATTERN, to):
            raise typer.BadParameter(f"not an email address: {to!r}", param_hint="--to")

    with documentai_api.logging.init(__package__):
        result = main(force=not respect_schedule, date=date, frequency=frequency, to=to)
        typer.echo(json.dumps(result, indent=2))


if __name__ == "__main__":
    app()
