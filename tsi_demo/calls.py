"""Asking TSI something, and turning its refusals into exceptions with its own words."""
import json
import urllib.error
import urllib.parse
import urllib.request

USER_AGENT = "tsi-demo-app/1.0"


class TsiError(Exception):
    """TSI said no. `error` is TSI's code ("invalid_grant", "invalid_token" …), `description` is for you."""

    def __init__(self, status, error="", description="", retry_after=None, url=""):
        self.status = status
        self.error = error
        self.description = description
        self.retry_after = retry_after
        self.url = url
        super().__init__(f"{status} {error}: {description} ({url})".strip())


def call(url, form=None, key=None, timeout=30):
    """GET, or POST an ordinary form when `form` is given. Returns (status, answer as Python values, headers)."""
    request = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": USER_AGENT})
    if form is not None:
        request.data = urllib.parse.urlencode(form).encode()
        request.add_header("Content-Type", "application/x-www-form-urlencoded")
    if key:
        request.add_header("Authorization", "Bearer " + key)
    try:
        with urllib.request.urlopen(request, timeout=timeout) as answer:
            body = answer.read()
            return answer.status, (json.loads(body) if body else {}), answer.headers
    except urllib.error.HTTPError as e:
        raw = e.read()
        try:
            body = json.loads(raw)
        except ValueError:
            body = {"error_description": raw.decode("utf-8", "replace")[:300]}
        if not isinstance(body, dict):
            body = {}
        retry = e.headers.get("Retry-After")
        raise TsiError(e.code, body.get("error", ""), body.get("error_description", ""),
                       int(retry) if retry and retry.isdigit() else None, url.split("?")[0]) from None
