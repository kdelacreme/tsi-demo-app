"""The whole app against a fake TSI: python -m unittest discover -s tests"""
import contextlib
import datetime
import io
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from fake_tsi import CLIENT_ID, FakeTsi  # noqa: E402
from tsi_demo import Client, LoginFailed, NeedsLogin, TokenStore, TsiError, oauth  # noqa: E402
from tsi_demo.__main__ import describe, main, show  # noqa: E402


def browser(visited=None):
    """Stands in for the person's browser: follows TSI's answer back to the app, as a browser would."""
    def open_browser(address):
        def go():
            try:
                urllib.request.urlopen(address, timeout=10).read()
            except urllib.error.HTTPError:
                pass
            if visited is not None:
                visited.append(address)
        threading.Thread(target=go, daemon=True).start()
    return open_browser


def sensor(value, state="normal", late=False):
    return {"id": "s1", "reported": "2026-12-23T10:00:00Z", "late": late,
            "values": [{"quantity": "temperature", "value": value, "unit": "°C"},
                       {"quantity": "somethingNew", "value": 1, "unit": "x"}],
            "alarm": {"state": state, "acknowledged": state == "normal",
                      "limits": [{"measurement": 1, "below": -18, "forSeconds": 1800}]}}


class DemoTest(unittest.TestCase):
    def setUp(self):
        self.tsi = FakeTsi().__enter__()
        self.addCleanup(self.tsi.__exit__)
        self.tsi.facilities = {
            "F1": {"id": "F1", "name": "Demo Store", "units": [{"id": "U1", "name": "Frys 1", "sensors": [sensor(-21.5)]}]},
            "F2": {"id": "F2", "name": "Lab", "units": []},
        }
        folder = tempfile.mkdtemp()
        self.addCleanup(lambda: [os.unlink(os.path.join(folder, f)) for f in os.listdir(folder)])
        self.store = TokenStore(os.path.join(folder, "tokens"))
        self.now = [1_000_000.0]
        self.slept = []

    def log_in(self, **options):
        options.setdefault("timeout", 10)
        with contextlib.redirect_stdout(io.StringIO()):
            client = Client.log_in(self.store, self.tsi.site, CLIENT_ID, clock=lambda: self.now[0],
                                   open_browser=browser(), **options)
        client.sleep = self.slept.append
        return client

    def test_login_reads_and_logs_out(self):
        client = self.log_in()
        self.assertEqual(["Demo Store", "Lab"], [f["name"] for f in client.facilities()])
        lines = []
        show(client, lines.append)
        self.assertEqual(["Demo Store", "  Frys 1: -21.5 °C, normal [below -18 for 30 min]", "Lab"], lines)

        key = client.saved["access_token"]
        client.log_out()
        self.assertIsNone(self.store.load())
        with self.assertRaises(TsiError) as e:
            from tsi_demo.calls import call
            call(self.tsi.api + "/facilities", key=key)
        self.assertEqual(401, e.exception.status)

    def test_the_answer_comes_back_to_any_free_port_on_the_registered_path(self):
        self.log_in()
        authorize = [p for m, p in self.tsi.calls if p.startswith("/oauth/authorize")][0]
        self.assertIn("redirect_uri=http%3A%2F%2F127.0.0.1%3A", authorize)
        self.assertIn("%2Fcallback", authorize)
        self.assertIn("code_challenge_method=S256", authorize)

    def test_a_wrong_return_path_is_refused_by_tsi_and_the_app_gives_up(self):
        with self.assertRaises(LoginFailed):
            self.log_in(path="/other", timeout=2)   # TSI shows the person a page and never comes back
        self.assertIsNone(self.store.load())

    def test_saying_no(self):
        self.tsi.say_no = True
        with self.assertRaises(LoginFailed) as e:
            self.log_in()
        self.assertIn("access_denied", str(e.exception))
        self.assertIsNone(self.store.load())

    def test_someone_else_calling_the_port_is_ignored(self):
        meta = oauth.discover(self.tsi.site)
        real = browser()

        stranger = []

        def stranger_first(address):
            import urllib.parse
            back = dict(urllib.parse.parse_qsl(urllib.parse.urlsplit(address).query))["redirect_uri"]

            def go():
                try:
                    urllib.request.urlopen(back + "?code=stolen&state=wrong&iss=" + self.tsi.site, timeout=5)
                except urllib.error.HTTPError as e:
                    stranger.append(e.code)
                real(address)
            threading.Thread(target=go, daemon=True).start()

        with contextlib.redirect_stdout(io.StringIO()):
            tokens = oauth.log_in(meta, CLIENT_ID, open_browser=stranger_first, timeout=10)
        self.assertTrue(tokens["access_token"].startswith("tsi_access_"))
        self.assertEqual([404], stranger)

    def test_renews_before_the_hour_is_up_and_saves_first(self):
        client = self.log_in()
        first = dict(self.store.load())
        self.now[0] += 3600 - 30
        client.facilities()
        saved = self.store.load()
        self.assertNotEqual(first["refresh_token"], saved["refresh_token"])
        self.assertEqual(client.saved["access_token"], saved["access_token"])
        # A new run of the app goes on from what was saved
        again = Client(self.store, clock=lambda: self.now[0])
        self.assertEqual(2, len(again.facilities()))

    def test_a_401_renews_once(self):
        client = self.log_in()
        self.tsi.expire_access_tokens()
        self.assertEqual(2, len(client.facilities()))
        self.assertEqual(2, sum(1 for m, p in self.tsi.calls if p == "/oauth/token"))   # the login, one renewal

    def test_a_used_refresh_token_means_logging_in_again(self):
        client = self.log_in()
        old = dict(client.saved)
        client._renew(client.saved["access_token"])
        # Somebody uses the old refresh token again: TSI ends the permission, the app asks for a new login
        client.saved = old
        with self.assertRaises(NeedsLogin):
            client._renew(old["access_token"])
        self.assertIsNone(self.store.load())

    def test_waits_as_long_as_tsi_says_when_asked_too_often(self):
        client = self.log_in()
        self.tsi.fail_next = [429, 503]
        self.assertEqual(2, len(client.facilities()))
        self.assertEqual([7, 120], self.slept)

    def test_lists_come_a_page_at_a_time(self):
        self.tsi.facilities = {f"F{i}": {"id": f"F{i}", "name": f"Site {i}", "units": []} for i in range(5)}
        client = self.log_in()
        self.assertEqual(5, len(client.all("facilities", page=2)))
        self.assertEqual(3, sum(1 for m, p in self.tsi.calls if p.startswith("/api/v1/external/facilities?")))

    def test_history_follows_next(self):
        self.tsi.history["U1"] = [{"time": f"2026-12-2{d}T00:00:00Z", "value": -20 - d} for d in range(5)]
        client = self.log_in()
        start = datetime.datetime(2026, 12, 20, 1, 0, tzinfo=datetime.timezone(datetime.timedelta(hours=1)))
        values = client.history("U1", start)
        self.assertEqual(5, len(values))
        self.assertIn("from=2026-12-20T00%3A00%3A00Z", [p for m, p in self.tsi.calls if "/history" in p][0])

    def test_late_alarm_and_unknown(self):
        self.assertEqual("-12 °C, alarm (not acknowledged) [below -18 for 30 min], LATE since 2026-12-23T10:00:00Z",
                         describe(sensor(-12, "alarm", late=True)))
        self.assertEqual("nothing reported yet", describe({"reported": None, "values": [], "alarm": None}))

    def test_the_command_line(self):
        self.log_in()
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(0, main(["--store", self.store.path, "show"]))
            self.assertEqual(0, main(["--store", self.store.path, "logout"]))
        self.assertIn("Frys 1: -21.5 °C, normal", out.getvalue())
        err = io.StringIO()
        with contextlib.redirect_stderr(err):
            self.assertEqual(1, main(["--store", self.store.path, "show"]))
        self.assertIn("Log in again", err.getvalue())


class StoreTest(unittest.TestCase):
    def test_round_trip_and_only_you_can_read_it(self):
        folder = tempfile.mkdtemp()
        store = TokenStore(os.path.join(folder, "sub", "tokens"))
        store.save({"refresh_token": "tsi_renewal_x"})
        self.assertEqual({"refresh_token": "tsi_renewal_x"}, store.load())
        if sys.platform == "win32":
            with open(store.path, "rb") as f:
                self.assertNotIn(b"tsi_renewal_x", f.read())     # encrypted with DPAPI
        else:
            self.assertEqual(0o600, os.stat(store.path).st_mode & 0o777)
            self.assertEqual(0o700, os.stat(os.path.dirname(store.path)).st_mode & 0o777)
        store.forget()
        self.assertIsNone(store.load())
        self.assertEqual([], [f for f in os.listdir(os.path.dirname(store.path))])  # no temporary files left


if __name__ == "__main__":
    unittest.main()
