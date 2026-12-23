"""A small stand-in for TSI, with the same login rules and answers as the guide describes. Only for the tests."""
import base64
import hashlib
import http.server
import json
import secrets
import threading
import time
import urllib.parse

CLIENT_ID = "demo-client"
PATH = "/callback"


def _b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


class FakeTsi:
    def __init__(self):
        self.server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), self._handler())
        self.site = f"http://127.0.0.1:{self.server.server_port}"
        self.api = self.site + "/api/v1/external"
        self.say_no = False              # the person answers "no" on the allow page
        self.codes = {}                  # code -> (redirect_uri, challenge, made)
        self.access = {}                 # access token -> grant
        self.renewal = {}                # refresh token -> grant
        self.used_renewals = {}          # used refresh token -> grant
        self.ended = set()               # grants that have ended
        self.fail_next = []              # statuses to answer with before answering properly, e.g. [429]
        self.calls = []                  # (method, path) of every question
        self.facilities = {}
        self.history = {}
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)

    def __enter__(self):
        self.thread.start()
        return self

    def __exit__(self, *exc):
        self.server.shutdown()
        self.server.server_close()

    # Tokens

    def _issue(self, grant):
        access, renewal = "tsi_access_" + _b64(secrets.token_bytes(32)), "tsi_renewal_" + _b64(secrets.token_bytes(32))
        self.access[access] = grant
        self.renewal[renewal] = grant
        return {"access_token": access, "token_type": "Bearer", "expires_in": 3600, "refresh_token": renewal,
                "scope": "read"}

    def expire_access_tokens(self):
        self.access.clear()

    def _token(self, form):
        if form.get("client_id") != CLIENT_ID:      # as TSI answers it
            return 400, {"error": "invalid_grant", "error_description": "unknown app"}
        if form.get("grant_type") == "authorization_code":
            known = self.codes.pop(form.get("code", ""), None)
            if not known:
                return 400, {"error": "invalid_grant", "error_description": "the code doesn't work"}
            uri, challenge, made = known
            verifier = form.get("code_verifier", "")
            if (form.get("redirect_uri") != uri or time.time() - made > 60
                    or _b64(hashlib.sha256(verifier.encode()).digest()) != challenge):
                return 400, {"error": "invalid_grant", "error_description": "the code doesn't work"}
            return 200, self._issue(secrets.token_hex(8))
        if form.get("grant_type") == "refresh_token":
            token = form.get("refresh_token", "")
            if token in self.used_renewals:          # used twice: somebody copied it, end everything
                self.ended.add(self.used_renewals[token])
                return 400, {"error": "invalid_grant", "error_description": "used before"}
            grant = self.renewal.pop(token, None)
            if grant is None or grant in self.ended:
                return 400, {"error": "invalid_grant", "error_description": "doesn't work"}
            self.used_renewals[token] = grant
            for k in [k for k, g in self.access.items() if g == grant]:
                del self.access[k]
            return 200, self._issue(grant)
        return 400, {"error": "unsupported_grant_type", "error_description": ""}

    def _revoke(self, form):
        token = form.get("token", "")
        grant = self.access.get(token) or self.renewal.get(token)
        if grant:
            self.ended.add(grant)
        return 200, {}

    # Reading

    def _read(self, path, query, key):
        grant = self.access.get(key or "")
        if not grant or grant in self.ended:
            return 401, {"error": "invalid_token", "error_description": "missing, old or ended"}, {}
        if self.fail_next:
            status = self.fail_next.pop(0)
            return status, {"error": "too_many_requests" if status == 429 else "server_error",
                            "error_description": ""}, {"Retry-After": "7"} if status == 429 else {}
        rest = path[len("/api/v1/external/"):].split("/")
        if rest == ["facilities"]:
            items = [{"id": f["id"], "name": f["name"], "meta": {"href": f"{self.api}/facilities/{f['id']}"}}
                     for f in self.facilities.values()]
            limit, offset = int(query.get("_limit", 1000)), int(query.get("_offset", 0))
            part = {"offset": offset, "total": len(items), "items": items[offset:offset + limit]}
            if "_limit" in query:
                part["limit"] = limit
                return 206, part, {}
            return 200, part, {}
        if len(rest) == 2 and rest[0] == "facilities" and rest[1] in self.facilities:
            f = self.facilities[rest[1]]
            return 200, dict(f, meta={"href": f"{self.api}/facilities/{f['id']}"}), {}
        if len(rest) == 3 and rest[0] == "units" and rest[2] == "history" and rest[1] in self.history:
            values = [v for v in self.history[rest[1]] if v["time"] >= query.get("from", "")]
            return 200, {"values": values[:2], "next": values[2]["time"] if len(values) > 2 else None}, {}
        return 404, {"error": "not_found", "error_description": ""}, {}

    def _handler(self):
        fake = self

        class Handler(http.server.BaseHTTPRequestHandler):
            def _answer(self, status, body, headers=None, location=None):
                data = json.dumps(body).encode()
                self.send_response(status)
                if location:
                    self.send_header("Location", location)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                for k, v in (headers or {}).items():
                    self.send_header(k, v)
                self.end_headers()
                self.wfile.write(data)

            def do_GET(self):
                url = urllib.parse.urlsplit(self.path)
                q = dict(urllib.parse.parse_qsl(url.query))
                fake.calls.append(("GET", self.path))
                if url.path == "/.well-known/oauth-authorization-server":
                    return self._answer(200, {"issuer": fake.site,
                                              "authorization_endpoint": fake.site + "/oauth/authorize",
                                              "token_endpoint": fake.site + "/oauth/token",
                                              "revocation_endpoint": fake.site + "/oauth/revoke",
                                              "code_challenge_methods_supported": ["S256"]})
                if url.path == "/oauth/authorize":
                    back = urllib.parse.urlsplit(q.get("redirect_uri", ""))
                    if (q.get("client_id") != CLIENT_ID or back.scheme != "http" or back.hostname != "127.0.0.1"
                            or back.path != PATH or q.get("code_challenge_method") != "S256"):
                        return self._answer(400, {"error": "invalid_request", "error_description": "shown to the person"})
                    if fake.say_no:
                        answer = {"error": "access_denied", "state": q["state"], "iss": fake.site}
                    else:
                        code = _b64(secrets.token_bytes(32))
                        fake.codes[code] = (q["redirect_uri"], q["code_challenge"], time.time())
                        answer = {"code": code, "state": q["state"], "iss": fake.site}
                    return self._answer(302, {}, location=q["redirect_uri"] + "?" + urllib.parse.urlencode(answer))
                if url.path.startswith("/api/v1/external/"):
                    auth = self.headers.get("Authorization", "")
                    status, body, headers = fake._read(url.path, q, auth[7:] if auth.startswith("Bearer ") else None)
                    return self._answer(status, body, headers)
                return self._answer(404, {"error": "not_found"})

            def do_POST(self):
                fake.calls.append(("POST", self.path))
                form = dict(urllib.parse.parse_qsl(self.rfile.read(int(self.headers.get("Content-Length", 0))).decode()))
                if self.path == "/oauth/token":
                    return self._answer(*fake._token(form))
                if self.path == "/oauth/revoke":
                    return self._answer(*fake._revoke(form))
                return self._answer(404, {"error": "not_found"})

            def log_message(self, *args):
                pass

        return Handler
