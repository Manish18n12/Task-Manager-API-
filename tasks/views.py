import json
from datetime import date

from django.db import transaction
from django_filters.rest_framework import DjangoFilterBackend
from rest_framework import filters, status, viewsets
from rest_framework.decorators import action
from rest_framework.response import Response

from .ai import MissingLLMAPIKeyError, break_down_task, parse_task_text
from .errors import error_response, serializer_errors_to_details
from .models import Task
from .serializers import TaskSerializer

# Module-level in-memory idempotency store:
# { key: {"body": <canonical_request_body>, "response": <response_payload>, "status": <int>} }
IDEMPOTENCY_STORE = {}

VALID_PRIORITIES = {Task.PRIORITY_LOW, Task.PRIORITY_MEDIUM, Task.PRIORITY_HIGH}


def _canonical_body(request):
    """Build a deterministic representation of endpoint + request body for idempotency checks."""
    try:
        data = request.data
    except Exception:
        data = None
    payload = {'path': request.path, 'data': data}
    return json.dumps(payload, sort_keys=True, default=str)


def _check_idempotency(request):
    """
    Inspect the optional Idempotency-Key header.

    Returns:
        (key, canonical_body, early_response_or_None)
    """
    raw_key = request.headers.get('Idempotency-Key')
    if not raw_key or not raw_key.strip():
        return None, None, None

    key = raw_key.strip()
    body_fingerprint = _canonical_body(request)
    existing = IDEMPOTENCY_STORE.get(key)
    if existing is None:
        return key, body_fingerprint, None

    if existing['body'] == body_fingerprint:
        return key, body_fingerprint, Response(existing['response'], status=existing['status'])

    return key, body_fingerprint, error_response(
        code='IDEMPOTENCY_CONFLICT',
        message='Idempotency-Key already used with a different request body',
        details=[{'field': 'Idempotency-Key', 'issue': 'request body does not match original request'}],
        status=status.HTTP_422_UNPROCESSABLE_ENTITY,
    )


def _store_idempotency(key, body_fingerprint, response_data, status_code):
    """Store successful idempotent responses only (2xx)."""
    if key and 200 <= status_code < 300:
        IDEMPOTENCY_STORE[key] = {
            'body': body_fingerprint,
            'response': response_data,
            'status': status_code,
        }


class TaskViewSet(viewsets.ModelViewSet):
    queryset = Task.objects.all()
    serializer_class = TaskSerializer
    filter_backends = [DjangoFilterBackend, filters.SearchFilter, filters.OrderingFilter]
    filterset_fields = ['completed', 'priority']
    search_fields = ['title', 'description']
    ordering_fields = ['created_at', 'updated_at', 'due_date', 'priority', 'title', 'completed']
    ordering = ['-created_at', '-id']

    def _get_task_or_error(self, pk):
        try:
            task = Task.objects.get(pk=pk)
            return task, None
        except (Task.DoesNotExist, ValueError, TypeError):
            return None, error_response(
                code='NOT_FOUND',
                message='Task not found',
                details=[{'field': 'id', 'issue': f"Task with id '{pk}' was not found"}],
                status=status.HTTP_404_NOT_FOUND,
            )

    def retrieve(self, request, pk=None, *args, **kwargs):
        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err
        serializer = self.get_serializer(task)
        return Response(serializer.data, status=status.HTTP_200_OK)

    def create(self, request, *args, **kwargs):
        key, body_fp, early_resp = _check_idempotency(request)
        if early_resp is not None:
            return early_resp

        if not isinstance(request.data, dict):
            return error_response(
                code='VALIDATION_ERROR',
                message='Validation failed',
                details=[{'field': 'non_field_errors', 'issue': 'request body must be a JSON object'}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = self.get_serializer(data=request.data)
        if not serializer.is_valid():
            return error_response(
                code='VALIDATION_ERROR',
                message='Validation failed',
                details=serializer_errors_to_details(serializer.errors),
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer.save()
        _store_idempotency(key, body_fp, serializer.data, status.HTTP_201_CREATED)
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    def update(self, request, pk=None, *args, **kwargs):
        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err

        if not isinstance(request.data, dict):
            return error_response(
                code='VALIDATION_ERROR',
                message='Validation failed',
                details=[{'field': 'non_field_errors', 'issue': 'request body must be a JSON object'}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        partial = kwargs.pop('partial', False)
        serializer = self.get_serializer(task, data=request.data, partial=partial)
        if not serializer.is_valid():
            return error_response(
                code='VALIDATION_ERROR',
                message='Validation failed',
                details=serializer_errors_to_details(serializer.errors),
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer.save()
        return Response(serializer.data, status=status.HTTP_200_OK)

    def destroy(self, request, pk=None, *args, **kwargs):
        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err
        task.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)

    @action(detail=False, methods=['post'], url_path='from-text')
    def from_text(self, request):
        key, body_fp, early_resp = _check_idempotency(request)
        if early_resp is not None:
            return early_resp

        if not isinstance(request.data, dict):
            return error_response(
                code='VALIDATION_ERROR',
                message='Validation failed',
                details=[{'field': 'text', 'issue': 'request body must be a JSON object'}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        text = request.data.get('text')
        if not isinstance(text, str) or not text.strip():
            return error_response(
                code='VALIDATION_ERROR',
                message='Validation failed',
                details=[{'field': 'text', 'issue': 'must not be empty'}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            parsed = parse_task_text(text, date.today())
        except MissingLLMAPIKeyError as exc:
            return error_response(
                code='LLM_API_KEY_MISSING',
                message='LLM API key is not configured',
                details=[{'field': 'LLM_API_KEY', 'issue': str(exc)}],
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except Exception as exc:
            return error_response(
                code='PARSER_ERROR',
                message='Failed to parse task text',
                details=[{'field': 'text', 'issue': str(exc)}],
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not isinstance(parsed, dict):
            return error_response(
                code='AI_OUTPUT_INVALID',
                message='Parser returned invalid structure',
                details=[{'field': 'parser', 'issue': 'expected a dictionary from parse_task_text'}],
                status=status.HTTP_502_BAD_GATEWAY,
            )

        serializer = self.get_serializer(data=parsed)
        if not serializer.is_valid():
            return error_response(
                code='AI_OUTPUT_INVALID',
                message='Parser output failed validation',
                details=serializer_errors_to_details(serializer.errors),
                status=status.HTTP_502_BAD_GATEWAY,
            )

        serializer.save()
        response_data = dict(serializer.data)
        if parsed.get('recurrence') is not None:
            response_data['recurrence'] = parsed['recurrence']

        _store_idempotency(key, body_fp, response_data, status.HTTP_201_CREATED)
        return Response(response_data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['get', 'post'], url_path='subtasks')
    def subtasks(self, request, pk=None):
        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err

        if request.method == 'GET':
            serializer = self.get_serializer(task.subtasks.all(), many=True)
            return Response(serializer.data, status=status.HTTP_200_OK)

        if task.parent_id is not None:
            return error_response(
                code='SUBTASK_DEPTH_ERROR',
                message='Cannot add subtask to a subtask',
                details=[{'field': 'parent', 'issue': 'a task that is itself a subtask cannot have subtasks'}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        if not isinstance(request.data, dict):
            return error_response(
                code='VALIDATION_ERROR',
                message='Validation failed',
                details=[{'field': 'non_field_errors', 'issue': 'request body must be a JSON object'}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        payload = dict(request.data)
        payload['parent'] = task.id
        serializer = self.get_serializer(data=payload)
        if not serializer.is_valid():
            return error_response(
                code='VALIDATION_ERROR',
                message='Validation failed',
                details=serializer_errors_to_details(serializer.errors),
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer.save()
        return Response(serializer.data, status=status.HTTP_201_CREATED)

    @action(detail=True, methods=['post'], url_path='breakdown')
    def breakdown(self, request, pk=None):
        key, body_fp, early_resp = _check_idempotency(request)
        if early_resp is not None:
            return early_resp

        task, err = self._get_task_or_error(pk)
        if err is not None:
            return err

        if task.parent_id is not None:
            return error_response(
                code='SUBTASK_DEPTH_ERROR',
                message='Cannot break down a subtask',
                details=[{'field': 'parent', 'issue': 'a task that is itself a subtask cannot be broken down'}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            subtask_dicts = break_down_task(task)
        except MissingLLMAPIKeyError as exc:
            return error_response(
                code='LLM_API_KEY_MISSING',
                message='LLM API key is not configured',
                details=[{'field': 'LLM_API_KEY', 'issue': str(exc)}],
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        except Exception as exc:
            return error_response(
                code='BREAKDOWN_ERROR',
                message='Failed to break down task',
                details=[{'field': 'breakdown', 'issue': str(exc)}],
                status=status.HTTP_502_BAD_GATEWAY,
            )

        if not isinstance(subtask_dicts, list) or not subtask_dicts:
            return error_response(
                code='AI_OUTPUT_INVALID',
                message='Breakdown produced invalid output',
                details=[{'field': 'breakdown', 'issue': 'expected a non-empty list of subtask dicts'}],
                status=status.HTTP_502_BAD_GATEWAY,
            )

        validated_serializers = []
        validation_details = []
        for idx, item in enumerate(subtask_dicts):
            if not isinstance(item, dict):
                validation_details.append({'field': f'subtasks[{idx}]', 'issue': 'must be an object'})
                continue
            payload = dict(item)
            payload['parent'] = task.id
            item_serializer = self.get_serializer(data=payload)
            if item_serializer.is_valid():
                validated_serializers.append(item_serializer)
            else:
                for detail in serializer_errors_to_details(item_serializer.errors):
                    validation_details.append({
                        'field': f"subtasks[{idx}].{detail['field']}",
                        'issue': detail['issue'],
                    })

        if validation_details:
            return error_response(
                code='VALIDATION_ERROR',
                message='Breakdown items failed validation',
                details=validation_details,
                status=status.HTTP_400_BAD_REQUEST,
            )

        with transaction.atomic():
            created_items = [s.save() for s in validated_serializers]

        response_data = {
            'parent': task.id,
            'subtasks': self.get_serializer(created_items, many=True).data,
        }
        _store_idempotency(key, body_fp, response_data, status.HTTP_201_CREATED)
        return Response(response_data, status=status.HTTP_201_CREATED)

    @action(detail=False, methods=['get'], url_path=r'priority/(?P<level>[^/.]+)')
    def by_priority(self, request, level=None):
        if level not in VALID_PRIORITIES:
            return error_response(
                code='INVALID_PRIORITY',
                message='Invalid priority level',
                details=[{'field': 'priority', 'issue': 'must be one of low, medium, high'}],
                status=status.HTTP_400_BAD_REQUEST,
            )

        queryset = self.filter_queryset(self.get_queryset().filter(priority=level))
        page = self.paginate_queryset(queryset)
        if page is not None:
            serializer = self.get_serializer(page, many=True)
            return self.get_paginated_response(serializer.data)

        serializer = self.get_serializer(queryset, many=True)
        return Response(serializer.data, status=status.HTTP_200_OK)
