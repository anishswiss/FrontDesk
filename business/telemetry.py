"""
OpenTelemetry setup for the bot. Everything here is optional and fails soft: if tracing is
not configured, or a package is missing, calls run exactly as before.

Choose a destination with environment variables:
  APPLICATIONINSIGHTS_CONNECTION_STRING   send traces to Azure Application Insights
  OTEL_CONSOLE=1                          print spans to the terminal (local debugging)
With neither set, tracing is off.

Azure needs the `azure-monitor-opentelemetry-exporter` package (see requirements.txt).
"""
import os
from contextlib import nullcontext

from loguru import logger

try:
    from opentelemetry import trace
except ImportError:          # tracing simply stays off
    trace = None


def setup_telemetry(service_name: str = "frontdesk") -> bool:
    """Configure Pipecat's tracing once at startup. Returns True if tracing is on."""
    conn_str = os.getenv("APPLICATIONINSIGHTS_CONNECTION_STRING")
    console = os.getenv("OTEL_CONSOLE") == "1"
    if not conn_str and not console:
        return False
    try:
        from pipecat.utils.tracing.setup import is_tracing_available, setup_tracing
        if not is_tracing_available():
            logger.warning("Tracing requested but opentelemetry-sdk is not installed")
            return False
        exporter = None
        if conn_str:
            from azure.monitor.opentelemetry.exporter import AzureMonitorTraceExporter
            exporter = AzureMonitorTraceExporter(connection_string=conn_str)
        ok = setup_tracing(service_name, exporter=exporter, console_export=console)
        logger.info(f"Tracing {'enabled' if ok else 'setup failed'} "
                    f"({'azure' if exporter else 'console'})")
        return bool(ok)
    except Exception as e:   # a tracing problem must never stop the bot from starting
        logger.error(f"Tracing disabled: {e!r}")
        return False


def call_span(name: str, attributes: dict | None = None):
    """Context manager: one span around a whole call (a no-op if tracing is unavailable)."""
    if trace is None:
        return nullcontext()
    return trace.get_tracer("frontdesk").start_as_current_span(name, attributes=attributes or {})


def add_event(name: str, attributes: dict | None = None) -> None:
    """Mark a point on the current call's timeline (e.g. 'caller_spoke')."""
    if trace is None:
        return
    try:
        trace.get_current_span().add_event(name, attributes or {})
    except Exception:
        pass
