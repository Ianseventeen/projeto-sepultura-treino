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
| AC-1 | `GET /health` returns 200, JSON content type, body `{"status":"ok"}`, and does not alter counter state. | Four endpoints #1 | medium | verified |
| AC-2 | A newly started service returns `GET /counter` -> 200 `{"value":0}`; repeated reads return the same value. | Overview, #2 | medium | verified |
| AC-3 | `POST /counter/increment` returns 200 `{"value":<n+1>}` and adds exactly 1; next read returns that new value. | #3, shared-state rules | high | verified |
| AC-4 | `POST /counter/increment` accepts an empty body or `{}` and behaves identically; every request increments once. | #3, rules | medium | verified |
| AC-5 | `POST /_test/reset` with `{"value":N}` returns 204 with empty body and synchronously replaces the value; next read sees `N`; repeated resets leave no earlier state. | #4, reset rules | high | verified |
| AC-6 | All clients/connections share one counter; after reset to 7, increments yield 8 then 9 and a read returns 9. | shared-state rules | medium | verified |
| AC-7 | Concurrent increments are exact: N simultaneous increments from base B all return 200, produce distinct consecutive values, and final value is B+N (no lost updates); concurrent resets/increments are linearizable. | shared state, limits, concurrency | high | verified |
| AC-8 | Service binds `0.0.0.0`, listens on `PORT` env var, and defaults to 8080 when `PORT` is unset. | Deliverable | high | verified |
| AC-9 | Every request responds within 5 s (reset within 10 s) under normal and concurrent load. | Limits | high | verified |
| AC-10 | `stage-1/` contains source, `Dockerfile`, `RUN.md`; the documented command builds and starts with no manual steps; container is healthy within 60 s; dependencies installed at build; no runtime network; fits 2 CPUs / 3 GiB. | Deliverable | high | verified |
| AC-11 | JSON responses carry `Content-Type: application/json` (with optional charset); status codes and bodies match exactly; 204 has empty body. | Four endpoints, intro | medium | verified |

High-risk criteria (AC-3, AC-5, AC-7, AC-8, AC-9, AC-10) were built and verified
first.

## Blueprint (as built)

Approach: a single Python 3.12 stdlib HTTP service in one file, using
`ThreadingHTTPServer` and one `threading.Lock` around a module-level integer.
Reason: zero runtime dependencies, tiny image, trivially linearizable shared
counter, meets every stage-1 rule.

### Components and file ownership

| File | Owner | Purpose |
|------|-------|---------|
| `stage-1/app.py` | @builder | HTTP server, routing, counter state and lock. |
| `stage-1/Dockerfile` | @builder | Builds the runnable image; copies `app.py`; healthcheck; `PORT=8080`. |
| `stage-1/RUN.md` | @builder | Short copyable build-and-run command. |
| `tests/stage1_acceptance.py` | @builder (acceptance work item 1-2) | Black-box acceptance tests for AC-1..AC-7, AC-9, AC-11; AC-8/AC-10 covered by Docker checks. |
| `NOTES.md` | @lead | Shared plan, decisions, criterion tracking. |

`stage-1/passwords.py` and the unrelated starter auth endpoints were removed;
stage 1 has no accounts or tokens.

### Interfaces (module-level in `app.py`)

- State: module-level `_value: int = 0` guarded by `_lock = threading.Lock()`.
  - Reads copy `_value` under `_lock`.
  - Increment does `_value += 1` and reads the new value under `_lock`.
  - Reset assigns `_value = n` under `_lock`; synchronous.
- `Handler(BaseHTTPRequestHandler)`:
  - `protocol_version = "HTTP/1.1"`; default logging silenced.
  - `_read_body() -> bytes`: drains exactly `Content-Length` bytes (0 when absent
    or unparsable) so keep-alive framing stays valid.
  - `_send(status, obj=None)`: `obj is None` -> empty body, `Content-Length: 0`,
    no Content-Type; otherwise compact JSON with
    `Content-Type: application/json` and `Content-Length`.
  - `do_GET`: reads path before `?`; `/health` -> 200 `{"status":"ok"}` (no state
    touch); `/counter` -> 200 `{"value": v}`; else 404 JSON error.
  - `do_POST`: reads path before `?`; `/counter/increment` -> increment under
    lock, 200 `{"value": v}` (body treated as opaque, always one increment);
    `/_test/reset` -> parse JSON object, require integer (not bool) `value` in
    `[0, 1000000]`, reset under lock and return 204 empty; invalid reset body ->
    400 JSON error with no state change; else 404 JSON error.
- `Server(ThreadingHTTPServer)`: `daemon_threads = True`,
  `request_queue_size = 128`.
- Startup: `port = int(os.environ.get("PORT", "8080"))`; serve on `("0.0.0.0",
  port)`.

### Storage, durability, concurrency

- Storage: in-memory Python `int`; a fresh process starts at 0. Stage 1 has no
  durability requirement and explicitly allows memory-only storage; a hard stop
  or container restart resets the counter to 0 by design.
- Concurrency: every read/mutation acquires the single lock; reset and increment
  are linearizable. Threaded server accepts many simultaneous connections.

### Packaging and build sequence

- `Dockerfile`: `FROM python:3.12-alpine`, `WORKDIR /app`, `COPY app.py ./`,
  `ENV PORT=8080`, `EXPOSE 8080`, `HEALTHCHECK` polling
  `http://127.0.0.1:$PORT/health`, `CMD ["python", "-u", "app.py"]`. No pip
  installs needed; no network at run time.
- `RUN.md`: `docker build -t toy-counter . && docker run --rm -p 8080:8080
  toy-counter` (copyable sequence, run from `stage-1/`).
- Build sequence: (1) walking skeleton: Dockerfile builds, container starts,
  `/health` answers; (2) `/counter` read; (3) `/counter/increment` with body
  draining; (4) `/_test/reset`; (5) lock/connection stress check; (6) RUN.md;
  (7) separate acceptance-test work item committed and run against the service
  commit.

## Decisions on ambiguity (lead)

1. Invalid/malformed bodies are not part of the spec. Implemented: reset with
   malformed/non-object/out-of-range body returns 400 JSON error with no state
   change (initial sketch suggested 422; builder used 400; spec fixtures are
   always valid, so accepted as specified-enough). Increment treats its body as
   opaque and always increments once; valid empty/`{}` bodies behave identically
   as required.
2. Reset reads only `value` and ignores extra fields in the fixture object;
   reason: fixtures are guaranteed valid and only `value` is specified.
3. Unknown paths/methods responses are unspecified; implementation returns 404
   JSON errors with no state change.
4. The counter is an unbounded Python integer once incremented; reset values are
   limited to the specified `[0, 1000000]`.
5. `PORT` is parsed as an integer from the environment with default `8080`.
6. Paths are matched literally (not trailing-slash normalized); spec paths are
   exact.
7. No spec-tester or optimizer seat exists in this room. Per owner briefing,
   @builder received acceptance testing as a separate work item (1-2) on its own
   files; @lead coordinated, reviewed the diff, and independently ran final
   checks.

## Verification evidence (stage 1)

- Implementation commit: `2d7d0cf8540fc48825b400ad48ba1d605c346ac7` (builder;
  `stage-1/app.py`, `stage-1/Dockerfile`, `stage-1/RUN.md`; `passwords.py`
  removed).
- Acceptance tests commit: `8195a2bc6a76ebdcf3e1d163fa1b63fd0ef629d8` (builder;
  `tests/stage1_acceptance.py`, separate work item 1-2).
- Builder reports:
  - REPORT 1-1 DONE: Docker build/run, curl checks on four endpoints (reset 204
    empty, 7 -> 8 -> 9 -> read 9), 200 parallel increments final 200,
    `PORT=9091` serves on 9091, unset `PORT` serves on 8080.
  - REPORT 1-2 DONE: fresh container healthy in ~2 s; tests run from a
    `python:3.12` container against the service -> Ran 15 tests, OK, 0 failures.
- Lead independent verification on commit `8195a2b` (current HEAD before notes
  commit):
  - `docker build -t toy-stage1-lead stage-1` -> success (2.04 s); image config
    `CMD [python -u app.py]`, `ENV PORT=8080`.
  - `docker run --cpus 2 --memory 3g -p 18080:8080` -> HEALTHCHECK healthy in
    5.67 s (under 60 s limit).
  - `docker exec toy-lead-verify python /tests/stage1_acceptance.py` -> Ran 15
    tests in 1.093 s, OK, 0 failures.
  - Manual HTTP: `GET /health` -> 200 `application/json` `{"status": "ok"}`;
    `POST /_test/reset {"value":7}` -> 204, empty body; increment empty ->
    `{"value": 8}`; increment `{}` -> `{"value": 9}`; `GET /counter` ->
    `{"value": 9}`; container restart -> `GET /counter` `{"value": 0}`.
  - `PORT` override: `-e PORT=9091 -p 18091:9091` -> health 200 at
    `127.0.0.1:18091` within 1.27 s; increment -> `{"value": 1}`.
  - No runtime network: `--network none` container becomes healthy; container-
    local `GET /health` 200 and `POST /counter/increment` -> `{"value": 1}`.
  - No lingering containers/images from lead verification (cleaned up).
- Review: no cross-review seats available; @builder self-checked, @lead
  reviewed the full diff and reproduced all checks. No confirmed defects.
- Known minor notes: 204 carries `Content-Length: 0` with an empty body (RFC
  9110 discourages Content-Length on 204; no functional impact observed).
  Invalid reset body returns 400 (unspecified; fixtures always valid).

## Criterion tracking

- AC-1..AC-11: verified (see verification evidence above).
- Stage gate: all criteria verified; acceptance test suite 15/15 PASS on
  implementation `2d7d0cf` with tests `8195a2b`; final hash posted in final
  report.

## Handoff log

- Baseline NOTES.md committed by lead at `54409445428576ebd8c2b6812fa6584ca3aae4fa`.
- WORK ITEM 1-1 (service) dispatched to @builder -> DONE at `2d7d0cf`.
- WORK ITEM 1-2 (separate acceptance tests/verification) dispatched to @builder
  -> DONE at `8195a2b`, tests PASS on `2d7d0cf`.
- Lead independent Docker/HTTP verification PASS; NOTES updated and committed.
