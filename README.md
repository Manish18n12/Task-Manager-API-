# Task Manager API

A Django REST Framework backend for structured task management. Create tasks directly or from plain-English text (e.g., `"Remind me to pay rent on the 1st of every month"`), break tasks down into one-level subtasks, retry `POST` requests safely using `Idempotency-Key`, filter/search/order/paginate tasks, and receive one consistent JSON error shape across every failure case.

---

## Features

- Full Task CRUD (`GET`, `POST`, `PUT`, `PATCH`, `DELETE`) with cascade deletion of subtasks
- Consistent JSON error contract (`error.code`, `error.message`, `error.details`) across `400`, `404`, `422`, `502`, and `503`
- Strict serializer validation (non-empty `title` and `description`, strict boolean `completed`, real `YYYY-MM-DD` `due_date`, valid `priority`)
- Natural-language task creation (`POST /api/tasks/from-text/`) behind a swappable `parse_task_text(text, today)` interface with "never trust the output" serializer validation (`502` on invalid parser output)
- Optional `LLM_API_KEY` configuration (`503` if LLM mode is enabled without a key)
- One-level subtasks (`GET`/`POST /api/tasks/{id}/subtasks/`) and atomic task breakdown (`POST /api/tasks/{id}/breakdown/`)
- In-memory idempotency via `Idempotency-Key` on `POST /api/tasks/`, `POST /api/tasks/from-text/`, and `POST /api/tasks/{id}/breakdown/` (`422` on body mismatch; failed responses are not cached)
- Filtering (`completed`, `priority`), search (`title`, `description`), ordering (`-created_at`, etc.), pagination (`PAGE_SIZE = 10`), and `GET /api/tasks/priority/{level}/`
- Hand-written `openapi.yaml` and importable `postman_collection.json`

---

## Project Structure

```text
task-manager-api/
├── config/
│   ├── settings.py
│   └── urls.py
├── tasks/
│   ├── ai.py
│   ├── errors.py
│   ├── models.py
│   ├── serializers.py
│   ├── tests.py
│   ├── urls.py
│   ├── views.py
│   └── migrations/
├── .env.example
├── .gitignore
├── docker-compose.yml
├── manage.py
├── openapi.yaml
├── postman_collection.json
├── requirements.txt
└── README.md
```

---

## Setup Instructions

### 1. Clone the repository

```bash
git clone https://github.com/Manish18n12/Task-Manager-API-.git
cd Task-Manager-API-
```

### 2. Create and activate a virtual environment

Windows PowerShell:

```powershell
python -m venv venv
.\venv\Scripts\Activate.ps1
```

macOS / Linux:

```bash
python3 -m venv venv
source venv/bin/activate
```

### 3. Install dependencies

```bash
pip install -r requirements.txt
```

### 4. Start PostgreSQL in Docker

Using Docker Compose:

```bash
docker compose up -d
```

Or with `docker run`:

```bash
docker run -d \
  --name task_manager_postgres \
  -e POSTGRES_DB=task_manager \
  -e POSTGRES_USER=postgres \
  -e POSTGRES_PASSWORD=postgres \
  -p 5432:5432 \
  postgres:16
```

`config/settings.py` reads `POSTGRES_DB`, `POSTGRES_USER`, `POSTGRES_PASSWORD`, `POSTGRES_HOST`, and `POSTGRES_PORT` from environment variables (defaulting to `task_manager` / `postgres` / `postgres` / `localhost` / `5432`).

### 5. Optional: Configure `LLM_API_KEY`

By default (`USE_LLM=false`), `parse_task_text` uses the deterministic rule-based parser. To enable LLM mode, set `USE_LLM=true` and `LLM_API_KEY` in your environment (never commit `.env` or API keys):

PowerShell:

```powershell
$env:USE_LLM="true"
$env:LLM_API_KEY="your-api-key-here"
```

macOS / Linux:

```bash
export USE_LLM=true
export LLM_API_KEY="your-api-key-here"
```

If `USE_LLM=true` and `LLM_API_KEY` is missing, `POST /api/tasks/from-text/` returns `503 Service Unavailable` using the standard error shape instead of crashing.

### 6. Run migrations and start the server

```bash
python manage.py migrate
python manage.py runserver
```

The API will be available at `http://127.0.0.1:8000/`.

### 7. Run automated tests

```bash
python manage.py test -v 2
```

*(If running in an environment without PostgreSQL running, set `USE_SQLITE=true` temporarily to run migrations/tests against SQLite.)*

---

## Swappable AI Parser & Breakdown Signatures

Located in `tasks/ai.py`:

```python
def parse_task_text(text: str, today: date | None = None) -> dict:
    """
    Parse a plain-English task description into structured task fields.
    Returns:
        {
            "title": str,
            "description": str,
            "due_date": "YYYY-MM-DD" | None,
            "recurrence": "daily" | "weekly" | "monthly" (optional),
            "priority": "low" | "medium" | "high" (optional),
        }
    """
```

```python
def break_down_task(task: Task) -> list[dict]:
    """
    Break a parent task into a list of subtask dictionaries ready for TaskSerializer.
    """
```

Because `TaskViewSet.from_text` only depends on `parse_task_text(text, today)` and validates its output through `TaskSerializer` ("never trust the output"), swapping the rule-based parser for an LLM call requires changing only `_call_llm_parser` in `tasks/ai.py`.

---

## API Endpoints & Examples

### 1. List Tasks — `GET /api/tasks/`

Supports query parameters: `page` (page size 10), `completed`, `priority`, `search`, `ordering`.

Example request:

```http
GET /api/tasks/?completed=false&priority=high&search=rent&ordering=-created_at&page=1
```

Example response (`200 OK`):

```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 1,
      "title": "Pay rent",
      "description": "Remind me to pay rent on the 1st of every month",
      "completed": false,
      "due_date": "2026-12-01",
      "priority": "high",
      "parent": null,
      "created_at": "2026-11-27T11:50:00Z",
      "updated_at": "2026-11-27T11:50:00Z"
    }
  ]
}
```

### 2. Create Task — `POST /api/tasks/`

Supports optional `Idempotency-Key` header.

Example request:

```json
{
  "title": "Plan trip and book flights",
  "description": "Organize summer vacation itinerary",
  "priority": "high",
  "due_date": "2026-12-15"
}
```

Example response (`201 Created`):

```json
{
  "id": 2,
  "title": "Plan trip and book flights",
  "description": "Organize summer vacation itinerary",
  "completed": false,
  "due_date": "2026-12-15",
  "priority": "high",
  "parent": null,
  "created_at": "2026-11-27T11:51:00Z",
  "updated_at": "2026-11-27T11:51:00Z"
}
```

### 3. Retrieve Task — `GET /api/tasks/{id}/`

Example response (`200 OK`):

```json
{
  "id": 2,
  "title": "Plan trip and book flights",
  "description": "Organize summer vacation itinerary",
  "completed": false,
  "due_date": "2026-12-15",
  "priority": "high",
  "parent": null,
  "created_at": "2026-11-27T11:51:00Z",
  "updated_at": "2026-11-27T11:51:00Z"
}
```

### 4. Update Task — `PUT /api/tasks/{id}/` and `PATCH /api/tasks/{id}/`

Example `PATCH` request:

```json
{
  "completed": true
}
```

Example response (`200 OK`):

```json
{
  "id": 2,
  "title": "Plan trip and book flights",
  "description": "Organize summer vacation itinerary",
  "completed": true,
  "due_date": "2026-12-15",
  "priority": "high",
  "parent": null,
  "created_at": "2026-11-27T11:51:00Z",
  "updated_at": "2026-11-27T11:52:00Z"
}
```

### 5. Delete Task — `DELETE /api/tasks/{id}/`

Deletes the task and cascades to all of its subtasks. Returns `204 No Content`.

### 6. Natural-Language Task Creation (AI) — `POST /api/tasks/from-text/`

Supports optional `Idempotency-Key` header.

Example request:

```json
{
  "text": "Remind me to pay rent on the 1st of every month"
}
```

Example response (`201 Created`):

```json
{
  "id": 3,
  "title": "Pay rent",
  "description": "Remind me to pay rent on the 1st of every month",
  "completed": false,
  "due_date": "2026-12-01",
  "priority": "medium",
  "parent": null,
  "created_at": "2026-11-27T11:53:00Z",
  "updated_at": "2026-11-27T11:53:00Z",
  "recurrence": "monthly"
}
```

### 7. List Subtasks — `GET /api/tasks/{id}/subtasks/`

Example response (`200 OK`):

```json
[
  {
    "id": 4,
    "title": "Check passport expiry",
    "description": "Ensure at least 6 months remaining",
    "completed": false,
    "due_date": null,
    "priority": "medium",
    "parent": 2,
    "created_at": "2026-11-27T11:54:00Z",
    "updated_at": "2026-11-27T11:54:00Z"
  }
]
```

### 8. Create One Subtask — `POST /api/tasks/{id}/subtasks/`

Example request:

```json
{
  "title": "Check passport expiry",
  "description": "Ensure at least 6 months remaining"
}
```

Example response (`201 Created`):

```json
{
  "id": 4,
  "title": "Check passport expiry",
  "description": "Ensure at least 6 months remaining",
  "completed": false,
  "due_date": null,
  "priority": "medium",
  "parent": 2,
  "created_at": "2026-11-27T11:54:00Z",
  "updated_at": "2026-11-27T11:54:00Z"
}
```

### 9. Break Down a Task (AI) — `POST /api/tasks/{id}/breakdown/`

Supports optional `Idempotency-Key` header. Validates all generated subtasks before saving any (atomic).

Example request:

```json
{}
```

Example response (`201 Created`):

```json
{
  "parent": 2,
  "subtasks": [
    {
      "id": 5,
      "title": "Plan trip",
      "description": "Subtask of 'Plan trip and book flights': Plan trip",
      "completed": false,
      "due_date": "2026-12-15",
      "priority": "high",
      "parent": 2,
      "created_at": "2026-11-27T11:55:00Z",
      "updated_at": "2026-11-27T11:55:00Z"
    },
    {
      "id": 6,
      "title": "Book flights",
      "description": "Subtask of 'Plan trip and book flights': Book flights",
      "completed": false,
      "due_date": "2026-12-15",
      "priority": "high",
      "parent": 2,
      "created_at": "2026-11-27T11:55:00Z",
      "updated_at": "2026-11-27T11:55:00Z"
    }
  ]
}
```

### 10. Filter by Priority Action — `GET /api/tasks/priority/{level}/`

Valid levels: `low`, `medium`, `high`. Invalid levels return `400 Bad Request`.

Example response (`200 OK`):

```json
{
  "count": 1,
  "next": null,
  "previous": null,
  "results": [
    {
      "id": 2,
      "title": "Plan trip and book flights",
      "description": "Organize summer vacation itinerary",
      "completed": true,
      "due_date": "2026-12-15",
      "priority": "high",
      "parent": null,
      "created_at": "2026-11-27T11:51:00Z",
      "updated_at": "2026-11-27T11:52:00Z"
    }
  ]
}
```

### Consistent Error Responses

Validation Error (`400 Bad Request`):

```json
{
  "error": {
    "code": "VALIDATION_ERROR",
    "message": "Validation failed",
    "details": [
      {
        "field": "title",
        "issue": "must not be empty"
      }
    ]
  }
}
```

Other error codes using the same shape:
- `404 NOT_FOUND`: missing task ID on `retrieve`, `update`, `destroy`, `subtasks`, or `breakdown`
- `422 IDEMPOTENCY_CONFLICT`: `Idempotency-Key` reused with a different request body
- `502 AI_OUTPUT_INVALID` / `PARSER_ERROR`: `parse_task_text` raised an error or returned invalid task fields (nothing saved)
- `503 LLM_API_KEY_MISSING`: `USE_LLM=true` without `LLM_API_KEY` set

---

## Testing & Checklist Hardening Notes

When generating the initial API test checklist with AI assistance, the happy-path CRUD, basic search/filtering, and simple `from-text` requests were covered, but several critical failure modes and edge cases were missing:

1. **Whitespace-only strings & strict booleans**: Default DRF `BooleanField` coerces `"true"`, `1`, and `0`, and string fields can pass unvalidated edge cases. Added `StrictBooleanField` and whitespace stripping so `"   "` and `"yes"` / `1` are rejected with `400 VALIDATION_ERROR`.
2. **Impossible & non-ISO dates**: Added `StrictDateField` (`^\d{4}-\d{2}-\d{2}$` + `strptime`) to reject impossible dates like `2026-02-30` and shorthand strings like `2026-2-5`.
3. **Subtask-of-subtask guard**: Enforced both in the `/subtasks/` and `/breakdown/` actions AND in `TaskSerializer.validate_parent` so nested subtasks beyond depth 1 are always blocked with `400`.
4. **Atomic breakdown validation**: Validated every generated subtask before saving any row inside `transaction.atomic()`, preventing partial writes when one item fails.
5. **Idempotency negative cases**: Added tests for reusing an `Idempotency-Key` with a different body (`422`), ensuring failed requests (`400`) are not cached so retries after fixing input succeed, and verifying `parse_task_text` is not called again on duplicate `from-text` retries.
6. **"Never trust the output" parser failure**: Added automated tests simulating `parse_task_text` returning an empty title (`""`), an impossible date (`2026-02-30`), or raising an exception—verifying `502` responses and zero database writes—plus `503` when `LLM_API_KEY` is missing in LLM mode.

All hardened requests are saved in [`postman_collection.json`](postman_collection.json) and automated in [`tasks/tests.py`](tasks/tests.py).
