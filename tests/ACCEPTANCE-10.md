# Issue #10 acceptance handoff

Branch: `qa/10-oauth`, from `origin/main` at `369e516`. Pre-release mode: the test author drafted
[issue-10.md](../docs/contracts/issue-10.md) and its AGENTS.md index entry (delegated by QA/PM)
together with `tests/test_oauth_acceptance.py` and this report. No SDK code, stubs, conftest,
skips or xfails. Historical tests are unchanged.

## Scope and depth

116 collected cases in 36 test functions, within the 600/150 budget. A local `Wire` mock
transport routes `api.toshl.com` and `https://toshl.com/oauth2/token` to separate scripts; the
clock is the injected `RetryPolicy.clock`, and `sleep` fails the test unless a test expects a
sleep. Thread tests use `threading.Barrier` so every thread has sent its request with the old
token before any 401 is answered; the 10-second timeouts only stop a broken implementation from
hanging. Shared #2 and #8 behavior appears only where OAuth changes it: one read-retry interplay
test and the write replay rules on `entries.create`.

## Requirement-to-test map

| Requirement | Tests |
| --- | --- |
| Exports, error hierarchy, signatures, frozen models with field equality | `test_new_names_are_exported`, `test_signatures`, `test_models_are_frozen_with_field_equality` |
| Token and credentials validation | `test_token_validation`, `test_token_accepts_minimal_and_integer_expiry`, `test_credentials_validation` |
| Exactly one of `token` and `oauth`; no request on failure | `test_client_requires_exactly_one_credential` |
| Personal tokens unchanged, never refreshed | `test_personal_token_is_unchanged_and_never_refreshes` |
| Bearer header, M1a request shape, injected client cannot override, no secret on API requests | `test_bearer_request_contract` |
| Closed client: no request, no refresh | `test_closed_client_sends_nothing_and_does_not_refresh` |
| Proactive refresh at `expires_at - refresh_skew`, inclusive boundary, custom skew | `test_proactive_refresh_honours_the_skew` |
| Token request: POST, URL, form fields, optional scope, client Basic auth, timeouts, no access token | `test_token_request_contract` |
| New token fields: rotation both ways, scope kept or replaced, missing `expires_in`, case-insensitive `bearer`, `expires_at = clock() + expires_in` | `test_refreshed_token_is_handed_to_the_callback`, `test_next_refresh_uses_the_current_refresh_token` |
| No refresh capability: token sent as is, 401 raised | `test_without_refresh_capability_the_token_is_sent_as_is` |
| Reactive refresh: one refresh, one replay; second 401; 401 after a proactive refresh | `test_401_refreshes_once_and_replays`, `test_second_401_raises_without_another_refresh`, `test_401_after_a_proactive_refresh_raises` |
| `X-Toshl-OTP` and 403 never refresh | `test_otp_challenge_and_403_never_refresh` |
| Read retries and refresh in one SDK request | `test_read_retries_and_refresh_combine_in_one_request` |
| Writes: 401 replayed once with the same body; ambiguous outcomes never refreshed or replayed; replay never replayed again; proactive refresh before a write | `test_write_401_is_replayed_once_after_refresh`, `test_ambiguous_write_outcomes_never_refresh_or_replay`, `test_replayed_write_is_never_replayed_again`, `test_expired_token_is_refreshed_before_a_write` |
| Token endpoint errors: invalid_grant on 400/401, other OAuth codes, non-JSON, 5xx and 429 not retried or slept, 302 not followed | `test_token_endpoint_errors` |
| Unusable 200 bodies; non-200 2xx | `test_unusable_token_response`, `test_token_response_must_be_200` |
| Token transport failures: not-sent are M1a errors, the rest TokenRefreshError with `transport_error` | `test_token_transport_failures` |
| Failed refresh keeps the old token, no callback | `test_failed_refresh_keeps_the_old_token`, `test_token_endpoint_errors`, `test_unusable_token_response` |
| Invalid grant disables refresh (proactive and reactive) | `test_invalid_grant_stops_refreshing` |
| Callback: once, after adoption, before the request or replay | `test_callback_runs_once_after_adoption_and_before_the_request` |
| Callback exception propagates unchanged, request not sent or replayed, new token kept, not logged | `test_callback_failure_propagates_and_the_new_token_is_kept` |
| Single-flight refresh under threads; shared invalid grant | `test_concurrent_401s_share_one_refresh`, `test_concurrent_invalid_grant_is_shared` |
| Interrupted refresh releases the lock, keeps the token | `test_interrupted_refresh_releases_the_lock_and_keeps_the_token` |
| Redaction and quiet: tokens, credentials, client, every new error and echoed secrets in bodies | `test_secrets_never_rendered_and_quiet` |

## Gaps found and how the contract decides them

1. Rotation: the OAuth page gives no refresh response sample. Decided: a returned `refresh_token` replaces the old one, an absent one keeps it.
2. Expired-token response: undocumented; the errors page only says 401 means an authentication problem. Decided: any API 401 without `X-Toshl-OTP` triggers the reactive refresh.
3. Two-factor 401 (`X-Toshl-OTP: required`): decided never to refresh.
4. Write replay after 401: the brief forbids replaying ambiguous writes. Decided: a 401 is a rejection before processing, so one replay is allowed; WriteOutcomeUnknown and 5xx never replay. QA/PM may prefer "never replay writes".
5. `expires_in` is documented as required, but the SDK tolerates its absence (`expires_at` None); `token_type` is required.
6. Invalid grant is permanent: the client stops refreshing, which also makes the shared-failure thread test deterministic.
7. Error types: new `TokenRefreshError(ToshlError)` with `status_code`, `error_code`, `transport_error`, and `InvalidGrantError` under it. Not an HTTPError or AuthenticationError, since it also covers transport failures.
8. Clock: reuse `RetryPolicy.clock` rather than a new parameter.
9. Callback failure: the client keeps the new token, because the old refresh token may already be rotated away.
10. Selection: neither credential is a TypeError (like a missing argument), both a ValueError (like `http_client` plus `transport`).

Untested rules (no deterministic test without timing): a thread that arrives while a refresh is in flight waits rather than sending with the old token, and waiting threads continue only after the callback returns. The barrier tests cover the observable effect (one token request, one callback).

## Red run

Environment: Python 3.14 venv outside the repo (`/tmp/toshl10-venv`) with `.github/ci-requirements.txt` and httpx 0.29.0, SDK imported from `src/` at `369e516`.

`PYTHONPATH=src PYTEST_DISABLE_PLUGIN_AUTOLOAD=1 python -m pytest -q -p pytest_socket --disable-socket --tb=line tests/test_oauth_acceptance.py`

Observed: **113 failed, 3 passed in 0.10s**. Failures are the missing API:

- 82 `module 'toshl_sdk' has no attribute 'OAuthToken'`
- 16 `module 'toshl_sdk' has no attribute 'OAuthCredentials'`
- 11 `module 'toshl_sdk.errors' has no attribute 'TokenRefreshError'`
- 2 `module 'toshl_sdk.errors' has no attribute 'InvalidGrantError'`
- 1 `ToshlClient.__init__() got an unexpected keyword argument 'oauth'`
- 1 export assertion (`OAuthToken`, `OAuthCredentials` not in `__all__`)

The 3 passes are `test_client_requires_exactly_one_credential[neither, both-none, string]`: today's client already raises TypeError for a missing or non-string `token` or an unknown `oauth` keyword, which the contract also requires. Collection succeeds (116 cases). `ruff format --isolated` and `ruff check --isolated --select E4,E7,E9,F` pass on the new file. scripts/validate.sh was not run; the red result shows that the API is missing, not that the tests are correct against a working implementation.
