# The Growatt Shiner web API

Notes from reverse-engineering the Vue app served at `https://shiner-us.growatt.com`
(app version `v1.0.16.4`). Undocumented and subject to change without notice.

All paths below are relative to `https://<host>/web`. The app sends
`withCredentials: true`, but the bearer token in the `Authorization` header is
what actually authorises a request.

## Response envelope

Every endpoint answers **HTTP 200**, including for failures. The verdict is in
the body:

```json
{ "code": 0, "data": { ... }, "msg": "SUCCESS" }
{ "code": 500, "data": "user not found", "msg": "USER_NOT_FOUND", "metadata": null }
```

`code == 0` means success. An expired token is the exception: it returns a real
HTTP 401.

## Authentication

### 1. Fetch a login key

```
GET /v1/auth/login  ->  { "code": 0, "data": { "key": "qkRopqEqhoTmXtEi" } }
```

A fresh 16-character key per call, used as a salt below.

### 2. Post credentials

```
POST /v1/auth/login
{
  "username":       "<account>",
  "password":       "<SHA1(key + SHA1(plaintext))>",
  "us_authorize":   "<hex, see below>",
  "expire_minutes": 43200
}
```

`expire_minutes` is the token lifetime the client asks for. The web UI sends
`480` normally and `43200` (30 days) when "remember me" is ticked.

The login form also collects a captcha (`POST /v1/auth/captcha` returns
`{ b64, captchaKey }`, a PNG data URI plus a handle) and the page sends
`captcha` / `captchaKey` alongside the fields above. **The server does not
enforce them on a first attempt** — a login posted without either field is
processed and fails only on the credentials themselves. Captcha enforcement
appears to kick in after repeated failures.

### 3. Use the token

The token is **not in the response body**. It arrives in the `authorization`
*response header* of the login call, already carrying its prefix:

```
authorization: Bearer eyJ...        (a JWT)
```

The app's response interceptor stores that header verbatim whenever it is
present:

```js
e.headers.authorization && localStorage.setItem("authorization", e.headers.authorization)
```

Because this runs on *every* response, the server can rotate the token
mid-session — a client should re-read the header each time rather than only at
login. Ordinary data calls do not send it back.

Replay it verbatim, prefix included:

```
Authorization: Bearer eyJ...
```

An expired token yields a real HTTP 401.

## The `us_authorize` field

This is the interesting part. The login bundle does:

```js
const key = Buffer.alloc(16); key.write("VidaGrid&Growatt");
const iv  = Buffer.alloc(16); iv.write("Growatt&Password");
const buf = Buffer.alloc(password.length); buf.write(password);
const out = new ModeOfOperationCFB(key, iv, password.length).encrypt(buf);
us_authorize = Buffer.from(out).toString("hex");
```

Both the key and the IV are hardcoded constants, identical for every account.
The cipher is **aes-js `ModeOfOperationCFB`** with the *segment size set to the
length of the password*, which has two consequences:

1. The plaintext is exactly one segment, so the shift register never advances.
   CFB therefore collapses to a plain XOR against `E(IV)` — a fixed 16-byte
   keystream, `683ff865ad08d9f03dfeb6d2e51ea355`.

2. aes-js only produces 16 keystream bytes per segment. For passwords longer
   than 16 characters, its inner loop indexes past the end of that array, XORs
   against `undefined` (coerced to `0`), and **leaves every byte after the 16th
   in the clear**. Verified against the live bundle: encrypting
   `ThisIsALongPassword123` yields
   `3c579116e47b98bc5290d182846dd022` + `6f7264313233`, where the tail is a
   literal `ord123`.

So `us_authorize` is not meaningfully encryption — it is obfuscation with a
published key, and it leaks the tail of long passwords. Any reimplementation
must reproduce the quirk exactly, because the server validates the result.

`Buffer.alloc(password.length)` also sizes the buffer in UTF-16 code units
while `.write()` fills it with UTF-8, so non-ASCII passwords get truncated.

## Endpoints

Selected from the 93 defined in the app's API module.

### Plants and sites

| Method | Path | Notes |
|---|---|---|
| GET | `/v1/plant/overview` | Account-wide totals |
| GET | `/v1/plant/count` | |
| GET | `/v2/plants/{page}/{perPage}?name=&filter=` | Plant list |
| GET | `/v2/plant/{plantId}/overview` | |
| GET | `/v1/site/{siteId}/overview` | |
| GET | `/v1/site/{siteId}/flows/curve/energy?startTime=&endTime=` | Energy curve |

### Devices

| Method | Path | Notes |
|---|---|---|
| GET | `/v1/inverter/{sn}?lang=en-us` | Live inverter readings |
| GET | `/v1/inverter/{sn}/diagram` | Power flow: PV / grid / load / battery |
| GET | `/v1/inverter/{sn}/battery?lang=en-us` | Battery detail |
| GET | `/v1/inverter/{sn}/flows/curve/{chartType}?startTime=&endTime=` | History curves |
| GET | `/v1/inverter/{sn}/category` | Available history tags |
| GET | `/v1/inverter/details/history/{page}/{perPage}?inverter_sn=&resource=&startTime=&endTime=` | History rows |
| GET | `/v1/inverters/alerts` | |
| GET | `/v1/equipment/data-plan?did={id}` | Datalogger info |

### Storage / EMS

| Method | Path |
|---|---|
| GET | `/v1/ems/{sn}/curve/energy?start_time=&end_time=` |
| GET | `/v1/ems/{sn}/alerts?type=&page=&pageSize=&startTime=&endTime=` |
| GET | `/v1/ems/subdevices?emsSn=&type=` |
| GET | `/v1/ems/{sn}/meter/{id}` |

### Account

| Method | Path |
|---|---|
| GET | `/v1/user/0` |
| POST | `/v1/auth/logout` |
| POST | `/v1/auth/authorize` |

### Write operations

The API also exposes device control — `POST /v1/inverter/{sn}/mode`,
`POST /v1/device/setconfig/{sn}/xxxx`, `GET /v1/device/restart/{sn}/xxxx`,
firmware upload and upgrade. This integration does not use any of them.

## Rate limiting

Growatt has been reported to temporarily lock accounts (up to ~24 hours) that
poll too aggressively, and to start demanding captchas after repeated failed
logins. Dataloggers upload every few minutes, so polling faster than that gains
nothing.
