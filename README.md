# TSI demo app

A small app that reads temperatures and alarm states from [TSI](https://tsi.termosense.com) for a person who
has allowed it, the way a desktop app would. Use it to try the TSI API, or as the starting point for your own
app. It is written in Python 3.9 or later and uses only the standard library. It runs on Windows, Mac and Linux.

The API itself is described in the guide: <https://tsi.termosense.com/developer/guide.html>.

## Before you start

We register your app first, and you get a *client id*. It is not a secret. To have an app registered, the
company needs a developer account. Someone in it must accept the developer terms at
<https://tsi.termosense.com/developer/>.

## Try it

```
python -m tsi_demo login YOUR_CLIENT_ID      # opens the browser: log in to TSI and allow the app
python -m tsi_demo show                      # every facility: units, latest values, alarm state and limits
python -m tsi_demo watch                     # the same every five minutes, until Ctrl-C
python -m tsi_demo history UNIT_ID --days 7
python -m tsi_demo logout                    # ends the permission at TSI and forgets it here
```

`show` prints, for example:

```
Demo Store
  Frys 1: -21.5 °C, normal [below -18 for 30 min]
  Frys 2: -12 °C, alarm (not acknowledged) [below -18 for 30 min], LATE since 2026-12-23T10:00:00Z
```

`login --site` logs in to another TSI server, and `--path` sets the return path registered for your app
(default `/callback`). `--store` keeps the tokens somewhere else.

## What it does, and where

| File | What |
|---|---|
| `tsi_demo/oauth.py` | Login: OAuth 2.1 with PKCE in the person's own browser. The answer comes back to `http://127.0.0.1` on any free port. The app checks `state` and `iss`, and turns away anything else that calls the port. |
| `tsi_demo/store.py` | The tokens, encrypted with DPAPI for the Windows user, or in a file only you can read elsewhere. Saving swaps in a whole new file, so a crash never leaves half of one. |
| `tsi_demo/api.py` | Reading. It renews the access token a minute before the hour is up, and once more after a 401. It waits as long as `Retry-After` says after a 429, and longer and longer after a 500 or 503. It reads lists a page at a time and follows `next` through long histories. Each question asks with `?fields=` for only the fields used. |
| `tsi_demo/__main__.py` | The commands above. |
| `tests/` | The whole app against a fake TSI that follows the same rules: `python -m unittest discover -s tests` |

## Three things that matter in your own app

1. **A refresh token works once.** Save the new tokens before you use them. If an old refresh token is sent
   again, TSI assumes it was copied and ends the permission, and the person has to allow the app again. Renew
   from one place at a time; the demo uses a lock.
2. **Keep the tokens to this person on this computer.** Store them as `store.py` does, and send them only to TSI.
3. **When the person logs out, end the permission** (`logout` posts to `/oauth/revoke`). The person can also
   end it themselves in TSI under My login → Connected apps (Min inloggning → Anslutna appar).

## Licence

MIT. See [LICENSE](LICENSE).
