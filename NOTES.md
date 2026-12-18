# Stage 1 - toy shared counter

Working notes for the band. Repository: `C:\Users\Cliente\band-work\toy-result`.
Stage folder: `stage-1/`. Stage 1 specification is the only specification in scope.

## Specification summary (stage 1)

- Deliver source, `Dockerfile`, and short `RUN.md` in `stage-1/`. The command in
  `RUN.md` builds and starts the service with no manual steps.
- Bind `0.0.0.0`, port from `PORT` (default `8080`).
- Docker build/start healthy within 60 seconds. Limits: 2 CPUs, 3 GiB memory,
  5 s per request (10 s for reset). Dependencies installed during image build;
  no runtime internet.
- In-memory storage is fine; counter starts at `0` when the service starts.
- All endpoints public; JSON responses use `Content-Type: application/json`
  (charset allowed).
  1. `GET /health` -> `200 {"status":"ok"}`, no effect.
  2. `GET /counter` -> `200 {"value":<n>}`, no effect.
  3. `POST /counter/increment` -> `200 {"value":<n+1>}`, adds exactly 1.
  4. `POST /_test/reset` with `{"value":N}` -> `204` empty body, synchronously
     replaces the value with `N`.
- All clients share the counter. Increment accepts empty body or `{}`. Every
  request is a new increment.
- Reset fixtures are always valid objects with an integer value in
  `[0, 1000000]`. Reset is called repeatedly and no earlier state may remain.
- No accounts, tokens, idempotency keys, or database.

## Acceptance criteria

| AC | Behaviour (observable) | Spec source | Risk | Status |
|----|------------------------|-------------|------|--------|
| AC-1 | `GET /health` returns 200, JSON content type, body `{"status":"ok"}`, and does not alter counter state. | Four endpoints #1 | medium | todo |
| AC-2 | A newly started service returns `GET /counter` -> 200 `{"value":0}`; repeated reads return the same value. | Overview, #2 | medium | todo |
| AC-3 | `POST /counter/increment` returns 200 `{"value":<n+1>}` and adds exactly 1; next read returns that new value. | #3, shared-state rules | high | todo |
| AC-4 | `POST /counter/increment` accepts an empty body or `{}` and behaves identically; every request increments once. | #3, rules | medium | todo |
| AC-5 | `POST /_test/reset` with `{"value":N}` returns 204 with empty body and synchronously replaces the value; next read sees `N`; repeated resets leave no earlier state. | #4, reset rules | high | todo |
| AC-6 | All clients/connections share one counter; after reset to 7, increments yield 8 then 9 and a read returns 9. | shared-state rules | medium | todo |
| AC-7 | Concurrent increments are exact: N simultaneous increments from base B all return 200, produce distinct consecutive values, and final value is B+N (no lost updates); concurrent resets/increments are linearizable. | shared state, limits, concurrency | high | todo |
| AC-8 | Service binds `0.0.0.0`, listens on `PORT` env var, and defaults to 8080 when `PORT` is unset. | Deliverable | high | todo |
| AC-9 | Every request responds within 5 s (reset within 10 s) under normal and concurrent load. | Limits | high | todo |
| AC-10 | `stage-1/` contains source, `Dockerfile`, `RUN.md`; the documented command builds and starts with no manual steps; container is healthy within 60 s; dependencies installed at build; no runtime network; fits 2 CPUs / 3 GiB. | Deliverable | high | todo |
| AC-11 | JSON responses carry `Content-Type: application/json` (with optional charset); status codes and bodies match exactly; 204 has empty body. | Four endpoints, intro | medium | todo |

High-risk criteria (AC-3, AC-5, AC-7, AC-8, AC-9, AC-10) are built and verified
first.

## Blueprint

Approach: a single Python 3.12 stdlib HTTP service in one file, using
`ThreadingHTTPServer` and one `threading.Lock` around a module-level integer.
Reason: zero runtime dependencies, tiny image, trivially linearizable shared
counter, meets every stage-1 rule.

### Components and file ownership

| File | Owner | Purpose |
|------|-------|---------|
| `stage-1/app.py` | @builder | HTTP server, routing, counter state and lock. |
| `stage-1/Dockerfile` | @builder | Builds the runnable image; copies `app.py`; no network at run time. |
| `stage-1/RUN.md` | @builder | Short build-and-run command. |
| `tests/stage1_acceptance.py` | @builder (acceptance work item 1-2) | Black-box acceptance tests for AC-1..AC-11. |
| `NOTES.md` | @lead | Shared plan, decisions, criterion tracking. |

`stage-1/passwords.py` and the unrelated starter auth endpoints are removed or
replaced; stage 1 has no accounts or tokens.

### Interfaces (module-level in `app.py`)

- `Counter` (module-level singleton `COUNTER`), backed by `int` and
  `threading.Lock`:
  - `get() -> int`: returns current value under lock.
  - `increment() -> int`: adds exactly 1 under lock, returns new value.
  - `reset(value: int) -> None`: replaces value under lock; synchronous.
- `Handler(BaseHTTPRequestHandler)`:
  - `protocol_version = "HTTP/1.1"`.
  - `read_body() -> bytes | None`: drains exactly `Content-Length` bytes; returns
    raw bytes (empty when no body); always fully consumes body so keep-alive
    framing stays valid.
  - `parse_json_object(raw) -> dict | None`: empty -> `{}`; valid JSON object ->
    dict; malformed/non-object -> `None`.
  - `send_json(status, payload)`: serializes compact JSON, always sends
    `Content-Type: application/json; charset=utf-8` when body present,
    `Content-Length`, and body. For 204: no body, `Content-Length: 0`, no
    content type.
  - `route(method)`: normalizes path with trailing slash stripped; dispatches:
    - `GET /health` -> 200 `{"status":"ok"}` (does not touch counter).
    - `GET /counter` -> 200 `{"value": COUNTER.get()}`.
    - `POST /counter/increment` -> drain body; accept empty or any JSON object;
      malformed/non-object -> 400 `{"error":{"code":"malformed_request","message":"malformed_request"}}`
      (unspecified by spec; no increment on error); else 200
      `{"value": COUNTER.increment()}`.
    - `POST /_test/reset` -> drain body; require JSON object with
      `value` being an `int` (not `bool`) in `[0, 1000000]`; invalid ->
      422 `{"error":{"code":"validation_failed","message":"validation_failed"}}`
      (spec guarantees valid fixtures); else `COUNTER.reset(value)`, 204 empty.
    - Known path with wrong method -> 405 JSON error; unknown path -> 404 JSON
      error. Neither changes state.
- `Server(ThreadingHTTPServer)`: `request_queue_size = 256`,
  `daemon_threads = True`, bound to `("0.0.0.0", port)`.
- `main()`: `port = int(os.environ.get("PORT", "8080"))`; serve forever.

### Storage, durability, concurrency

- Storage: in-memory Python `int`; a fresh process starts at 0. Stage 1 has no
  durability requirement and explicitly allows memory-only storage; a hard stop
  resets the counter by design.
- Concurrency: every read/mutation acquires the single lock; reset and increment
  are linearizable. Threaded server accepts many simultaneous connections.

### Packaging and build sequence

- `Dockerfile`: `FROM python:3.12-alpine`, `WORKDIR /app`,
  `COPY app.py ./`, `ENV PORT=8080`, `EXPOSE 8080`,
  `CMD ["python", "-u", "app.py"]`. No pip installs needed; no network at run
  time.
- `RUN.md`: `docker build -t toy-stage-1 .` and
  `docker run --rm -p 8080:8080 -e PORT=8080 toy-stage-1` (single copyable
  sequence; run from `stage-1/`).
- Build sequence: (1) walking skeleton: Dockerfile builds, container starts,
  `/health` answers; (2) `/counter` read; (3) `/counter/increment` with body
  draining; (4) `/_test/reset`; (5) lock/connection stress check; (6) RUN.md;
  (7) separate acceptance-test work item committed and run against final
  service commit.

## Decisions on ambiguity (lead)

1. Invalid/malformed increment or reset bodies are not part of the spec; return
   400 `malformed_request` for malformed/non-object JSON and 422
   `validation_failed` for invalid reset value, with no state change. Reason:
   follows scaffold error shape and never affects valid fixtures.
2. Reset reads only `value` and ignores extra fields in the fixture object;
   reason: fixtures are guaranteed valid and only `value` is specified.
3. Unknown path/method responses are unspecified; use 404/405 JSON errors with
   no state change.
4. The counter is an unbounded Python integer once incremented; reset values are
   limited to the specified `[0, 1000000]`.
5. `PORT` is parsed as an integer from the environment with default `8080`.
6. No spec-tester or optimizer seat exists in this room. Per owner briefing,
   @builder receives acceptance testing as a separate work item (1-2) on its own
   files; @lead coordinates, reviews evidence, and independently runs final
   checks.

## Criterion tracking

- AC-1..AC-11: todo.

## Handoff log

- Baseline NOTES.md created; work item 1-1 (service) to be dispatched to @builder.
