"""Logging in to TSI: OAuth 2.1 with PKCE, the answer coming back to 127.0.0.1 on a free port (RFC 8252)."""
import base64
import hashlib
import http.server
import secrets
import time
import urllib.parse
import webbrowser

from .calls import call


class LoginFailed(Exception):
    """The person said no, or the login never came back."""


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def discover(site):
    """The addresses for logging in, from the site itself."""
    _, meta, _ = call(site.rstrip("/") + "/.well-known/oauth-authorization-server")
    return meta


def log_in(meta, client_id, path="/callback", open_browser=webbrowser.open, show=print, timeout=300, locale=None):
    """Opens the person's own browser and waits for the answer. Returns the tokens.

    `path` must be exactly the path TSI registered for the app. The port is any free one: TSI accepts
    every port on 127.0.0.1. `open_browser` is the function that opens an address; the tests replace it.
    """
    server = http.server.HTTPServer(("127.0.0.1", 0), http.server.BaseHTTPRequestHandler)  # 0: any free port
    try:
        back = f"http://127.0.0.1:{server.server_port}{path}"
        verifier = _b64(secrets.token_bytes(32))
        state = _b64(secrets.token_bytes(16))
        question = {"response_type": "code", "client_id": client_id, "redirect_uri": back, "scope": "read",
                    "state": state, "code_challenge": _b64(hashlib.sha256(verifier.encode()).digest()),
                    "code_challenge_method": "S256"}
        if locale:
            question["ui_locales"] = locale
        address = meta["authorization_endpoint"] + "?" + urllib.parse.urlencode(question)
        show("Log in to TSI in the browser. If it doesn't open, go to:\n" + address)
        open_browser(address)
        answer = _wait_for_answer(server, path, state, meta["issuer"], timeout)
    finally:
        server.server_close()
    if "code" not in answer:
        raise LoginFailed(answer.get("error", "no answer") + ": " + answer.get("error_description", ""))
    _, tokens, _ = call(meta["token_endpoint"], {"grant_type": "authorization_code", "code": answer["code"],
                                                 "client_id": client_id, "redirect_uri": back,
                                                 "code_verifier": verifier})
    return tokens


def _wait_for_answer(server, path, state, issuer, timeout):
    """The browser comes back once. Anything else that calls this port is turned away and ignored."""
    got = {}

    class Answer(http.server.BaseHTTPRequestHandler):
        def do_GET(self):
            url = urllib.parse.urlsplit(self.path)
            q = dict(urllib.parse.parse_qsl(url.query))
            ours = (url.path == path and secrets.compare_digest(q.get("state", ""), state)
                    and q.get("iss") == issuer)
            if ours:
                got.update(q)
            if ours and "code" in q:
                text = "You are logged in. You can close this window and go back to the app."
            elif ours:
                text = "You didn't allow the app. You can close this window."
            else:
                text = "This page isn't for this app."
            self.send_response(200 if ours else 404)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(f'<!DOCTYPE html><meta charset="utf-8"><title>TSI</title><p>{text}</p>'.encode())

        def log_message(self, *args):
            pass

    server.RequestHandlerClass = Answer
    server.timeout = 1
    end = time.monotonic() + timeout
    while not got:
        if time.monotonic() > end:
            raise LoginFailed("the login didn't come back within %d seconds" % timeout)
        server.handle_request()
    return got


def renew(meta, client_id, refresh_token):
    """Two new tokens. Save them BEFORE you use them: an old refresh token sent again ends the permission."""
    _, tokens, _ = call(meta["token_endpoint"], {"grant_type": "refresh_token", "refresh_token": refresh_token,
                                                 "client_id": client_id})
    return tokens


def revoke(meta, token):
    """Ends the whole permission. Either token will do."""
    call(meta["revocation_endpoint"], {"token": token})
