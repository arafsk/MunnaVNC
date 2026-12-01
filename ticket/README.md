# munnavnc-ticket

The pairing ticket format shared by the account backend and the relay.

A ticket is `base64url(payload_json) "." base64url(HMAC-SHA256(key, payload))`:

```json
{ "channel": "<32 random bytes>", "side": "device" | "viewer",
  "device": "<device id>", "exp": <unix seconds> }
```

The backend mints tickets, the relay verifies them. Both sides need the same
key (`RELAY_TICKET_KEY`), so they agree without a network call, and the grant
check stays in the one service that knows about teams and permissions.

This crate is a separate crate on purpose: the backend and the relay are
separate services with separate lock files, and a copy of this code in each
would be a copy that drifts.

```rust
let payload = TicketPayload { channel, side: Side::Viewer, device, exp };
let ticket = munnavnc_ticket::sign(&payload, &key);
let payload = munnavnc_ticket::verify(&ticket, &key, now)?;
```

`verify` checks the signature in constant time and refuses an expired ticket.
