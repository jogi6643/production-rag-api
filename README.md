<!-- Professional project overview -->
# Production-Style RAG API

> **Portfolio project | Retrieval-Augmented Generation · Backend Engineering**

A locally runnable Retrieval-Augmented Generation API for answering questions from a policy knowledge base. It combines document ingestion, vector retrieval, source-grounded responses, API-key authentication, rate limiting, Redis caching, health/readiness endpoints, and Docker-based execution.

**Core stack:** Python · FastAPI · Chroma · Ollama · Redis · Docker · pytest

**Quick start:** Follow the setup instructions below, configure environment variables from `.env.example`, ingest the sample documents, then explore the API through the Swagger UI at `/docs`.

**API entry points:** `POST /ask` · `POST /ask/stream` · `GET /health` · `GET /ready` · `GET /metrics`

---

# ShopKart RAG API

A production-shaped Retrieval-Augmented Generation service.

Ask a question about ShopKart's policies. The service embeds it, searches a
Chroma index, hands the matching passages to a local model, and returns an
answer together with the passages it was built from.

Everything runs locally. Ollama serves the models, the API runs in a container,
Redis caches answers.

```
POST /ask  {"question": "how many days do I have to return something?"}

{
  "answer": "Returns are accepted within 7 days of delivery for most products.",
  "sources": [{"section": "Returns", "source": "shopkart_policies.md",
               "score": 0.6281, "text": "Returns. Returns are accepted..."}],
  "latency_ms": 2431,
  "cached": false
}
```

---

## Contents

- [Quick start](#quick-start)
- [Architecture](#architecture)
- [Endpoints](#endpoints)
- [Configuration](#configuration)
- [Design decisions](#design-decisions)
- [Measured behaviour](#measured-behaviour)
- [Testing](#testing)
- [Docker](#docker)
- [Sharing it](#sharing-it)
- [Troubleshooting](#troubleshooting)
- [Project layout](#project-layout)
- [Known gaps](#known-gaps)
- [Versions](#versions)

---

## Quick start

### Prerequisites — Ollama (both paths)

Ollama runs on the **host**, not in a container. On macOS a container cannot
reach the Mac's GPU, so Ollama inside Docker would run on CPU and be far slower.

```bash
brew install ollama          # or download from ollama.com
ollama serve                 # leave running

# in another tab, one time, ~5 GB total
ollama pull nomic-embed-text     # embeddings, ~270 MB
ollama pull qwen2.5:7b           # chat, ~4.7 GB
ollama list                      # both should appear
```

### Path A — Docker

```bash
cp .env.example .env         # then set API_KEYS
docker compose up --build

# first time only, in another tab
docker compose run --rm api python -m app.ingest
docker compose restart api

curl -s localhost:8000/ready | python3 -m json.tool
```

Expected:

```json
{
  "ready": true,
  "checks": {
    "retriever": "ok",
    "collection": "shopkart_policies",
    "embed_model": "nomic-embed-text",
    "documents": "6",
    "sections": "Order cancellation, Refunds, Returns, Shipping, Warranty",
    "cache": "redis:up"
  }
}
```

Stop with `docker compose down` (keeps the index) or `docker compose down -v`
(deletes it).

### Path B — local Python

```bash
python3 -m venv venv && source venv/bin/activate
pip install -r requirements.txt
cp .env.example .env          # set CACHE_BACKEND=memory

python -m app.ingest          # build the index, ~30 s
pytest -q                     # 67 passed, no Ollama needed
uvicorn app.main:app --reload
```

Then open http://localhost:8000/docs, click **Authorize**, paste the secret
from `API_KEYS` (the part after the colon), and try `POST /ask`.

---

## Architecture

```
                    ┌────────────────────────────────────┐
  client ─────────▶ │  FastAPI                           │
   X-API-Key        │                                    │
                    │  observability  request id, logs,  │
                    │                 metrics, 500 trap  │
                    │  security       API key, rate limit│
                    │  cache          Redis, keyed on    │
                    │                 model + index ver  │
                    │       │                            │
                    │       ├──▶ retriever ──▶ Chroma    │
                    │       │      (embed)      (volume) │
                    │       │                            │
                    │       └──▶ llm ─────────┐          │
                    └─────────────────────────┼──────────┘
                                              │
                    ┌─────────────┐    ┌──────▼───────────┐
                    │   Redis     │    │  Ollama (host)   │
                    │ (container) │    │ nomic-embed-text │
                    └─────────────┘    │ qwen2.5:7b       │
                                       └──────────────────┘
```

One request end to end:

1. `observability` assigns or reuses an `X-Request-ID`
2. `security` validates the API key, then applies the per-key rate limit
3. the cache is checked — a hit returns in ~0 ms with `cached: true`
4. the question is embedded and Chroma returns the nearest passages
5. the passages plus the question go to the model, which is told to answer
   **only** from them
6. the answer and its sources are cached and returned

---

## Endpoints

| | | Auth | Notes |
|---|---|---|---|
| `POST /ask` | Answer in one response | yes | Cached |
| `POST /ask/stream` | Answer as Server-Sent Events | yes | `sources` → `token`… → `done` |
| `GET /health` | Liveness | no | No external calls, always fast |
| `GET /ready` | Readiness | no | Index, embedding model, sections, cache |
| `GET /metrics` | Counters and latency percentiles | no | In-process |
| `GET /docs` | Swagger UI | no | |
| `GET /redoc` | ReDoc | no | |

`/health` and `/ready` are deliberately unauthenticated: a load balancer does
not carry an API key, and a health check that returns `401` gets every healthy
instance killed.

### Examples

```bash
export KEY="sk-alice-secret-123"

# plain
curl -s -X POST localhost:8000/ask \
  -H 'Content-Type: application/json' -H "X-API-Key: $KEY" \
  -d '{"question": "how many days do I have to return something?"}' | python3 -m json.tool

# restricted to one section
curl -s -X POST localhost:8000/ask \
  -H 'Content-Type: application/json' -H "X-API-Key: $KEY" \
  -d '{"question": "what is covered?", "section": "Warranty"}' | python3 -m json.tool

# streaming -- -N disables curl's buffering
curl -N -X POST localhost:8000/ask/stream \
  -H 'Content-Type: application/json' -H "X-API-Key: $KEY" \
  -d '{"question": "how do I get my money back?"}'
```

Streaming wire format:

```
event: sources
data: {"sources": [{"section": "Refunds", "score": 0.6281, ...}]}

event: token
data: {"text": "Refunds "}

event: done
data: {"latency_ms": 2431}
```

Swagger UI buffers the whole stream, so the typing effect is only visible with
`curl -N` or a real client. `stream_demo.html` in this repo is a minimal one.

### Status codes

| | Meaning |
|---|---|
| `200` | Answer, with sources |
| `400` | Unknown `section` — the body lists the valid names |
| `401` | API key missing or invalid |
| `404` | Nothing in the index matched |
| `422` | Request failed validation (question too short, `top_k` out of range) |
| `429` | Rate limit exceeded — see `Retry-After` |
| `500` | Unexpected error — the body carries a `request_id`, not a traceback |
| `503` | Index or model not ready |

---

## Configuration

Everything comes from environment variables, validated at startup. An invalid
value stops the process rather than being discovered three hours later.

| Variable | Default | Notes |
|---|---|---|
| `ENV` | `dev` | `dev` \| `staging` \| `prod` |
| `LOG_LEVEL` | `INFO` | |
| `JSON_LOGS` | `false` | `true` in production |
| `OLLAMA_BASE_URL` | `http://localhost:11434/v1` | Docker overrides to `host.docker.internal` |
| `OLLAMA_API_KEY` | `ollama` | Ollama ignores it, the client requires it |
| `EMBED_MODEL` | `nomic-embed-text` | **Must match the model the index was built with** |
| `CHAT_MODEL` | `qwen2.5:7b` | |
| `CHROMA_PATH` | `./chroma_db` | |
| `COLLECTION` | `shopkart_policies` | |
| `DOC_PATH` | `./docs/shopkart_policies.md` | Used by ingest only |
| `TOP_K_DEFAULT` | `3` | Passages per question |
| `MIN_SCORE` | `0.0` | Drop hits below this similarity |
| `CACHE_BACKEND` | `memory` | `memory` \| `redis` \| `off` |
| `REDIS_URL` | `redis://localhost:6379/0` | |
| `CACHE_TTL_S` | `3600` | |
| `API_KEYS` | *(empty)* | `name:secret,name2:secret2`. Empty = auth off |
| `RATE_LIMIT` | `0` | Requests per window per key. `0` = off |
| `RATE_WINDOW_S` | `60` | |
| `REQUEST_TIMEOUT_S` | `30.0` | Model call timeout |

`.env` is in both `.gitignore` and `.dockerignore`. It is never committed and
never enters the image. Copy `.env.example` on each machine.

---

## Design decisions

### Ingest is not part of the API

`app/ingest.py` builds the index. `app/retriever.py` only opens it.

| | `ingest.py` | `retriever.py` |
|---|---|---|
| Runs | `python -m app.ingest` | every request |
| Chroma call | `get_or_create_collection` | **`get_collection`** |
| Duration | minutes | milliseconds |
| Writes | yes | never |

`get_or_create` inside the API is a bug disguised as convenience. Point it at a
wrong path and it silently creates an empty collection: the app boots, `/health`
returns `ok`, and every answer is a `404`. `get_collection` fails at startup
with a sentence naming the collection. An empty index is rejected for the same
reason:

```python
if self._col.count() == 0:
    raise RuntimeError(f"Collection '{self._collection_name}' is empty. Run ingest first.")
```

This is the same rule as migrations: `npm run migrate` creates tables, request
handlers only read them.

### The embedding model must match the index

Vectors only compare meaningfully within one embedding space. Query an index
built with model A using model B and you get either a dimension error or —
worse — plausible nonsense with no error at all.

`/ready` reports `embed_model` for exactly this reason: if someone changes
`.env` without re-ingesting, it is visible.

### Headings stay inside the chunk text

```python
"text": f"{section}. {body}"
```

Embeddings are computed from `text`, not from metadata. Without the heading, the
Refunds passage contains no form of the word "refund" and a question about
refunds cannot find it. Metadata is for filtering; matching happens on text.

### The cache key carries the model and the index version

```python
payload = {"q": question.strip().lower(), "k": top_k, "s": section,
           "em": embed_model, "cm": chat_model, "iv": index_version}
return "ask:" + hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()[:32]
```

Anything that can change the answer belongs in the key. Leaving out
`index_version` is the expensive mistake: update the policy document, re-ingest,
and customers keep receiving the old answer until the TTL expires. Because the
version is part of the key, a rebuilt index retires every old entry by itself.

`sort_keys=True` guards against key-order differences producing two entries for
the same logical request.

### The cache can fail; the API cannot

```python
def get(self, key):
    try:
        raw = self._r.get(key)
    except Exception:
        return None          # cache down = miss, not a crash
```

This is the one place where swallowing an exception is correct: no answer
becomes wrong, only slower. And it is not actually hidden — `/ready` reports
`cache: redis:down`.

### Rate limiting runs after auth and before validation

**After auth**, so limits are per API key rather than per IP. Fifty people
behind one office NAT do not consume each other's quota, and a request with no
key never reaches the limiter:

```python
def test_401_comes_before_429(secure_client):
    for _ in range(10):
        r = secure_client.post("/ask", json=ASK)
    assert r.status_code == 401
```

**Before validation**, so malformed requests still count. Otherwise garbage is
free and the limit protects nothing.

Every response carries `X-RateLimit-Limit`, `X-RateLimit-Remaining` and
`X-RateLimit-Reset` — not only the `429` — so a well-behaved client can slow
down before being rejected.

### API keys are compared in constant time

```python
if secrets.compare_digest(key, secret):
```

`==` returns as soon as it finds a mismatch, so a nearly-correct key takes
measurably longer. `compare_digest` always compares the whole string.

### Everything that can fail happens before the first streamed byte

```python
hits = await _retrieve(retriever, req, settings)   # may raise 400/404

async def event_stream():
    yield _sse("sources", {"sources": hits})
    ...
```

Once `StreamingResponse` begins, `200` has been sent and cannot be withdrawn.
A test guards it:

```python
assert r.status_code == 400
assert "event:" not in r.text
```

`sources` is sent first because retrieval takes ~50 ms and generation takes
seconds; the user sees which passages are being read long before the answer
appears.

### Streaming filters on the node, not just on content

```python
if meta.get("langgraph_node") != "model":
    continue
```

`stream_mode="messages"` yields every message including tool results. Without
the filter, internal JSON lands on the customer's screen. That is a data leak,
not a display bug.

### Tracebacks are logged, never returned

```python
return JSONResponse(status_code=500, content={"detail": {
    "error": "internal_error",
    "message": "Something went wrong on our side.",
    "request_id": rid,
}})
```

Tracebacks contain file paths, library versions and sometimes data. The client
gets an id; the log gets the stack. Support asks for the id and the exact
request can be found.

### Metrics use the route template, not the URL

```python
path = request.scope.get("route").path if request.scope.get("route") else request.url.path
```

`request.url.path` would produce one counter per order id. Route templates keep
cardinality bounded — the most common way teams break a metrics backend. Health
and docs endpoints are excluded so that probes do not drown the real traffic.

---

## Measured behaviour

Real numbers from a MacBook Air running `qwen2.5:7b` locally:

```json
{
  "counters": {"requests_total": 3, "status_200": 3, "path_/ask": 3},
  "latency_ms": {"p50": 3533.7, "p95": 9465.9, "p99": 9465.9, "max": 9465.9, "samples": 3},
  "error_rate": 0.0
}
```

Three samples, so `p95` and `p99` are just `max` — percentiles need volume
before they mean anything. What the numbers do establish: a synchronous request
can take nine seconds. That is why `/ask/stream` exists, and why the cache
matters more than any other optimisation here.

A repeat question is a **31 ms** round trip end to end, curl startup included:

```
latency_ms: 0,  cached: true
curl ... 0.031 total
```

Percentiles rather than averages: with 99 cached requests at 2 ms and one real
request at 8000 ms, the average is 82 ms and looks healthy. `p99` is 8000 ms and
tells the truth.

---

## Testing

67 tests, about 5 seconds, no Ollama required.

```bash
pytest -q                          # everything
pytest tests/test_stream.py -v     # one file, with names
pytest -k "cache and key" -v       # by name
pytest -x                          # stop at the first failure
pytest -s                          # show print() output
```

| Faked | Real |
|---|---|
| `fake_embed` — deterministic, no network | Chroma index, on disk, in a temp dir |
| `FakeLLM` — scripted answer | FastAPI app, routing, middleware, SSE |

Fake what is slow, expensive or non-deterministic; keep everything else real.

What the suites cover:

| File | |
|---|---|
| `test_api.py` | Retrieval, filters, validation, error codes |
| `test_ingest.py` | Chunker contract, index building, idempotency |
| `test_stream.py` | SSE event order, reassembly, errors before the stream |
| `test_cache.py` | Key derivation, TTL, eviction, Redis round trip, Redis down |
| `test_security.py` | Auth, per-key limits, header values, 401 before 429 |
| `test_observability.py` | Request ids, 500 handling, metrics, JSON formatter |

Two test-infrastructure lessons cost real time:

**Tests must not read the developer's `.env`.** Adding `API_KEYS` to `.env`
broke seventeen tests that predated authentication. An autouse fixture now
clears every application variable and disables the `.env` file, and each fixture
declares what it needs. Tests that depend on local config pass on one machine
and fail on another.

**`TestClient` re-raises server exceptions by default**, so the 500 handler was
never exercised until `raise_server_exceptions=False` was passed.

---

## Docker

```bash
docker build -t shopkart-rag .        # the trailing dot is the build context
docker compose up --build
docker compose run --rm api python -m app.ingest
docker compose down                   # -v also deletes the index volume
```

| Command | |
|---|---|
| `docker compose logs -f api` | follow the logs |
| `docker compose ps` | what is running, and whether it is healthy |
| `docker compose exec api sh` | a shell inside the container |
| `docker compose exec api env \| sort` | what configuration actually arrived |
| `docker compose config` | the fully resolved compose file |
| `docker compose build --no-cache` | rebuild ignoring the cache |

### Why the Dockerfile is ordered this way

```dockerfile
COPY requirements.txt .
RUN pip install --no-cache-dir -r requirements.txt
COPY app/ ./app/
```

Docker caches each layer. Dependencies change rarely, code changes constantly,
so the expensive step goes first. Editing `app/main.py` rebuilds in seconds;
`COPY . .` first would rerun `pip install` every time.

### Other details

- `PYTHONUNBUFFERED=1` — without it `docker logs` stays empty
- `USER appuser` — containers should not run as root
- `HEALTHCHECK` — uses the same `/health` endpoint
- `--host 0.0.0.0` — the default `127.0.0.1` is unreachable from outside the
  container, the single most common Docker mistake
- no `--reload` — that is a development flag

### Networking

| Name inside the container | Means |
|---|---|
| `localhost` | **the container itself**, not your machine |
| `host.docker.internal` | your machine — where Ollama runs |
| `redis` | the other compose service, by service name |

### `.dockerignore`

The build context for this project is **138 KB**. Without `.dockerignore` it
would include `venv/`, `chroma_db/` and `.git/` — hundreds of megabytes sent on
every build. It also keeps `.env` out of the image, which is the line that
matters most.

---

## Sharing it

Send the repository, not the image. `docker-compose.yml` contains `build: .`,
so the recipient builds for their own architecture and the whole problem
disappears.

```bash
git clone <REPO_URL> production-rag-api
cd production-rag-api
cp .env.example .env        # set your own API_KEYS
# follow SETUP.md
```

They still need Ollama and both models locally (~5 GB).

If an image really has to be shared, remember that an image built on Apple
Silicon is `arm64` and will not run on an Intel or Windows machine:

```bash
docker buildx build --platform linux/amd64,linux/arm64 \
  -t <user>/shopkart-rag:0.3.0 --push .
```

Before pushing anywhere public, confirm no secrets travelled:

```bash
docker run --rm shopkart-rag ls -la /app          # no .env
docker run --rm shopkart-rag env | grep -i key    # empty
```

---

## Troubleshooting

| Message | Cause | Fix |
|---|---|---|
| `Cannot connect to the Docker daemon` | Docker Desktop not running | `open -a Docker`, wait for the whale icon |
| `docker buildx build requires 1 argument` | missing build context | `docker build -t name .` — note the dot |
| `Connection refused` on port 11434 | Ollama not running, or `localhost` used inside a container | `ollama serve`; check `docker compose config \| grep OLLAMA` |
| `Collection ... does not exist` | index not built | `python -m app.ingest` |
| `Collection ... is empty` | ingest produced nothing | check `DOC_PATH` |
| `Missing API key` | no `X-API-Key` header | Swagger **Authorize**, or `-H 'X-API-Key: ...'` |
| `Unknown section 'string'` | Swagger's placeholder was sent | remove the `section` line, or use a name from `/ready` |
| `model 'qwen2.5:7b' not found` | model not pulled | `ollama pull qwen2.5:7b` |
| `ModuleNotFoundError: No module named 'app'` | pytest run without the project root on the path | `pytest.ini` with `pythonpath = .`, plus `conftest.py` |
| `bad interpreter` after renaming the folder | venv paths are absolute | `rm -rf venv && python3 -m venv venv && pip install -r requirements.txt` |
| Curl shows nothing for `/ask/stream` | curl is buffering | add `-N` |

Every response carries an `X-Request-ID`. Include it when reporting a problem —
the logs can be searched by it.

---

## Project layout

```
production-rag-api/
├── app/
│   ├── main.py            app factory, lifespan, middleware wiring
│   ├── config.py          typed settings; invalid config fails at boot
│   ├── schemas.py         request/response models and OpenAPI examples
│   ├── deps.py            dependency providers
│   ├── retriever.py       opens the Chroma index and searches it
│   ├── embeddings.py      the embedding function, injectable for tests
│   ├── chunker.py         markdown to section chunks
│   ├── ingest.py          index builder — offline, never called by the API
│   ├── llm.py             prompt construction, answer and stream
│   ├── cache.py           cache protocol, in-memory and Redis, key derivation
│   ├── security.py        API keys and the rate limiter
│   ├── observability.py   request ids, formatters, metrics, error handler
│   └── routers/
│       ├── ask.py         /ask and /ask/stream
│       └── health.py      /health and /ready
├── tests/                 67 tests, no Ollama required
├── docs/
│   └── shopkart_policies.md
├── conftest.py            shared fixtures, environment isolation
├── pytest.ini
├── Dockerfile
├── docker-compose.yml
├── .dockerignore
├── .env.example
├── SETUP.md               the version to hand to someone else
├── stream_demo.html       minimal SSE client
└── requirements.txt
```

---

## Known gaps

Listed because they are real, not because they are planned.

- **No authorisation, only authentication.** A valid key can read every policy;
  there is no notion of which customer is asking.
- **Fixed-window rate limiting** permits a double burst across a window
  boundary. A sliding window or token bucket would not.
- **The index is rebuilt by hand.** Editing the document and forgetting to run
  ingest leaves the API serving old content, with no warning.
- **`MIN_SCORE` defaults to `0.0`**, so a weak match is still returned. The
  threshold that would correctly reject "do you ship to Nepal?" has not been
  measured.
- **Metrics live in process memory.** With more than one worker each has its
  own, and a restart loses them. Prometheus is the real answer.
- **In-memory cache with multiple workers** gives each worker its own copy.
  Redis is required beyond one process.
- **No tracing.** Request ids are logged but not propagated to Ollama or Chroma,
  so a slow request cannot be attributed to a stage.
- **Ollama has no server-side timeout budget**, only the client's
  `REQUEST_TIMEOUT_S`.
- **No answer-quality evaluation.** The plumbing is tested; whether the answers
  are correct across many phrasings is not measured.

---

## Versions

| | |
|---|---|
| Python | 3.12 (image) / 3.14 (dev) |
| FastAPI | 0.141 |
| Pydantic | 2.13 |
| ChromaDB | 1.5 |
| Redis | 7 (alpine) |
| Models | `nomic-embed-text`, `qwen2.5:7b` via Ollama |

Run `pip freeze | grep -E 'fastapi|chroma|redis|pydantic|uvicorn'` and replace
this table with the exact versions on this machine.