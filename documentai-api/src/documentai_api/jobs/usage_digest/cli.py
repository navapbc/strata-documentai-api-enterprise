"""CLI entry point for the daily usage digest."""

import json

import typer

import documentai_api.logging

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
) -> None:
    """Send the daily usage digest for the previous UTC day, or for --date."""
    from documentai_api.jobs.usage_digest.main import main, parse_digest_date

    if date is not None:
        if respect_schedule:
            raise typer.BadParameter("--date always sends now; drop --respect-schedule")
        try:
            date = parse_digest_date(date)
        except ValueError as e:
            raise typer.BadParameter(str(e), param_hint="--date") from None

    with documentai_api.logging.init(__package__):
        result = main(force=not respect_schedule, date=date)
        typer.echo(json.dumps(result, indent=2))


if __name__ == "__main__":
    app()
