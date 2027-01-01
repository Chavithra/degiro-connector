from typing import Any


class DeGiroError(Exception):
    """Base exception for all DEGIRO connector errors."""


class MaintenanceError(DeGiroError):
    """Exception raised when DEGIRO is in maintenance mode."""

    def __init__(self, message: str, error_details: Any = None) -> None:
        super().__init__(message)
        self.error_details = error_details


class DeGiroAuthError(DeGiroError):
    """Exception raised for authentication or authorization failures."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        response_text: str = "",
        error_details: Any = None,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.response_text = response_text
        self.error_details = error_details


class CaptchaRequiredError(DeGiroAuthError):
    """Exception raised when DEGIRO requires a captcha."""

    def __init__(
        self,
        message: str,
        error_details: Any = None,
        *,
        status_code: int | None = None,
        response_text: str = "",
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            response_text=response_text,
            error_details=error_details,
        )


class SessionExpiredError(DeGiroAuthError):
    """Exception raised when a DEGIRO session is missing, expired, or rejected."""


class TwoFactorRequiredError(DeGiroAuthError):
    """Exception raised when login requires a 2FA OTP code."""

    def __init__(
        self,
        message: str,
        error_details: Any = None,
        *,
        status_code: int | None = None,
        response_text: str = "",
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            response_text=response_text,
            error_details=error_details,
        )


class InAppApprovalRequiredError(DeGiroAuthError):
    """Exception raised when login requires approval in the DEGIRO app."""

    def __init__(
        self,
        message: str,
        *,
        in_app_token: str | None = None,
        status_code: int | None = None,
        response_text: str = "",
        error_details: Any = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            response_text=response_text,
            error_details=error_details,
        )
        self.in_app_token = in_app_token


class InAppApprovalPendingError(DeGiroAuthError):
    """Exception raised while waiting for in-app login approval."""


class DeGiroHTTPError(DeGiroError):
    """Exception raised for non-2xx HTTP responses other than 401."""

    def __init__(
        self,
        status_code: int,
        url: str,
        response_text: str = "",
        message: str | None = None,
    ) -> None:
        detail = message or f"HTTP {status_code} for {url}"
        super().__init__(detail)
        self.status_code = status_code
        self.url = url
        self.response_text = response_text


class DeGiroValidationError(DeGiroError):
    """Exception raised when an API response fails JSON or schema validation."""

    def __init__(
        self,
        raw_data: Any,
        cause: Exception,
        message: str | None = None,
    ) -> None:
        detail = message or f"Response validation failed: {cause}"
        super().__init__(detail)
        self.raw_data = raw_data
        self.cause = cause


class DeGiroTransportError(DeGiroError):
    """Exception raised for network/transport-layer failures."""

    def __init__(self, message: str, cause: Exception | None = None) -> None:
        super().__init__(message)
        self.cause = cause


class OperationNotAllowedError(DeGiroError):
    """Exception raised when an operation is blocked by GuardedTransport."""

    def __init__(self, operation: str | None, url: str) -> None:
        op_label = operation if operation is not None else "<raw>"
        super().__init__(f"Operation not allowed: {op_label} ({url})")
        self.operation = operation
        self.url = url
