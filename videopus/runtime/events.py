"""Optional UI notifications; absent for normal CLI and evaluation runs."""
import logging


def emit_event(config: dict, event: str, **payload) -> None:
    callback = config.get("_event_callback")
    if callable(callback):
        try:
            callback(event, payload)
        except Exception:
            logging.getLogger(__name__).warning("Workbench notification failed", exc_info=True)
