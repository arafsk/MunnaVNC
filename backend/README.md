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
| POST | `/login` | — | `{ email, password }` → `{ token, user }`, or `{ mfa_required: true, mfa_token }` if TOTP is enabled |
| POST | `/refresh` | Bearer | rotate: → `{ token, user }`; the old token is deleted in the same transaction (single-use) |
| POST | `/logout` | Bearer | invalidate the token |
| GET | `/me` | Bearer | `{ id, email }` for the token's user |
| POST | `/mfa/enroll` | Bearer | generate a TOTP secret → `{ secret, url }` (pending until confirmed) |
| POST | `/mfa/confirm` | Bearer | `{ code }` → 204; enables TOTP for the account |
| POST | `/mfa/login` | — | `{ mfa_token, code }` → `{ token, user }` (second login step) |
| POST | `/orgs` | Bearer | `{ name }` → the new org; caller becomes `owner` |
| GET | `/orgs` | Bearer | orgs the caller belongs to, with their `role` |
| GET | `/orgs/{id}` | Bearer | org detail + member list (members only) |
| PATCH | `/orgs/{id}` | Bearer | `{ name }` → rename the org (admin/owner) |
| DELETE | `/orgs/{id}` | Bearer | delete the org (owner only) |
| POST | `/orgs/{id}/members` | Bearer | `{ email, role? }` → add a member (admin/owner; role defaults to `member`). An address with no account here gets a plain "not on this server" answer |
| PATCH | `/orgs/{id}/members/{user_id}` | Bearer | `{ role }` → change a role, or `"owner"` to transfer ownership (owner only) |
| DELETE | `/orgs/{id}/members/{user_id}` | Bearer | remove a member; members may remove themselves. Grants made through this org are deleted with the membership |
| POST | `/devices` | Bearer | `{ name, host, port }` → the new device, owned by the caller |
| GET | `/devices` | Bearer | devices the caller owns plus those shared with them, each with `role` (`owner`/`view`/`control`) and `owner_email` |
| PATCH | `/devices/{id}` | Bearer | `{ name?, host?, port? }` (owner only) |
| DELETE | `/devices/{id}` | Bearer | delete the device and its grants (owner only) |
| POST | `/devices/{id}/shares` | Bearer | `{ email, permission, org_id? }` → 204; owner only, target must be in the org the grant is bound to (`org_id` defaults to the oldest org both of them share) |
| POST | `/devices/{id}/relay` | Bearer | the device half of a relay session: `{ channel, ticket, side, expiresAt }` (owner only; rotates the channel) |
| POST | `/devices/{id}/relay/ticket` | Bearer | the viewer half of the device's current relay session (a live grant is required) |
| GET | `/devices/{id}/shares` | Bearer | `[{ user_id, email, permission, org_id, org_name, active }]` (owner only) |
| PATCH | `/devices/{id}/shares/{user_id}` | Bearer | `{ permission }` → 204 (owner only) |
| DELETE | `/devices/{id}/shares/{user_id}` | Bearer | revoke a grant → 204 (owner only) |

Auth is `Authorization: Bearer <token>`. Tokens are opaque 32-byte values; the
server stores their SHA-256 hash, so a database leak does not leak usable
tokens. Passwords are hashed with Argon2.

A session lasts 30 days from login. `POST /refresh` rotates it: the old row is
deleted and the replacement inserted in one transaction with the **same**
`created_at`/`expires_at`, so renewing issues a new secret without extending the
session. The delete is conditional (`rows_affected() == 0` → 401), so a token
cannot be exchanged twice and a token copied off the wire dies at the first
legitimate rotation. The app exposes this as **Renew session** on the Account
page.

MFA is TOTP (SHA1, 6 digits, 30-second step, 1 step of skew). Once confirmed,
`/login` returns a 5-minute `mfa_token` instead of a session token; exchange it
at `/mfa/login` with a current code to get the real session token. A challenge
is single-use and burns after 5 wrong codes, and each accepted step is recorded
so a code cannot be replayed. `/mfa/enroll` refuses while MFA is already enabled
(changing an active factor needs a recovery flow, not yet implemented).
Confirming MFA also deletes the account's other sessions, so a session created
with a stolen password cannot outlive enrollment.

Roles are ordered `owner > admin > member`. An admin may add/remove members but
cannot grant admin or touch an admin/owner; only the owner can rename the org,
change roles, or delete it. The owner is never removed or demoted, and can hand
ownership to another member (who becomes owner while the caller becomes admin).

Device sharing is a per-user grant (`view` or `control`), and every grant is
**bound to the org it was made through** — `device_shares.org_id`. A grant only
counts while the owner and the viewer are still members of *that* org, and the
join is re-checked on every read rather than cached, so revoking a grant takes
effect on the next list.

The binding is what makes a revoke durable. Leaving an org deletes the grants
made through it, so re-adding the member — or creating a new org with them in
it — cannot revive an old grant; only a fresh grant can. Without that binding
anyone could re-arm an ex-teammate's access, because creating an org and adding
a member to it needs no consent from the member.

An org-wide "share with the team" can be added later as sugar that expands to
these grants.

### Relay pairing

The backend mints the pairing tickets the relay checks; it never proxies
traffic. `POST /devices/{id}/relay` (owner) rotates the device's channel and
returns the **device** half; `POST /devices/{id}/relay/ticket` returns the
**viewer** half, and only to somebody with a grant that is live right now —
that check is where the permission belongs, because the relay has no idea who
is connecting.

Both halves carry the same channel id, and the channel is rotated every time
the device offers a session, so one channel is good for one session.

`RELAY_TICKET_KEY` must be set to the same value the relay uses. Without it
the backend refuses to mint tickets and says so rather than minting tickets
nobody can verify. The ticket format lives in the `ticket/` crate, because it
is a contract between two services.

One residual leak: an org admin can still tell a registered address from an
unregistered one when adding a member, because adding a known address succeeds
and adding an unknown one does not. Closing that needs an invitation flow
(an invite for an address that has no account yet), which is not implemented.
The share endpoint has no such gap — both an unknown address and one without a
shared team get the same answer.

## Test

```bash
cargo test
```

Integration tests run against an in-memory SQLite database.
