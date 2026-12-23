"""A demo app that reads temperatures from TSI, as a desktop app would.

    python -m tsi_demo login CLIENT_ID          log in and allow the app (opens the browser)
    python -m tsi_demo show                     every facility: units, latest values, alarm state and limits
    python -m tsi_demo watch [--every 300]      the same every five minutes, until Ctrl-C
    python -m tsi_demo history UNIT_ID [--days 7]
    python -m tsi_demo logout                   end the permission at TSI and forget it here

--site chooses another TSI server for login (default https://tsi.termosense.com); --store keeps the tokens
somewhere else than the default place.
"""
import argparse
import datetime
import sys
import time

from .api import PRODUCTION, Client, NeedsLogin
from .calls import TsiError
from .oauth import LoginFailed
from .store import TokenStore


def show(client, out=print):
    for facility in client.facilities():
        whole = client.facility_now(facility)
        out(whole["name"])
        for unit in whole.get("units", []):
            for sensor in unit.get("sensors", []):
                out(f"  {unit['name']}: {describe(sensor)}")


def describe(sensor):
    if not sensor.get("reported"):
        return "nothing reported yet"
    values = ", ".join(f"{v['value']} {v['unit']}" for v in sensor.get("values", [])
                       if v.get("quantity") in KNOWN) or "no values"
    alarm = sensor.get("alarm") or {}
    text = f"{values}, {alarm.get('state', 'unknown')}"
    if alarm.get("state") in ("warning", "alarm") and not alarm.get("acknowledged", True):
        text += " (not acknowledged)"
    limits = "; ".join(limit_text(l) for l in alarm.get("limits", []))
    if limits:
        text += f" [{limits}]"
    if sensor.get("late"):
        text += f", LATE since {sensor['reported']}"
    return text


# The quantities this app understands. TSI may add more: skip those you don't know.
KNOWN = {"temperature", "humidity", "minTemperature", "maxTemperature", "voltage", "light", "level",
         "distance", "fillLevel", "load"}


def limit_text(limit):
    side = f"above {limit['above']}" if "above" in limit else f"below {limit.get('below')}"
    return f"{side} for {limit.get('forSeconds', 0) // 60} min"


def main(argv=None):
    p = argparse.ArgumentParser(prog="python -m tsi_demo", description=__doc__,
                                formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--store", help="where the tokens are kept")
    sub = p.add_subparsers(dest="command", required=True)
    login = sub.add_parser("login")
    login.add_argument("client_id")
    login.add_argument("--site", default=PRODUCTION)
    login.add_argument("--api", help="where to read, when it isn't the site's usual place")
    login.add_argument("--path", default="/callback", help="the registered return path")
    login.add_argument("--no-browser", action="store_true", help="only print the address")
    login.add_argument("--locale", choices=["sv", "en"])
    sub.add_parser("show")
    watch = sub.add_parser("watch")
    watch.add_argument("--every", type=int, default=300, help="seconds, at least 60")
    history = sub.add_parser("history")
    history.add_argument("unit_id")
    history.add_argument("--days", type=int, default=7, help="at most 31")
    sub.add_parser("logout")
    a = p.parse_args(argv)
    store = TokenStore(a.store)

    try:
        if a.command == "login":
            options = {"path": a.path, "locale": a.locale}
            if a.no_browser:
                options["open_browser"] = lambda address: None
            Client.log_in(store, a.site, a.client_id, api=a.api, **options)
            print("Logged in.")
            return 0
        client = Client(store)
        if a.command == "show":
            show(client)
        elif a.command == "watch":
            while True:
                print(time.strftime("%H:%M:%S"))
                show(client)
                time.sleep(max(60, a.every))
        elif a.command == "history":
            start = datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(days=min(31, a.days))
            values = client.history(a.unit_id, start)
            for v in values:
                print(f"{v['time']}  {v.get('quantity', '')} {v['value']} {v.get('unit', '')}")
            print(f"{len(values)} values")
        elif a.command == "logout":
            client.log_out()
            print("Logged out.")
        return 0
    except NeedsLogin as e:
        print(f"Log in again: python -m tsi_demo login CLIENT_ID ({e})", file=sys.stderr)
    except LoginFailed as e:
        print(f"Not logged in: {e}", file=sys.stderr)
    except TsiError as e:
        print(f"TSI said no: {e}", file=sys.stderr)
    except KeyboardInterrupt:
        return 0
    return 1


if __name__ == "__main__":
    sys.exit(main())
