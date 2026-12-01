# The MunnaVNC relay

A public service that pairs two byte streams. Both ends dial out, so neither
the viewer nor the machine being shared needs an open port — that is the whole
point of the relay: it is the only thing that has to be reachable.

## What it does, and what it deliberately does not

The relay connects two WebSockets and copies bytes between them. It does not
speak RFB, does not parse frames, does not know who is on either end, and
keeps nothing about a session once the sockets close. It logs connection
metadata (channel id, device id, byte counts) and nothing else.

That ignorance is deliberate. Because the relay only ever sees opaque bytes,
the E2E phase can encrypt a channel end to end and the relay still works —
it cannot read what it forwards.

## Pairing tickets

The account backend decides who may reach which device; the relay only
checks that a ticket was signed with the shared key and has not expired.

```
POST /devices/{id}/relay          (owner)        -> the device half
POST /devices/{id}/relay/ticket   (with a grant) -> the viewer half
```

Both halves carry the same **channel** id. The device half rotates the
channel every time it offers a session, so a channel is good for one session
only: a ticket that leaks cannot be replayed into a second one.

A ticket is `base64url(payload) "." base64url(HMAC-SHA256(key, payload))`; the
payload names the channel, which half it opens, the device, and when it
expires. The format lives in the `ticket/` crate, because it is a contract
between two services and a copy of it in each would be a copy that drifts.

## Running it

```bash
RELAY_TICKET_KEY=<at least 32 characters> BIND_ADDR=0.0.0.0:8081 cargo run
```

`RELAY_TICKET_KEY` must be the same value the account backend uses. Without
it the backend refuses to mint tickets and says so, rather than minting
tickets nobody can verify.

| Variable | Meaning |
|---|---|
| `RELAY_TICKET_KEY` | The HMAC key tickets are signed with. At least 32 characters. |
| `BIND_ADDR` | Where to listen. Defaults to `0.0.0.0:8081`. |
| `RUST_LOG` | Log filter. Defaults to `info`. |

The relay is meant to run behind TLS. Without it, the tickets travel in the
clear and anyone who sees one can join the session.

## Endpoints

| Method | Path | What |
|---|---|---|
| GET | `/ws?channel=<id>&ticket=<signed>` | Open one half of a channel. |
| GET | `/health` | Liveness. |

A ticket signed with another key, an expired ticket, and a ticket whose
channel does not match the query all get the same answer: nothing.

## Tests

```bash
cargo test
```

- `ticket.rs` — the format: right key, wrong key, expired, tampered, rubbish.
- `channel.rs` — the pairing rules: a channel waits for its peer, pairs with
  the other half, and is used up afterwards.
- `tests/relay.rs` — the service: bytes flow both ways, a foreign ticket is
  refused, an expired ticket is refused, two halves of the same kind do not
  make a session.
- `tests/end_to_end.rs` — the whole chain: the account backend mints the
  tickets, the relay verifies them, and RFB bytes flow between the two ends.
