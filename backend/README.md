# MunnaVNC backend

Self-hosted account service for the M4 cloud/teams milestone. Rust + axum + SQLite.

## Run

```bash
cd backend
cargo run
```

Environment variables (all optional):

| Var | Default | Purpose |
|---|---|---|
| `DATABASE_URL` | `sqlite://munnavnc.db` | SQLite URL |
| `BIND_ADDR` | `0.0.0.0:8080` | Listen address |

## Endpoints

| Method | Path | Auth | Description |
|---|---|---|---|
| GET | `/health` | — | liveness probe |
| POST | `/register` | — | `{ email, password }` → `{ id, email }` (password ≥ 8 chars) |
| POST | `/login` | — | `{ email, password }` → `{ token, user }` |
| POST | `/logout` | Bearer | invalidate the token |
| GET | `/me` | Bearer | `{ id, email }` for the token's user |

Auth is `Authorization: Bearer <token>`. Tokens are opaque 32-byte values; the
server stores their SHA-256 hash, so a database leak does not leak usable
tokens. Passwords are hashed with Argon2.

## Test

```bash
cargo test
```

Integration tests run against an in-memory SQLite database.
