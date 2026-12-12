from django.core.exceptions import ValidationError as DjangoValidationError
from rest_framework import status
from rest_framework.exceptions import APIException
from rest_framework.views import exception_handler


class BusinessRuleError(APIException):
    """Raised when a domain validation or business rule fails (HTTP 400)."""

    status_code = status.HTTP_400_BAD_REQUEST
    default_detail = "Business rule violation."
    default_code = "business_rule_error"


class ForbiddenActionError(APIException):
    """Raised when an authenticated actor lacks permission for an action (HTTP 403)."""

    status_code = status.HTTP_403_FORBIDDEN
    default_detail = "You do not have permission to perform this action."
    default_code = "forbidden_action"


class ConflictError(APIException):
    """Raised on resource or scheduling conflicts (HTTP 409)."""

    status_code = status.HTTP_409_CONFLICT
    default_detail = "Resource conflict."
    default_code = "conflict"


def custom_exception_handler(exc, context):
    """Normalize domain exceptions and Django ValidationError into DRF responses."""
    if isinstance(exc, DjangoValidationError):
        detail = exc.message_dict if hasattr(exc, "message_dict") else exc.messages
        exc = BusinessRuleError(detail=detail)
    return exception_handler(exc, context)
