# Growatt (Shiner) for Home Assistant

A Home Assistant integration for Growatt accounts that have been migrated to the
**Shiner** platform (`shiner-us.growatt.com` / the Shiner mobile app).

Growatt's migration to Shiner moved the cloud API to a new host with a new
authentication scheme. The built-in `growatt_server` integration still talks to
the legacy endpoints, which continue to answer but no longer return current
data — so the built-in integration reports stale or empty values. This
integration talks to the Shiner API directly.

## Status

Working against the Shiner web API. See [API.md](API.md) for the reverse-engineered
protocol notes.

## Installation

### HACS (recommended)

1. HACS → ⋮ (top right) → **Custom repositories**
2. Repository: `https://github.com/astrohome/growatt-shiner-ha`, type **Integration** → **Add**
3. Search HACS for **Growatt (Shiner)** → **Download**
4. Restart Home Assistant

### Manual

Copy `custom_components/growatt_shiner/` into your `config/custom_components/`
directory and restart Home Assistant.

## Setup

**Settings → Devices & Services → Add Integration → Growatt (Shiner)**

Enter the same account and password you use for the Shiner app, and pick your
regional server. The integration logs in, keeps a 30-day token, and renews it
automatically.

## Polling

The default update interval is **5 minutes**.

This is deliberate. Growatt dataloggers only upload every few minutes, so faster
polling gets you nothing fresher — and Growatt has been observed temporarily
locking accounts that poll aggressively. The interval is configurable
(**Configure** on the integration, floor of 60 seconds), but raising it is
rarely worth the risk of a 24-hour lockout.

## A note on credentials

Home Assistant stores your Growatt password in its config entry, because the
integration needs it to renew tokens unattended. That is the same trade the
built-in Growatt integration makes. If you would rather not, you can create a
secondary Growatt account with view-only access to the plant and use that.

## Troubleshooting

**"The server is asking for a captcha"** — Growatt starts demanding a captcha
after repeated failed logins. Sign in once manually at your regional Shiner web
portal to clear it, then reload the integration.

**"The account or password was rejected"** — if the credentials are definitely
right, the account may be in a temporary lockout. Wait it out (reports suggest
up to 24 hours) before retrying, and consider a longer poll interval.

## Development tools

`tools/test_crypto.py` checks the login crypto against vectors captured from the
live Shiner JavaScript bundle. It needs nothing but `cryptography`:

```bash
python tools/test_crypto.py
```

`tests/` exercises the integration inside a real Home Assistant test harness
with the Growatt client faked out: device linking, token rotation without
reloads, and the Online/Last report freshness logic.

```bash
pip install -r requirements_test.txt
pytest
```

`tools/probe.py` logs in and dumps every endpoint response to JSON, with tokens
and passwords redacted. Useful when adding entities for hardware this has not
been tested against (batteries, meters, EMS controllers):

```bash
python tools/probe.py --username YOUR_ACCOUNT --out probe.json
```

## Disclaimer

Not affiliated with or endorsed by Growatt. The API this talks to is
undocumented and may change without notice.
