"""Check the login crypto against vectors taken from the live Shiner bundle.

The expected values were produced by running the site's own sha1 module and its
aes-js CFB path in the browser, so a pass here means this reimplementation
agrees with what the server is actually shown.

    python tools/test_crypto.py
"""

from __future__ import annotations

from _loader import load_api

api = load_api()
_sha1, hashed_password, us_authorize = api._sha1, api.hashed_password, api.us_authorize

# (label, actual, expected)
CASES: list[tuple[str, str, str]] = [
    (
        "sha1('hello')",
        _sha1("hello"),
        "aaf4c61ddcc5e8a2dabede0f3b482cd9aea9434d",
    ),
    (
        "us_authorize('Passw0rd!')  -- shorter than one AES block",
        us_authorize("Passw0rd!"),
        "385e8b16da38ab941c",
    ),
    (
        "us_authorize('ThisIsALongPassword123')  -- tail stays in the clear",
        us_authorize("ThisIsALongPassword123"),
        "3c579116e47b98bc5290d182846dd0226f7264313233",
    ),
    (
        "hashed_password('qkRopqEqhoTmXtEi', 'Passw0rd!')",
        hashed_password("qkRopqEqhoTmXtEi", "Passw0rd!"),
        "4840235cd6f64c7a5b3f9a30af591fe6f9d801ca",
    ),
]


def main() -> int:
    failures = 0
    for label, actual, expected in CASES:
        ok = actual == expected
        if not ok:
            failures += 1
        print(f"{'PASS' if ok else 'FAIL'}  {label}")
        if not ok:
            print(f"      expected {expected}")
            print(f"      actual   {actual}")

    # The 22-character case must leave 'ord123' as literal ASCII at the end,
    # which is the aes-js overflow bug this client has to reproduce.
    tail = bytes.fromhex(us_authorize("ThisIsALongPassword123"))[16:]
    ok = tail == b"ord123"
    failures += not ok
    print(f"{'PASS' if ok else 'FAIL'}  long-password tail is cleartext ({tail!r})")

    print(f"\n{failures} failure(s)")
    return 1 if failures else 0


if __name__ == "__main__":
    raise SystemExit(main())
