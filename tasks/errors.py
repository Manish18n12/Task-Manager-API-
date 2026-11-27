from rest_framework import status as http_status
from rest_framework.exceptions import NotFound, ParseError, ValidationError
from rest_framework.response import Response
from rest_framework.views import exception_handler


def error_response(code, message, details=None, status=http_status.HTTP_400_BAD_REQUEST):
    """Return a DRF Response matching the consistent error contract."""
    return Response(
        {
            'error': {
                'code': str(code),
                'message': str(message),
                'details': details if details is not None else [],
            }
        },
        status=status,
    )


def serializer_errors_to_details(serializer_errors):
    """Convert DRF serializer.errors into a flat list of {'field', 'issue'} dicts."""
    details = []

    def _collect(field_name, value):
        if isinstance(value, dict):
            for key, sub_val in value.items():
                next_field = f'{field_name}.{key}' if field_name else str(key)
                _collect(next_field, sub_val)
        elif isinstance(value, list):
            for item in value:
                if isinstance(item, (dict, list)):
                    _collect(field_name, item)
                else:
                    details.append({
                        'field': field_name or 'non_field_errors',
                        'issue': str(item),
                    })
        else:
            details.append({
                'field': field_name or 'non_field_errors',
                'issue': str(value),
            })

    if isinstance(serializer_errors, dict):
        for field, err in serializer_errors.items():
            _collect(str(field), err)
    elif isinstance(serializer_errors, list):
        _collect('non_field_errors', serializer_errors)
    elif serializer_errors is not None:
        details.append({'field': 'non_field_errors', 'issue': str(serializer_errors)})

    return details


def custom_exception_handler(exc, context):
    """Ensure any DRF-raised exception also conforms to the consistent error shape."""
    response = exception_handler(exc, context)
    if response is None:
        return None

    if isinstance(exc, ValidationError):
        return error_response(
            code='VALIDATION_ERROR',
            message='Validation failed',
            details=serializer_errors_to_details(response.data),
            status=response.status_code,
        )

    if isinstance(exc, NotFound):
        detail_msg = response.data.get('detail', 'Resource not found') if isinstance(response.data, dict) else str(exc)
        return error_response(
            code='NOT_FOUND',
            message='Resource not found',
            details=[{'field': 'detail', 'issue': str(detail_msg)}],
            status=http_status.HTTP_404_NOT_FOUND,
        )

    if isinstance(exc, ParseError):
        return error_response(
            code='INVALID_JSON',
            message='Malformed request body',
            details=[{'field': 'body', 'issue': str(exc)}],
            status=http_status.HTTP_400_BAD_REQUEST,
        )

    default_code = getattr(exc, 'default_code', 'ERROR')
    code = str(default_code).upper()
    detail_msg = response.data.get('detail', str(exc)) if isinstance(response.data, dict) else str(exc)
    return error_response(
        code=code,
        message=str(detail_msg),
        details=[{'field': 'detail', 'issue': str(detail_msg)}],
        status=response.status_code,
    )
