"""Build helper (not part of the app): blank the built-in IGDB/Twitch keys.

Usage: py strip_igdb_keys.py scraping.py config.py
Run by build.bat on the source files, which it restores after the build.
Fails if it cannot find the keys, so a build never ships them by accident.
"""
import re
import sys

PATTERN = re.compile(
    rb'^(\s*_(?:IGDB_)?(?:FALLBACK_)?(?:CLIENT_ID|CLIENT_SECRET|ACCESS_TOKEN)(?:_FALLBACK)?\s*=\s*)"[^"\r\n]+"',
    re.M)

secrets, problems = [], []
for path in sys.argv[1:]:
    data = open(path, "rb").read()
    secrets += [m.group(0).split(b'"')[1] for m in PATTERN.finditer(data)]
    new, count = PATTERN.subn(rb'\1""', data)
    if count != 3:
        problems.append(f"{path}: expected 3 key lines, found {count}")
    open(path, "wb").write(new)

for path in sys.argv[1:]:
    data = open(path, "rb").read()
    problems += [f"{path} still contains a key" for s in secrets if s in data]

if problems:
    print("\n".join(problems))
    sys.exit(1)
print(f"Removed {len(secrets)} built-in IGDB keys from {', '.join(sys.argv[1:])}")
