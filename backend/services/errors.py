"""
============================================================
Service Errors — framework-independent domain exceptions
============================================================
Services raise these instead of HTTP exceptions so the
business layer stays independent of FastAPI. main.py maps
them to HTTP responses with the matching status code.
============================================================
"""


class ServiceError(Exception):
    """Base class for expected, user-facing service failures."""

    status_code = 400

    def __init__(self, detail: str):
        super().__init__(detail)
        self.detail = detail


class InvalidInputError(ServiceError):
    """The request data is invalid (bad file, limit reached, ...)."""
    status_code = 400


class AccessDeniedError(ServiceError):
    """The resource belongs to another user."""
    status_code = 403


class NotFoundError(ServiceError):
    """The resource does not exist."""
    status_code = 404


class GoneError(ServiceError):
    """The resource existed but its data is no longer available."""
    status_code = 410


class ServerConfigError(ServiceError):
    """The server is missing something it needs (e.g. bundled files)."""
    status_code = 500
