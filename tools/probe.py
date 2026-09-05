#!/usr/bin/env python3
"""Log in to the Shiner API and dump what it returns, for entity mapping.

Run this anywhere that has Python plus ``aiohttp`` and ``cryptography`` -- a
Home Assistant box already has both::

    python tools/probe.py --username YOU --out probe.json

The password is read from the GROWATT_PASSWORD environment variable, or prompted
for without echo.  Nothing is written to disk except the JSON dump, and that is
scrubbed of credentials and of identifying details (names, addresses,
coordinates) before it is saved, so it is safe to pass around.  Use
--keep-personal if you need the real values.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import os
import sys
from pathlib import Path
from typing import Any

import aiohttp

from _loader import load_api

_api = load_api()
ShinerClient, ShinerError = _api.ShinerClient, _api.ShinerError

CREDENTIALS = {"token", "authorization", "access_token", "accessToken", "jwt", "password"}

# Also stripped so the dump can be shared for entity mapping without handing
# over where the user lives.  Pass --keep-personal to leave these alone.
PERSONAL = {
    "address",
    "city",
    "country",
    "province",
    "state",
    "postcode",
    "zip",
    "lat",
    "lng",
    "latitude",
    "longitude",
    "username",
    "user_name",
    "email",
    "phone",
    "owner",
    "img",
    "name",
    "alias",
    "plantName",
    "siteName",
}


def _is_register_row(node: dict[str, Any]) -> bool:
    """True for a row of the inverter detail view.

    Those rows are ``{name, value, unit, address, formula}`` where ``name`` is a
    label like "Inverter Temp", not anything personal.  Redacting it would strip
    exactly the information the dump exists to convey.
    """
    return "value" in node and any(
        k in node for k in ("formula", "address", "unit")
    )


def scrub(value: Any, keep_personal: bool = False) -> Any:
    """Strip credentials, and by default anything identifying, from the dump."""
    drop = CREDENTIALS if keep_personal else CREDENTIALS | PERSONAL

    if isinstance(value, dict):
        keys = drop - {"name"} if _is_register_row(value) else drop
        return {
            k: ("<redacted>" if k in keys else scrub(v, keep_personal))
            for k, v in value.items()
        }
    if isinstance(value, list):
        return [scrub(v, keep_personal) for v in value]
    return value


async def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--username", required=True)
    parser.add_argument("--base-url", default="https://shiner-us.growatt.com")
    parser.add_argument("--out", default="probe.json")
    parser.add_argument(
        "--keep-personal",
        action="store_true",
        help="leave names, addresses and coordinates in the dump",
    )
    args = parser.parse_args()

    password = os.environ.get("GROWATT_PASSWORD") or getpass.getpass("Password: ")

    results: dict[str, Any] = {}

    async with aiohttp.ClientSession() as session:
        client = ShinerClient(
            session, args.username, password, base_url=args.base_url
        )
        try:
            await client.async_login()
        except ShinerError as err:
            print(f"login failed: {err}", file=sys.stderr)
            return 1
        print("login ok")

        async def call(name: str, coro: Any) -> Any:
            try:
                data = await coro
                results[name] = data
                print(f"  {name}: ok")
                return data
            except ShinerError as err:
                results[name] = {"__error__": str(err)}
                print(f"  {name}: {err}")
                return None

        await call("overview", client.async_get_overview())
        plants = await call("plant_list", client.async_get_plant_list())

        # Walk into whatever the plant list turned out to look like.
        for plant_id in _ids(plants, ("plantId", "plant_id", "id")):
            await call(f"plant_{plant_id}", client.async_get_plant(plant_id))
            await call(f"site_{plant_id}", client.async_get_site(plant_id))

        for serial in _ids(
            results, ("inverterSn", "inverter_sn", "sn", "serial", "deviceSn")
        ):
            await call(f"device_{serial}", client.async_get_device(serial))
            await call(f"diagram_{serial}", client.async_get_diagram(serial))
            await call(f"battery_{serial}", client.async_get_battery(serial))

        await call("alerts", client.async_get_alerts())

    Path(args.out).write_text(
        json.dumps(scrub(results, args.keep_personal), indent=2, sort_keys=True),
        encoding="utf-8",
    )
    note = "credentials" if args.keep_personal else "credentials and personal details"
    print(f"\nwrote {Path(args.out).resolve()} ({note} redacted)")
    return 0


def _ids(blob: Any, keys: tuple[str, ...], limit: int = 12) -> list[str]:
    """Collect every value stored under any of ``keys``, anywhere in ``blob``."""
    found: list[str] = []

    def walk(node: Any) -> None:
        if len(found) >= limit:
            return
        if isinstance(node, dict):
            for key, value in node.items():
                if key in keys and isinstance(value, (str, int)) and value != "":
                    if str(value) not in found:
                        found.append(str(value))
                else:
                    walk(value)
        elif isinstance(node, list):
            for item in node:
                walk(item)

    walk(blob)
    return found


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
