# Run

```
docker build -t toy-counter . && docker run --rm -p 8080:8080 toy-counter
```

Listens on 0.0.0.0:$PORT (default 8080). Endpoints: `GET /health`, `GET /counter`,
`POST /counter/increment`, `POST /_test/reset` with `{"value": N}` (204).
State is in memory; the counter starts at 0.
