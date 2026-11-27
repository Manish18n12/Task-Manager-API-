from datetime import date, timedelta
from unittest.mock import patch

from django.test import override_settings
from rest_framework import status
from rest_framework.test import APITestCase

from .ai import parse_task_text
from .models import Task
from .views import IDEMPOTENCY_STORE


class TaskAPITestBase(APITestCase):
    def setUp(self):
        IDEMPOTENCY_STORE.clear()

    def assertErrorShape(self, response, expected_status, expected_code=None):
        self.assertEqual(response.status_code, expected_status)
        body = response.json()
        self.assertIn('error', body)
        err = body['error']
        self.assertIsInstance(err.get('code'), str)
        self.assertIsInstance(err.get('message'), str)
        self.assertIsInstance(err.get('details'), list)
        if expected_code is not None:
            self.assertEqual(err['code'], expected_code)
        return err


class TaskCRUDTests(TaskAPITestBase):
    def test_create_retrieve_update_delete_task(self):
        # Create
        resp = self.client.post(
            '/api/tasks/',
            {'title': 'Pay rent', 'description': 'Transfer monthly rent', 'priority': 'high', 'due_date': '2026-12-01'},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        task_id = resp.json()['id']
        self.assertEqual(resp.json()['completed'], False)
        self.assertEqual(resp.json()['priority'], 'high')

        # List
        list_resp = self.client.get('/api/tasks/')
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(list_resp.json()['count'], 1)

        # Retrieve
        get_resp = self.client.get(f'/api/tasks/{task_id}/')
        self.assertEqual(get_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(get_resp.json()['title'], 'Pay rent')

        # PATCH update
        patch_resp = self.client.patch(
            f'/api/tasks/{task_id}/',
            {'completed': True},
            format='json',
        )
        self.assertEqual(patch_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(patch_resp.json()['completed'], True)

        # PUT update
        put_resp = self.client.put(
            f'/api/tasks/{task_id}/',
            {'title': 'Pay rent updated', 'description': 'Paid via bank', 'completed': True, 'priority': 'low'},
            format='json',
        )
        self.assertEqual(put_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(put_resp.json()['title'], 'Pay rent updated')
        self.assertEqual(put_resp.json()['priority'], 'low')

        # DELETE
        del_resp = self.client.delete(f'/api/tasks/{task_id}/')
        self.assertEqual(del_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(Task.objects.count(), 0)

    def test_404_uses_consistent_error_shape(self):
        for method in ('get', 'put', 'patch', 'delete'):
            resp = getattr(self.client, method)('/api/tasks/99999/', {'title': 'X', 'description': 'Y'}, format='json')
            self.assertErrorShape(resp, status.HTTP_404_NOT_FOUND, 'NOT_FOUND')

        resp_non_int = self.client.get('/api/tasks/not-an-id/')
        self.assertErrorShape(resp_non_int, status.HTTP_404_NOT_FOUND, 'NOT_FOUND')


class TaskValidationTests(TaskAPITestBase):
    def test_empty_title_and_description_rejected(self):
        resp = self.client.post('/api/tasks/', {'title': '   ', 'description': ''}, format='json')
        err = self.assertErrorShape(resp, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')
        fields = {d['field'] for d in err['details']}
        self.assertIn('title', fields)
        self.assertIn('description', fields)

    def test_non_boolean_completed_rejected(self):
        for bad_val in ('yes', 'true', 1, 123, None):
            resp = self.client.post(
                '/api/tasks/',
                {'title': 'Test', 'description': 'Desc', 'completed': bad_val},
                format='json',
            )
            err = self.assertErrorShape(resp, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')
            self.assertTrue(any(d['field'] == 'completed' for d in err['details']))

    def test_impossible_and_malformed_due_dates_rejected(self):
        for bad_date in ('2026-02-30', '2026-04-31', '2026-13-01', '2026-2-5', 'tomorrow', ''):
            resp = self.client.post(
                '/api/tasks/',
                {'title': 'Test', 'description': 'Desc', 'due_date': bad_date},
                format='json',
            )
            err = self.assertErrorShape(resp, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')
            self.assertTrue(any(d['field'] == 'due_date' for d in err['details']), f'Failed for {bad_date}')

    def test_invalid_priority_rejected(self):
        for bad_priority in ('urgent', 'critical', '', 1):
            resp = self.client.post(
                '/api/tasks/',
                {'title': 'Test', 'description': 'Desc', 'priority': bad_priority},
                format='json',
            )
            err = self.assertErrorShape(resp, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')
            self.assertTrue(any(d['field'] == 'priority' for d in err['details']))


class NaturalLanguageTaskTests(TaskAPITestBase):
    def test_parse_task_text_rule_based_examples(self):
        today = date(2026, 11, 27)
        rent = parse_task_text('Remind me to pay rent on the 1st of every month', today)
        self.assertEqual(rent['title'], 'Pay rent')
        self.assertEqual(rent['due_date'], '2026-12-01')
        self.assertEqual(rent['recurrence'], 'monthly')

        tomorrow = parse_task_text('Buy groceries tomorrow', today)
        self.assertEqual(tomorrow['title'], 'Buy groceries')
        self.assertEqual(tomorrow['due_date'], '2026-11-28')

    def test_from_text_creates_structured_task(self):
        resp = self.client.post(
            '/api/tasks/from-text/',
            {'text': 'Remind me to pay rent on the 1st of every month'},
            format='json',
        )
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        data = resp.json()
        self.assertEqual(data['title'], 'Pay rent')
        self.assertEqual(data['recurrence'], 'monthly')
        self.assertEqual(Task.objects.count(), 1)

    def test_from_text_empty_input_returns_400(self):
        resp = self.client.post('/api/tasks/from-text/', {'text': '   '}, format='json')
        self.assertErrorShape(resp, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')
        self.assertEqual(Task.objects.count(), 0)

    def test_never_trust_output_empty_title_returns_502_and_saves_nothing(self):
        with patch('tasks.views.parse_task_text', return_value={'title': '', 'description': 'Valid desc'}):
            resp = self.client.post('/api/tasks/from-text/', {'text': 'Pay rent'}, format='json')
        self.assertErrorShape(resp, status.HTTP_502_BAD_GATEWAY, 'AI_OUTPUT_INVALID')
        self.assertEqual(Task.objects.count(), 0)

    def test_never_trust_output_bad_date_returns_502_and_saves_nothing(self):
        with patch(
            'tasks.views.parse_task_text',
            return_value={'title': 'Rent', 'description': 'Pay rent', 'due_date': '2026-02-30'},
        ):
            resp = self.client.post('/api/tasks/from-text/', {'text': 'Pay rent'}, format='json')
        self.assertErrorShape(resp, status.HTTP_502_BAD_GATEWAY, 'AI_OUTPUT_INVALID')
        self.assertEqual(Task.objects.count(), 0)

    def test_parser_exception_returns_502(self):
        with patch('tasks.views.parse_task_text', side_effect=RuntimeError('Parser crashed')):
            resp = self.client.post('/api/tasks/from-text/', {'text': 'Pay rent'}, format='json')
        self.assertErrorShape(resp, status.HTTP_502_BAD_GATEWAY, 'PARSER_ERROR')
        self.assertEqual(Task.objects.count(), 0)

    @override_settings(USE_LLM=True, LLM_API_KEY=None)
    def test_missing_llm_api_key_returns_503(self):
        resp = self.client.post('/api/tasks/from-text/', {'text': 'Pay rent tomorrow'}, format='json')
        self.assertErrorShape(resp, status.HTTP_503_SERVICE_UNAVAILABLE, 'LLM_API_KEY_MISSING')
        self.assertEqual(Task.objects.count(), 0)


class SubtaskAndBreakdownTests(TaskAPITestBase):
    def setUp(self):
        super().setUp()
        self.parent = Task.objects.create(
            title='Plan trip and book flights',
            description='Organize summer vacation',
            priority='high',
        )

    def test_create_and_list_subtasks(self):
        create_resp = self.client.post(
            f'/api/tasks/{self.parent.id}/subtasks/',
            {'title': 'Check passport', 'description': 'Ensure 6 months validity'},
            format='json',
        )
        self.assertEqual(create_resp.status_code, status.HTTP_201_CREATED)
        subtask_id = create_resp.json()['id']
        self.assertEqual(create_resp.json()['parent'], self.parent.id)

        list_resp = self.client.get(f'/api/tasks/{self.parent.id}/subtasks/')
        self.assertEqual(list_resp.status_code, status.HTTP_200_OK)
        self.assertEqual(len(list_resp.json()), 1)
        self.assertEqual(list_resp.json()[0]['id'], subtask_id)

    def test_subtask_of_subtask_rejected(self):
        subtask = Task.objects.create(
            title='Subtask 1',
            description='Child task',
            parent=self.parent,
        )
        resp_action = self.client.post(
            f'/api/tasks/{subtask.id}/subtasks/',
            {'title': 'Grandchild', 'description': 'Should fail'},
            format='json',
        )
        self.assertErrorShape(resp_action, status.HTTP_400_BAD_REQUEST, 'SUBTASK_DEPTH_ERROR')

        resp_breakdown = self.client.post(f'/api/tasks/{subtask.id}/breakdown/', {}, format='json')
        self.assertErrorShape(resp_breakdown, status.HTTP_400_BAD_REQUEST, 'SUBTASK_DEPTH_ERROR')

        resp_direct = self.client.post(
            '/api/tasks/',
            {'title': 'Grandchild', 'description': 'Should fail', 'parent': subtask.id},
            format='json',
        )
        self.assertErrorShape(resp_direct, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')

    def test_breakdown_creates_subtasks_and_is_atomic(self):
        resp = self.client.post(f'/api/tasks/{self.parent.id}/breakdown/', {}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        subtasks = resp.json()['subtasks']
        self.assertEqual(len(subtasks), 2)
        self.assertEqual(self.parent.subtasks.count(), 2)

        # Verify atomicity when one generated item fails validation
        task2 = Task.objects.create(title='Another task', description='Desc')
        bad_breakdown = [
            {'title': 'Valid step', 'description': 'Ok'},
            {'title': '', 'description': 'Invalid empty title'},
        ]
        with patch('tasks.views.break_down_task', return_value=bad_breakdown):
            err_resp = self.client.post(f'/api/tasks/{task2.id}/breakdown/', {}, format='json')
        self.assertErrorShape(err_resp, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')
        self.assertEqual(task2.subtasks.count(), 0)

    def test_cascade_delete_parent_deletes_subtasks(self):
        Task.objects.create(title='Child 1', description='D1', parent=self.parent)
        Task.objects.create(title='Child 2', description='D2', parent=self.parent)
        self.assertEqual(Task.objects.count(), 3)

        del_resp = self.client.delete(f'/api/tasks/{self.parent.id}/')
        self.assertEqual(del_resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(Task.objects.count(), 0)


class IdempotencyTests(TaskAPITestBase):
    def test_idempotent_create_task_same_and_different_body(self):
        payload = {'title': 'Buy milk', 'description': '2 liters'}
        headers = {'HTTP_IDEMPOTENCY_KEY': 'key-create-1'}

        r1 = self.client.post('/api/tasks/', payload, format='json', **headers)
        r2 = self.client.post('/api/tasks/', payload, format='json', **headers)
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r1.json(), r2.json())
        self.assertEqual(Task.objects.count(), 1)

        # Different body with same key -> 422
        r3 = self.client.post(
            '/api/tasks/',
            {'title': 'Buy bread', 'description': '1 loaf'},
            format='json',
            **headers,
        )
        self.assertErrorShape(r3, status.HTTP_422_UNPROCESSABLE_ENTITY, 'IDEMPOTENCY_CONFLICT')
        self.assertEqual(Task.objects.count(), 1)

    def test_idempotent_from_text_does_not_call_parser_twice(self):
        headers = {'HTTP_IDEMPOTENCY_KEY': 'key-text-1'}
        with patch('tasks.views.parse_task_text', wraps=parse_task_text) as spy_parser:
            r1 = self.client.post('/api/tasks/from-text/', {'text': 'Pay rent tomorrow'}, format='json', **headers)
            r2 = self.client.post('/api/tasks/from-text/', {'text': 'Pay rent tomorrow'}, format='json', **headers)
            self.assertEqual(spy_parser.call_count, 1)

        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r1.json(), r2.json())
        self.assertEqual(Task.objects.count(), 1)

    def test_idempotent_breakdown_does_not_duplicate_subtasks(self):
        parent = Task.objects.create(title='Write docs and add tests', description='Finish assignment')
        headers = {'HTTP_IDEMPOTENCY_KEY': 'key-breakdown-1'}
        r1 = self.client.post(f'/api/tasks/{parent.id}/breakdown/', {}, format='json', **headers)
        r2 = self.client.post(f'/api/tasks/{parent.id}/breakdown/', {}, format='json', **headers)
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r2.status_code, status.HTTP_201_CREATED)
        self.assertEqual(r1.json(), r2.json())
        self.assertEqual(parent.subtasks.count(), 2)

    def test_failed_request_not_stored_allows_retry_with_same_key(self):
        headers = {'HTTP_IDEMPOTENCY_KEY': 'key-retry-after-fix'}
        bad_resp = self.client.post('/api/tasks/', {'title': '', 'description': 'Bad'}, format='json', **headers)
        self.assertErrorShape(bad_resp, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')

        fixed_resp = self.client.post('/api/tasks/', {'title': 'Fixed', 'description': 'Good'}, format='json', **headers)
        self.assertEqual(fixed_resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(Task.objects.count(), 1)


class FilteringSearchOrderingPaginationTests(TaskAPITestBase):
    def setUp(self):
        super().setUp()
        for i in range(15):
            Task.objects.create(
                title=f'Rent task {i}' if i % 3 == 0 else f'General task {i}',
                description='Monthly rent payment' if i % 2 == 0 else 'Routine chore',
                completed=(i % 4 == 0),
                priority='high' if i % 2 == 0 else 'low',
                due_date=date(2026, 12, 1) + timedelta(days=i),
            )

    def test_pagination_page_size_10(self):
        page1 = self.client.get('/api/tasks/')
        self.assertEqual(page1.status_code, status.HTTP_200_OK)
        self.assertEqual(page1.json()['count'], 15)
        self.assertEqual(len(page1.json()['results']), 10)

        page2 = self.client.get('/api/tasks/?page=2')
        self.assertEqual(page2.status_code, status.HTTP_200_OK)
        self.assertEqual(len(page2.json()['results']), 5)

    def test_filtering_search_ordering_and_pagination_together(self):
        resp = self.client.get('/api/tasks/?completed=false&priority=high&search=rent&ordering=-created_at&page=1')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        results = resp.json()['results']
        self.assertTrue(len(results) > 0)
        for item in results:
            self.assertFalse(item['completed'])
            self.assertEqual(item['priority'], 'high')
            self.assertIn('rent', (item['title'] + ' ' + item['description']).lower())

    def test_priority_endpoint_valid_and_invalid(self):
        ok_resp = self.client.get('/api/tasks/priority/high/')
        self.assertEqual(ok_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(all(item['priority'] == 'high' for item in ok_resp.json()['results']))

        bad_resp = self.client.get('/api/tasks/priority/urgent/')
        self.assertErrorShape(bad_resp, status.HTTP_400_BAD_REQUEST, 'INVALID_PRIORITY')


    def test_individual_filters_search_and_ordering(self):
        comp_resp = self.client.get('/api/tasks/?completed=true')
        self.assertEqual(comp_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(all(item['completed'] is True for item in comp_resp.json()['results']))

        prio_resp = self.client.get('/api/tasks/?priority=high')
        self.assertEqual(prio_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(all(item['priority'] == 'high' for item in prio_resp.json()['results']))

        search_resp = self.client.get('/api/tasks/?search=rent')
        self.assertEqual(search_resp.status_code, status.HTTP_200_OK)
        self.assertTrue(len(search_resp.json()['results']) > 0)

        order_resp = self.client.get('/api/tasks/?ordering=-created_at')
        self.assertEqual(order_resp.status_code, status.HTTP_200_OK)
        created_dates = [item['created_at'] for item in order_resp.json()['results']]
        self.assertEqual(created_dates, sorted(created_dates, reverse=True))


class ExtraEdgeCaseTests(TaskAPITestBase):
    def test_unknown_task_id_on_subtasks_and_breakdown_returns_404(self):
        r_get = self.client.get('/api/tasks/99999/subtasks/')
        self.assertErrorShape(r_get, status.HTTP_404_NOT_FOUND, 'NOT_FOUND')

        r_post = self.client.post('/api/tasks/99999/subtasks/', {'title': 'X', 'description': 'Y'}, format='json')
        self.assertErrorShape(r_post, status.HTTP_404_NOT_FOUND, 'NOT_FOUND')

        r_bd = self.client.post('/api/tasks/99999/breakdown/', {}, format='json')
        self.assertErrorShape(r_bd, status.HTTP_404_NOT_FOUND, 'NOT_FOUND')

    def test_from_text_and_breakdown_idempotency_conflict_422(self):
        headers_text = {'HTTP_IDEMPOTENCY_KEY': 'conflict-text-key'}
        r1 = self.client.post('/api/tasks/from-text/', {'text': 'Pay rent tomorrow'}, format='json', **headers_text)
        self.assertEqual(r1.status_code, status.HTTP_201_CREATED)
        r2 = self.client.post('/api/tasks/from-text/', {'text': 'Buy milk tomorrow'}, format='json', **headers_text)
        self.assertErrorShape(r2, status.HTTP_422_UNPROCESSABLE_ENTITY, 'IDEMPOTENCY_CONFLICT')

        parent = Task.objects.create(title='Task A and Task B', description='Desc')
        headers_bd = {'HTTP_IDEMPOTENCY_KEY': 'conflict-bd-key'}
        b1 = self.client.post(f'/api/tasks/{parent.id}/breakdown/', {}, format='json', **headers_bd)
        self.assertEqual(b1.status_code, status.HTTP_201_CREATED)
        b2 = self.client.post(f'/api/tasks/{parent.id}/breakdown/', {'extra': True}, format='json', **headers_bd)
        self.assertErrorShape(b2, status.HTTP_422_UNPROCESSABLE_ENTITY, 'IDEMPOTENCY_CONFLICT')

    def test_patch_validation_uses_consistent_error_shape(self):
        task = Task.objects.create(title='Valid', description='Valid desc')
        r_title = self.client.patch(f'/api/tasks/{task.id}/', {'title': '   '}, format='json')
        self.assertErrorShape(r_title, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')

        r_date = self.client.patch(f'/api/tasks/{task.id}/', {'due_date': '2026-02-30'}, format='json')
        self.assertErrorShape(r_date, status.HTTP_400_BAD_REQUEST, 'VALIDATION_ERROR')
