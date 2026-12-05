# Setup and deployment

How to run RippleMCP locally, deploy it, and connect a client. How the pieces
fit together is in [`architecture.md`](architecture.md); the graph model and its
limits are in [`graph_schema.md`](graph_schema.md).

## Stack

- **MCP framework:** FastMCP (stdio locally, streamable HTTP when deployed)
- **Parsing:** Python's `ast` module; sqlglot (Postgres dialect) for SQL
- **Graph database:** Neo4j (docker-compose locally, AuraDB when deployed)
- **Remote repo checkout:** the `git` CLI (shallow clone of one branch)
- **Deployment:** Render (Docker) and AuraDB
- **Testing / CI:** pytest, pytest-asyncio, ruff, GitHub Actions
- **Packaging:** `pyproject.toml` managed with `uv`

## Project layout

```
src/ripple/
  server.py      MCP entrypoint, registers the six tools
  config.py      settings from env / .env
  auth.py        static bearer-token verifier
  services.py    Neo4jServices (prod), InMemoryServices (dev/tests)
  parsers/       python, fastapi, db, sql, pytest, scopes
  graph/         schema, builder, resolvers, store, query, diff, sync
  analysis/      impact, request_flow, affected_tests, risk, entity
  scanner/       repo_scanner, incremental, checkout
  tools/         tool implementations
tests/           unit/ (no services), integration/ (need Neo4j), fixtures/
scripts/         scan_repo.py, bench_rescan.py, probe_remote.py
docs/            architecture.md, graph_schema.md, setup.md
```

## Tools

| Tool | Read-only | Description |
|---|---|---|
| `status` | yes | Store health, node/edge counts, last scan summary |
| `scan_repo` | no | Full scan; replaces the stored graph |
| `rescan` | no | Reparse changed files, write only the graph difference |
| `what_breaks_if_i_change(entity)` | yes | Affected functions, classes, endpoints, tables, tests, files and a risk score |
| `trace_request_flow(endpoint)` | yes | Follow an endpoint or function forward to the code and tables it reaches |
| `affected_tests(entity)` | yes | Tests to run, with a ready `pytest` command |

Typical use: `status`, then `scan_repo` if the graph is empty. After the repo
changes, `rescan`.

## 1. Local development

Prerequisites: Python 3.11+, Docker, `uv`.

```bash
git clone <repo-url> && cd ripple-mcp
uv sync
cp .env.example .env             # set NEO4J_PASSWORD (8+ chars) and REPO_PATH
docker compose up -d neo4j
uv run python -m ripple.server   # stdio
uv run pytest
```

`uv run python scripts/scan_repo.py --repo-path <path> --dry-run` builds the
graph and prints the summary without Neo4j.

## 2. Environment variables

See `.env.example` for the full list.

| Variable | Meaning |
|---|---|
| `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD` | Graph store. Password required. For AuraDB use `neo4j+s://<id>.databases.neo4j.io` and the user from the Aura credentials file |
| `MCP_TRANSPORT` | `stdio` (default) or `http`. The Docker image sets `http` |
| `MCP_HOST`, `MCP_PORT` / `PORT` | HTTP bind address and port (the image sets host `0.0.0.0`; Render supplies `PORT`) |
| `MCP_AUTH_TOKEN` | Bearer token. Required when `MCP_TRANSPORT=http`; 32+ characters, no whitespace. Generate: `python -c "import secrets; print(secrets.token_urlsafe(32))"` |
| `REPO_URL` | https URL of the repo to scan. Shallow-cloned before each scan. **Takes precedence over `REPO_PATH`** |
| `REPO_BRANCH` | Branch to track (default: the repo's default branch) |
| `REPO_TOKEN` | Token for a private repo: fine-grained GitHub token, one repo, Contents: Read-only |
| `REPO_CHECKOUT_DIR` | Where the clone lives (the image uses `/data/repo`) |
| `REPO_PATH` | Local path to scan. Used only when `REPO_URL` is unset |
| `SCAN_EXCLUDE` | Comma-separated globs of repo-relative paths to skip |
| `LOG_LEVEL` | `DEBUG`, `INFO`, `WARNING`, `ERROR` |

## 3. Neo4j (AuraDB)

1. Create a free instance at https://neo4j.com/cloud/aura/.
2. Save the credentials file. Use its URI, username and password for
   `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`.
3. The free tier is enough to start. Upgrade only if node/edge counts become a
   bottleneck.

## 4. Docker
Set `MCP_AUTH_TOKEN` in `.env` first (32+ characters; see section 2). The
compose app runs over HTTP, and the server refuses to start without it.

```bash
docker build -t ripple-mcp .
docker compose up --build      # app + Neo4j, bound to 127.0.0.1
```

The image runs as a non-root user and needs `git` for `REPO_URL` clones. A
healthcheck calls `/healthz`.

## 5. Deployment (Render)

1. Create a **Web Service** from the GitHub repo, runtime **Docker**.
2. Set environment variables: `NEO4J_URI`, `NEO4J_USER`, `NEO4J_PASSWORD`,
   `MCP_AUTH_TOKEN`, `REPO_URL`, and `REPO_BRANCH`, `REPO_TOKEN`,
   `SCAN_EXCLUDE` as needed. The image already sets `MCP_TRANSPORT=http`,
   `MCP_HOST` and `REPO_CHECKOUT_DIR`.
3. Set the health check path to `/healthz`.
4. Under Build & Deploy, set the branch to `main` and **Auto-Deploy** to
   **After CI Checks Pass**, so a failing test run never deploys.
5. The MCP endpoint is `https://<service>.onrender.com/mcp`. Render
   terminates TLS, which the bearer token relies on.

`/healthz` is open and returns `{"status": "ok"}`. `/mcp` needs the token.

On Render's free plan the service sleeps when idle, so the first request after
a pause is slow (a cold start). Use a generous timeout for the first call.

Rotating the token: change `MCP_AUTH_TOKEN` and redeploy. There is one shared
token.

## 6. Connecting a client

Check the server from a terminal first:

```bash
export RIPPLE_URL=https://<service>.onrender.com/mcp
read -rs RIPPLE_TOKEN; export RIPPLE_TOKEN
RIPPLE_SKIP_SCAN=1 uv run python scripts/probe_remote.py "GET /health"
```

Then add it as a remote MCP server in your client.

**Claude Code and other config-file clients:** URL
`https://<service>.onrender.com/mcp` with header
`Authorization: Bearer <MCP_AUTH_TOKEN>`.

**claude.ai custom connector:**

1. Go to **Settings > Plugins > Browse Plugins > Add**, then choose
   **Add custom connector**.
2. Enter the server URL `https://<service>.onrender.com/mcp` and choose
   **Continue**.
3. Enter a name (for example `ripple`).
4. For the sign-in method (OAuth, API Key or No sign-in), choose
   **No sign-in**. The server uses a static bearer token, not OAuth.
5. Open the other options and choose **Add extra header > Custom header**.
   Set the header name to `Authorization` and the value to
   `Bearer <MCP_AUTH_TOKEN>`, then choose **Add**.
6. Enable the connector in a chat and ask Claude to call `status`.

## 7. CI

`.github/workflows/test.yml` runs on every pull request and every push to
`main`: `uv sync --locked`, `ruff check`, `ruff format --check`, `pytest -ra`.
It starts a Neo4j 5 service container and sets `RIPPLE_REQUIRED_NEO4J=1`, so an
unreachable database fails the integration tests instead of skipping them.
Run the same three commands locally before pushing.

Deployment is not a GitHub workflow. Render deploys `main` itself, after the
checks pass. No deploy secrets are stored in GitHub. A GitHub ruleset on
`main` requires the `test` check, so changes go in through pull requests.

## 8. First scan

Once deployed, call the `scan_repo` tool from your client (or
`scripts/probe_remote.py`). It clones `REPO_URL`, builds the graph and replaces
what is stored. After the repo changes, call `rescan`. The parse cache is in memory, so the first `rescan` after a restart or after `scan_repo` reparses every file, then writes only what differs.

## 9. Troubleshooting

- **Neo4j connection refused / `store_ok: false`:** check the `NEO4J_URI`
  scheme (`neo4j+s://` for Aura) and the user from the Aura credentials. The
  detail is in the server log; clients only see a generic message.
- **401 on `/mcp`:** the `Authorization: Bearer <token>` header does not match
  `MCP_AUTH_TOKEN`. The token is never logged.
- **Server exits at startup (code 2):** over HTTP, `MCP_AUTH_TOKEN` is missing,
  under 32 characters, or contains whitespace.
- **Slow or timed-out first call:** a cold start on a free plan. Retry.
- **`scan_in_progress`:** a scan is running; queries are refused until it ends.
- **Stale graph:** run `rescan`. After a resolver code change, restart the
  server first, then `rescan`.
- **`could not update the repository checkout`:** check `REPO_URL`,
  `REPO_BRANCH` and `REPO_TOKEN`; the detail is in the server log.