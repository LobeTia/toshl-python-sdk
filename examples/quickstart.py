"""Read the profile and every tag through the synchronous client.

``main`` is what a real script looks like: a personal token from the
environment and the default transport. Running the file instead injects an
``httpx.MockTransport`` that answers with synthetic data, so it needs no token
and makes no network call. The fake API serves tags on two pages linked with a
``Link`` header, which ``iter_all`` follows lazily.
"""

import os

import httpx

from toshl_sdk import RetryPolicy, ToshlClient, errors


def print_tags(client: ToshlClient) -> None:
    """Print the profile ID, every tag and the latest rate-limit headers."""
    profile = client.me.get()
    print("profile", profile.id)
    for tag in client.tags.iter_all(per_page=10):
        print("tag", tag.id, tag.name)
    if client.rate_limit is not None:
        print("requests left", client.rate_limit.remaining)


def main() -> None:
    """Read real data; needs TOSHL_TOKEN with user:r and tags:r."""
    try:
        with ToshlClient(token=os.environ["TOSHL_TOKEN"]) as client:
            print_tags(client)
    except errors.AuthenticationError:
        print("the token was rejected")


def _fake_api(request: httpx.Request) -> httpx.Response:
    headers = {"X-RateLimit-Limit": "1000", "X-RateLimit-Remaining": "997"}
    if request.url.path == "/me":
        return httpx.Response(200, json={"id": "42"}, headers=headers)
    if request.url.path == "/tags" and request.url.params["page"] == "0":
        headers["Link"] = '</tags?page=1&per_page=10>; rel="next"'
        tags = [{"id": "1", "name": "rent"}, {"id": "2", "name": "food"}]
        return httpx.Response(200, json=tags, headers=headers)
    if request.url.path == "/tags":
        return httpx.Response(
            200, json=[{"id": "3", "name": "travel"}], headers=headers
        )
    return httpx.Response(404, json={"error_id": "not_found"})


if __name__ == "__main__":
    offline = ToshlClient(
        token="synthetic-token",
        transport=httpx.MockTransport(_fake_api),
        retry=RetryPolicy(max_retries=0),
    )
    with offline:
        print_tags(offline)
