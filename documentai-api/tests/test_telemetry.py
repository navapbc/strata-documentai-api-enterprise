from unittest.mock import patch

import pytest
from opentelemetry import trace
from opentelemetry.sdk.trace import TracerProvider


@pytest.fixture(autouse=True)
def reset_tracer_provider():
    """Reset the process-global TracerProvider before each test.

    opentelemetry-api uses a Once() guard (_TRACER_PROVIDER_SET_ONCE) that
    prevents set_tracer_provider() from firing more than once per process.
    Both _TRACER_PROVIDER and _TRACER_PROVIDER_SET_ONCE._done must be cleared
    so each test starts from a clean ProxyTracerProvider state.
    """
    yield
    import opentelemetry.trace as _trace

    _trace._TRACER_PROVIDER = None
    _trace._TRACER_PROVIDER_SET_ONCE._done = False


def test_setup_is_noop_when_disabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """setup() must not install a TracerProvider when OTEL_SDK_DISABLED=true."""
    monkeypatch.setenv("OTEL_SDK_DISABLED", "true")

    from documentai_api.telemetry import setup

    setup()

    assert type(trace.get_tracer_provider()).__name__ in (
        "ProxyTracerProvider",
        "NoOpTracerProvider",
    )


def test_setup_installs_provider_when_enabled(monkeypatch: pytest.MonkeyPatch) -> None:
    """setup() must install a real TracerProvider when OTEL_SDK_DISABLED=false."""
    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")

    with (
        patch("opentelemetry.instrumentation.fastapi.FastAPIInstrumentor.instrument"),
        patch("opentelemetry.exporter.otlp.proto.grpc.trace_exporter.OTLPSpanExporter"),
    ):
        from documentai_api.telemetry import setup

        setup()

    assert isinstance(trace.get_tracer_provider(), TracerProvider)


def test_setup_is_idempotent(monkeypatch: pytest.MonkeyPatch) -> None:
    """Calling setup() twice must not install a second provider or log a warning."""
    monkeypatch.setenv("OTEL_SDK_DISABLED", "false")
    monkeypatch.setenv("OTEL_EXPORTER_OTLP_ENDPOINT", "http://localhost:4317")

    with (
        patch(
            "opentelemetry.instrumentation.fastapi.FastAPIInstrumentor.instrument"
        ) as mock_instrument,
        patch("opentelemetry.exporter.otlp.proto.grpc.trace_exporter.OTLPSpanExporter"),
        patch("opentelemetry.trace.set_tracer_provider") as mock_set,
    ):
        from opentelemetry.sdk.trace import TracerProvider

        from documentai_api.telemetry import setup

        # First call sees ProxyTracerProvider (nothing set yet) → installs provider.
        # Second call sees TracerProvider (already set) → guard skips set_tracer_provider.
        with patch(
            "opentelemetry.trace.get_tracer_provider",
            side_effect=[trace.ProxyTracerProvider(), TracerProvider()],
        ):
            setup()
            setup()

    mock_set.assert_called_once()
    # FastAPI must still be instrumented when a provider already exists (the Lambda
    # case: ADOT sets the provider but disables its own fastapi instrumentation).
    assert mock_instrument.call_count == 2
