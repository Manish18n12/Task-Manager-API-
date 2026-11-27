import re
from datetime import date, datetime

from rest_framework import serializers

from .models import Task


class StrictBooleanField(serializers.BooleanField):
    """BooleanField that rejects non-boolean values such as strings or integers."""

    default_error_messages = {
        'invalid': 'must be a boolean',
        'null': 'must be a boolean',
        'required': 'must be a boolean',
    }

    def to_internal_value(self, data):
        if not isinstance(data, bool):
            self.fail('invalid')
        return data


class StrictDateField(serializers.DateField):
    """DateField that strictly requires a real YYYY-MM-DD calendar date."""

    default_error_messages = {
        'invalid': 'must be a valid YYYY-MM-DD date',
    }

    def to_internal_value(self, value):
        if value is None:
            return None
        if isinstance(value, date) and not isinstance(value, datetime):
            return value
        if not isinstance(value, str) or not re.fullmatch(r'\d{4}-\d{2}-\d{2}', value):
            self.fail('invalid')
        try:
            return datetime.strptime(value, '%Y-%m-%d').date()
        except ValueError:
            self.fail('invalid')


class StrictPriorityField(serializers.ChoiceField):
    """ChoiceField that strictly accepts low, medium, or high strings."""

    def to_internal_value(self, data):
        if not isinstance(data, str) or data not in ('low', 'medium', 'high'):
            raise serializers.ValidationError('must be one of low, medium, high')
        return data


class TaskSerializer(serializers.ModelSerializer):
    title = serializers.CharField(
        max_length=255,
        allow_blank=False,
        trim_whitespace=True,
        error_messages={
            'blank': 'must not be empty',
            'required': 'must not be empty',
            'null': 'must not be empty',
        },
    )
    description = serializers.CharField(
        allow_blank=False,
        trim_whitespace=True,
        error_messages={
            'blank': 'must not be empty',
            'required': 'must not be empty',
            'null': 'must not be empty',
        },
    )
    completed = StrictBooleanField(required=False, default=False)
    due_date = StrictDateField(required=False, allow_null=True)
    priority = StrictPriorityField(
        choices=Task.PRIORITY_CHOICES,
        required=False,
        default=Task.PRIORITY_MEDIUM,
    )
    parent = serializers.PrimaryKeyRelatedField(
        queryset=Task.objects.all(),
        required=False,
        allow_null=True,
    )

    class Meta:
        model = Task
        fields = [
            'id',
            'title',
            'description',
            'completed',
            'due_date',
            'priority',
            'parent',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']

    def validate_title(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('must not be empty')
        return cleaned

    def validate_description(self, value):
        cleaned = value.strip()
        if not cleaned:
            raise serializers.ValidationError('must not be empty')
        return cleaned

    def validate_parent(self, value):
        if value is None:
            return value
        if self.instance is not None and value.pk == self.instance.pk:
            raise serializers.ValidationError('a task cannot be its own parent')
        if value.parent_id is not None:
            raise serializers.ValidationError('a subtask cannot have subtasks')
        return value
