# API

Generated from the OpenAPI spec (`GET /openapi.json`). Status: the health endpoints and the widget
API (`/api/v1/widget`, ADR 0035). Breaking changes to `/api/v1` need an ADR.

The machine API for contact-center bots (`/api/agent/v1`, ADR 0023) has its own spec at
`/api/agent/v1/openapi.json` (only while the superuser publishes it); see `docs/agent-api.md`.

| Method | Path | Response |
|---|---|---|
| GET | `/healthz` | `200 {"status": "ok"}` |
| GET | `/readyz` | `200 {"status": "ok"}`, `200 {"status": "degraded"}` (data volume short of space, ADR 0040) or `503 {"status": "unavailable"}` |
| GET | `/api/v1/instance[?probe={nonce}]` | `200 {"instance_id", "scheme", "forwarded"}`: the installation's random id to every caller (public, no permission, availability-read limit, `Cache-Control: no-store`, no cookie); `scheme` (`https` or `http`, as the app saw it) and `forwarded` (`honoured`, `ignored` or `absent`, what the app did with `X-Forwarded-*`) only for the holder of the pending nonce the worker stored, else `null`; `422` for a probe value over 64 characters, `429 rate_limited` (ADR 0086) |

## Widget API (`/api/v1/widget`, ADR 0035)

Called by the `<openplanner-booking>` Web Component (`docs/widget.md`). The group must belong to
`{org}` and be switched on for embedding, else `404 {"error": "group_not_found"}`. A request
with an `Origin` must come from the organisation's allowed origins, else
`403 {"error": "origin_not_allowed"}`; a booking must carry one. Allowed origins get
`Access-Control-Allow-Origin` (no credentials). Every answer is `Cache-Control: no-store`,
`Vary: Origin`. Texts and labels follow `?lang=` (`nl`, `en`).

| Method | Path | Response |
|---|---|---|
| GET | `/api/v1/widget/texts` | `200` the texts for loading and "not available" (any origin, `Access-Control-Allow-Origin: *`) |
| GET | `/api/v1/widget/{org}/{group}/?flow=` | `200` name, intro, standalone page URL, closure notice, contact fields, honeypot name, texts; `422 flow_not_available` for an explicit `flow` that does not resolve; `409 video_unavailable` for a video service whose chain is down (ADR 0139) |
| GET | `/api/v1/widget/{org}/{group}/availability?month=YYYY-MM&day=YYYY-MM-DD&flow=` | `200` month grid, free times of the day, first free moment; `422 flow_not_available` for an explicit `flow` that does not resolve |
| POST | `/api/v1/widget/{org}/{group}/bookings` | `201 {"status": "booked", "start", "end", "label", "message"}`; `400` honeypot, `409` slot taken or group closed, `413`, `422 invalid_request` or `invalid_contact` with `field` or `flow_not_available`, `429 rate_limited` |
| OPTIONS | `/api/v1/widget/{org}/{group}/bookings` | `204` CORS preflight for allowed origins (not in the spec) |

The group load (query) and the booking body may carry an optional `flow`, the code of a service
flow of the group (ADR 0121 step 3a; the `flow` attribute of the widget). Omitted, the group's default flow of the appointment
path is used, as before. A value that is not a flow code (`^[a-z0-9][a-z0-9-]{0,39}$`) is
`422 invalid_request` in the body (`422 flow_not_available` in the query); a code that does not resolve (unknown, another group's, not active, or not
offered for appointments) is `422 flow_not_available`. There is no fallback to the default flow.
Every new booking records the flow and revision it was made under; moving it keeps them.
The availability query takes the same optional `flow`: a flow on a counted capacity pool shows
the pool's times (ADR 0122). Until the rollback gate of ADR 0122 opens, no such flow resolves,
so the answer is the group's own times as before.

While maintenance mode is on (ADR 0038), the group, availability and booking routes answer
`503 {"error": "maintenance"}` with `Retry-After`, readable by an allowed origin; `/texts` and
the preflight stay open.
