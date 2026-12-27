"""Safe error messages: the text of expected errors is shown, never that of internal errors."""
from flask import current_app, g, has_request_context

GENERIC = "An internal error occurred."


def safe_message(exc):
    """Validation errors (ValueError, FileImportError...): message as is. Others: generic message + trace in the logs."""
    if isinstance(exc, ValueError) or type(exc).__name__ in {"FileImportError", "Problem"}:
        return str(exc)
    current_app.logger.exception("Unexpected error")
    ref = g.get("request_id") if has_request_context() else None
    return GENERIC + (f" (reference {ref})" if ref else "")
