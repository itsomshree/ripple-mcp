# RippleMCP

Change impact analysis for Python / FastAPI / PostgreSQL codebases, exposed as
an MCP server. Ask "what breaks if I change X?" and get the affected
functions, endpoints, tables and tests, a risk score, and a ready-to-run
`pytest` command.

RippleMCP scans a repository into a dependency graph (stored in Neo4j) and
answers questions about it through MCP tools, so an AI assistant can check the
blast radius of a change before making it.

## Tools

| Tool | What it does |
|---|---|
| `what_breaks_if_i_change` | For a function, class, file, table or endpoint: what depends on it (functions, classes, endpoints, tables, tests, files), nearest first, with a risk score and the reasons behind it |
| `trace_request_flow` | Follows an endpoint or function forward to the code and database tables it reaches, with read/write access per table |
| `affected_tests` | Which tests to run after a change, with their pytest ids and a ready-to-run `pytest` command |
| `scan_repo` / `rescan` | Build the graph, or refresh it after edits (only changed files are reparsed) |
| `status` | Store health, graph counts, last scan summary |

## Example

Asking what breaks if `SpamDetector.predict` changes, on a real FastAPI
service:

```
risk: 26.2 (medium)
  endpoints: 2 endpoints affected
  tables: 0 tables touched by the changed code
  coverage_gap: 3 of 3 covered by tests
  fan_in: 3 direct dependents
endpoints: 2
  hop 3  POST /predict/sync
  hop 4  POST /predict/async
functions: 6
  hop 1  inference_service.py::run_sync_inference
  hop 1  celery_tasks.py::run_inference_task
  hop 2  api/v1/inference.py::predict_sync
  ...
tests: 35
  hop 1  tests/unit/ml/test_spam_detector.py::test_predict_clear_spam_escalates_to_stage_two
  ...

pytest tests/unit/ml/test_spam_detector.py tests/integration/test_inference_api.py \
  tests/integration/test_rate_limit_api.py tests/integration/test_webhooks_api.py
```

The async endpoint is reached through a Celery task (`task.delay`). With more
than 20 affected tests, the pytest command lists files instead of test ids.

## How it works

```
scanner -> parsers -> graph builder -> Neo4j -> analysis -> tools -> MCP server
```

Each Python file is parsed with `ast` into facts: definitions, calls, imports,
FastAPI routes and dependencies, SQLAlchemy models, SQL strings (parsed with
sqlglot), and HTTP calls in tests. The builder resolves those facts across
files into nodes (files, functions, classes, endpoints, tables, tests) and
edges (calls, imports, inheritance, handles, depends-on, queries, tests).
Impact analysis walks that graph.

## Quickstart

Requires Python 3.11+, Docker and [uv](https://docs.astral.sh/uv/).

```bash
git clone <repo-url> && cd ripple-mcp
uv sync
cp .env.example .env            # set NEO4J_PASSWORD and REPO_PATH
docker compose up -d neo4j
uv run python -m ripple.server  # stdio
```

Then, from your MCP client, call `status`, then `scan_repo`. After the repo
changes, call `rescan`.

To see how a repo parses without Neo4j:

```bash
uv run python scripts/scan_repo.py --repo-path /path/to/repo --dry-run
```

## Limits

Resolution is static and exact-only, so some dependencies are missed. Results
carry `caveats` that say when a number is a lower bound. Known blind spots
include calls through `self.<attr>` and unannotated parameters, pytest
fixtures, callbacks other than FastAPI `Depends`, and structural (Protocol)
implementers. "No dependents found" does not prove a change is safe.

## Documentation

- [`docs/setup.md`](docs/setup.md): configuration, Docker, deployment on
  Render, connecting a client, CI, troubleshooting
- [`docs/architecture.md`](docs/architecture.md): how the pieces fit together
- [`docs/graph_schema.md`](docs/graph_schema.md): the graph model, how each
  edge is resolved, and the full list of known gaps