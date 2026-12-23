"""Reading from TSI for a person who has allowed the app, renewing the access token when it runs out."""
import datetime
import threading
import time
import urllib.parse

from . import oauth
from .calls import TsiError, call

PRODUCTION = "https://tsi.termosense.com"


def api_for(site):
    """Where to read: api.tsi.termosense.com for TSI itself, SITE/api/v1/external for a test server."""
    site = site.rstrip("/")
    return "https://api.tsi.termosense.com/v1" if site == PRODUCTION else site + "/api/v1/external"


class NeedsLogin(Exception):
    """The permission has ended or was never given. Let the person log in and allow the app again."""


class Client:
    """One person's access. Renewal happens in one place at a time (a lock), as TSI requires."""

    def __init__(self, store, sleep=time.sleep, clock=time.time):
        self.store = store
        self.sleep = sleep
        self.clock = clock
        self.lock = threading.Lock()
        self.saved = store.load()
        if not self.saved:
            raise NeedsLogin("nobody has logged in yet")
        self.meta = self.saved["meta"]
        self.api = self.saved["api"].rstrip("/")

    @classmethod
    def log_in(cls, store, site, client_id, api=None, clock=time.time, **login_options):
        meta = oauth.discover(site)
        tokens = oauth.log_in(meta, client_id, **login_options)
        store.save(_saved(site.rstrip("/"), client_id, api or api_for(site), meta, tokens, clock()))
        return cls(store, clock=clock)

    # The access token

    def _key(self):
        with self.lock:
            if self.saved["expires_at"] - 60 <= self.clock():
                self._renew_locked()
            return self.saved["access_token"]

    def _renew(self, old_key):
        with self.lock:
            if self.saved["access_token"] == old_key:    # nobody renewed while we waited for the lock
                self._renew_locked()

    def _renew_locked(self):
        s = self.saved
        try:
            tokens = oauth.renew(self.meta, s["client_id"], s["refresh_token"])
        except TsiError as e:
            if e.status == 400:      # invalid_grant: used, ended or older than 90 days
                self.store.forget()
                raise NeedsLogin(e.description or e.error) from None
            raise
        self.saved = _saved(s["site"], s["client_id"], self.api, self.meta, tokens, self.clock())
        self.store.save(self.saved)   # before the new token is used

    def log_out(self):
        """Ends the permission at TSI and forgets the tokens here."""
        try:
            oauth.revoke(self.meta, self.saved["refresh_token"])
        finally:
            self.store.forget()

    # Reading

    def get(self, path, **params):
        """One answer. `path` is relative to the API ("facilities") or a whole address (an object's meta.href)."""
        url = path if "://" in path else f"{self.api}/{path.lstrip('/')}"
        if params:
            url += ("&" if "?" in url else "?") + urllib.parse.urlencode(params, safe="(),")
        return self._get(url)[1]

    def _get(self, url):
        renewed = False
        waits = 0
        while True:
            key = self._key()
            try:
                status, body, headers = call(url, key=key)
                return status, body
            except TsiError as e:
                if e.status == 401 and not renewed:          # renew once
                    renewed = True
                    self._renew(key)
                elif e.status == 401:
                    raise NeedsLogin(e.description or e.error) from None
                elif e.status == 429 and waits < 3:
                    waits += 1
                    self.sleep(e.retry_after or 60)
                elif e.status in (500, 502, 503, 504) and waits < 3:
                    waits += 1
                    self.sleep(60 * waits)               # then less and less often
                else:
                    raise

    def all(self, path, page=200, **params):
        """Every item of a list, a page at a time (?_limit and ?_offset)."""
        items, offset = [], 0
        while True:
            body = self.get(path, _limit=page, _offset=offset, **params)
            items.extend(body["items"])
            offset += len(body["items"])
            if not body["items"] or offset >= body["total"]:
                return items

    # What most apps need

    def facilities(self):
        return self.all("facilities", fields="id,name")

    def facility_now(self, facility, fields="id,name,units(id,name,sensors(id,reported,late,values,alarm))"):
        """A facility with its units, their sensors, the latest values and alarm limits: one question."""
        href = facility["meta"]["href"] if isinstance(facility, dict) else f"{self.api}/facilities/{facility}"
        return self.get(href, expand="units(sensors)", fields=fields)

    def history(self, unit_id, start, end=None, fields="values(time,sensor,quantity,value,unit)"):
        """A unit's values from `start` (included) to `end` (not included), at most 31 days, all pages."""
        values, start = [], _utc(start)
        while start:
            params = {"from": start, "fields": fields + ",next"}
            if end:
                params["to"] = _utc(end)
            body = self.get(f"units/{urllib.parse.quote(unit_id)}/history", **params)
            values.extend(body["values"])
            start = body.get("next")
        return values


def _saved(site, client_id, api, meta, tokens, now):
    return {"site": site, "client_id": client_id, "api": api, "meta": meta,
            "access_token": tokens["access_token"], "refresh_token": tokens["refresh_token"],
            "expires_at": now + int(tokens.get("expires_in", 3600))}


def _utc(t):
    """A time as TSI writes it. A datetime without a time zone is taken to be UTC."""
    if isinstance(t, str):
        return t
    if t.tzinfo:
        t = t.astimezone(datetime.timezone.utc)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")
