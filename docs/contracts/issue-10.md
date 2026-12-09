# Issue #10: OAuth bearer tokens and refresh

The SDK accepts caller-provided OAuth tokens and refreshes them. It runs no authorization flow, registers no apps, revokes nothing and stores nothing. Personal tokens stay as in M1a; M1a to #26 stay in force. Sync only; async (#9) mirrors this API.

## Toshl facts

From the [OAuth page](https://developer.toshl.com/docs/oauth/) unless noted:

- OAuth2 bearer tokens and Basic personal tokens; users can revoke access at any time ([overview](https://developer.toshl.com/docs/)).
- Bearer tokens go in `Authorization: Bearer <token>`.
- Refresh: `POST https://toshl.com/oauth2/token`, form fields `grant_type=refresh_token`, `refresh_token`, optional `scope` (must equal the originally granted scope), client credentials as Basic auth (`client_id:client_secret`).
- Token response: `access_token`, `token_type` (`bearer`), `expires_in` (seconds, sample 3600), `refresh_token`; `scope` only when it differs from the request. No refresh sample; rotation and refresh-token lifetime are undocumented.
- Token errors: HTTP 400 with JSON `error`; `invalid_grant` means the refresh token is invalid, expired or revoked.
- API 401 means "something is wrong with authentication" ([errors](https://developer.toshl.com/docs/errors/)); expired tokens are not described. A 401 with `X-Toshl-OTP: required` is a two-factor challenge.

## Public API

- Root exports `OAuthToken` and `OAuthCredentials`: frozen keyword-only dataclasses, field equality, private reprs.
- `OAuthToken(*, access_token: str, refresh_token: str | None = None, expires_at: float | None = None, scope: str | None = None)`. `expires_at` is epoch seconds. Tokens, scope and client credentials are nonblank strings (TypeError for non-str, ValueError for blank); `expires_at` is a finite real, not bool.
- `OAuthCredentials(*, token: OAuthToken, client_id: str | None = None, client_secret: str | None = None, on_token_update: Callable[[OAuthToken], None] | None = None, refresh_skew: float = 60.0)`. Supplying only one of `client_id`/`client_secret` raises ValueError; `refresh_skew` follows the #2 duration rules; a non-callable callback raises TypeError.
- `ToshlClient(*, token: str | None = None, oauth: OAuthCredentials | None = None, ...)`. Exactly one is required: both raise ValueError, neither raises TypeError, a non-`OAuthCredentials` `oauth` raises TypeError. All before any request.
- `errors.TokenRefreshError(ToshlError)`: `status_code: int | None`, `error_code: str | None` (the OAuth `error`), `transport_error: Exception | None`. `errors.InvalidGrantError(TokenRefreshError)`: the grant is dead; re-authorize.

## Requests

API requests carry `Authorization: Bearer <access_token>`; the rest follows M1a. The client secret goes only to the token endpoint, the access token never does. A client can refresh when it has a refresh token and both client credentials. The clock is `RetryPolicy.clock`.

## Refresh rules

- Proactive: before sending, if `expires_at` is set and `clock() >= expires_at - refresh_skew`, refresh first. If refresh fails, the request is not sent.
- Reactive: an API 401, without `X-Toshl-OTP`, triggers one refresh and one replay with the new token. A second 401 raises AuthenticationError.
- At most one refresh and one replay per SDK request (a read with its #2 retries, or a write). After a proactive refresh a 401 raises.
- If another thread replaced the token after this request was sent, the 401 is answered by a replay with the current token, without a refresh.
- Writes are replayed only after a 401, which means rejected before processing. `WriteOutcomeUnknown`, 5xx and every other ambiguous outcome never trigger a refresh or replay (#8).
- Without refresh capability an expired token is sent as is and 401 raises AuthenticationError. 403 and personal tokens never refresh.
- The token request is one POST with the client's timeouts and transport: never retried, slept on or redirected.

## Token response

- Only HTTP 200 with a JSON object counts. `access_token` must be a nonblank string, `token_type` case-insensitively `bearer`, `expires_in` (if present) a non-negative int, `refresh_token` and `scope` (if present) nonblank strings.
- New token: `expires_at = clock() + expires_in`, or None without `expires_in`. Rotation is handled both ways: a returned `refresh_token` replaces the old one, an absent one keeps it. An absent `scope` keeps the old one.
- Anything else raises TokenRefreshError with `status_code`. A 400 or 401 whose `error` is `invalid_grant` raises InvalidGrantError. ConnectError, ConnectTimeout and PoolTimeout raise the M1a errors; any other transport failure raises TokenRefreshError with `transport_error` and `status_code` None. A failed refresh leaves the token unchanged and calls no callback.
- After InvalidGrantError the client never refreshes again: any later refresh need raises InvalidGrantError without a request.

## Concurrency and callback

- One refresh in flight per client. Threads that need a refresh while one runs wait and use its result; a thread that waited for an invalid grant raises InvalidGrantError.
- After a successful refresh the client adopts the new token, then calls `on_token_update(new_token)` exactly once, before any waiting thread continues. If the callback raises, that exception propagates unchanged from the triggering call, the request is not sent or replayed, and the client keeps the new token.
- A BaseException (e.g. KeyboardInterrupt) during refresh propagates, releases the lock and keeps the old token.

## Privacy

Access and refresh tokens, client secrets, Basic values and token response bodies never appear in any str or repr. New errors are raised unchained; `transport_error` holds the request, as in M1a. No logs, output or warnings, also for callback failures.

## Decided gaps

- Storage is caller-owned; the callback hands tokens back.
- Rotation is undocumented: both shapes are accepted.
- A 401 on a write proves non-processing, so one replay is allowed. QA/PM may tighten this to "never replay writes".
- A 401 with `X-Toshl-OTP` is a two-factor challenge, never refreshed.
- `scope` is sent on refresh only when the token has one.
- The clock is `RetryPolicy.clock`, not a new parameter.
- TokenRefreshError is not an HTTPError, because it also covers transport failures.

## Unspecified

- Whether a thread that waited for a failed transient refresh raises or tries again.
- Using the client inside `on_token_update`.
- Whether token responses update `client.rate_limit`; token request `Accept` and `User-Agent`.
- Toshl's real expired-token response, rotation and scope-mismatch status.
- Async callbacks (#9).

## Amendment (2026-12-09): synchronous callbacks only on ToshlClient

Tech-debt finding DOC-1. A coroutine-function callback on `ToshlClient` used to be called and never awaited: a RuntimeWarning, and the refreshed token (possibly a rotated refresh token) never reached the caller. This replaces the "Async callbacks (#9)" entry under Unspecified for `ToshlClient`; `AsyncToshlClient` (#9) still awaits an awaitable result.

- `ToshlClient` raises TypeError at construction, before any request, when `on_token_update` is a coroutine function (including a `functools.partial` of one, or an object whose `__call__` is one).
- If a callback returns an awaitable at run time, `ToshlClient` closes it unawaited (when it has `close()`) and raises TypeError. This is a callback failure under "Concurrency and callback": the request is not sent or replayed, and the client keeps the new token. The error is unchained, names no token or secret, and nothing is logged or warned.
- Tests: tests/test_sync_token_callback_acceptance.py.
