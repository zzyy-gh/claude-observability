"""Claude Code CLI hook -> Agent Observatory activity stream.

Wire this into ~/.claude/settings.json (see settings-snippet.json). On every
tool call in your normal `claude` CLI sessions, this posts the hook payload to
the running Observatory so your real usage shows up in the same activity feed.

It reads the hook JSON from stdin, forwards it, and ALWAYS exits 0 so it can
never block or slow down your CLI -- even if the Observatory isn't running.
"""

import json
import sys
import urllib.request

INGEST_URL = "http://localhost:8000/ingest"


def main() -> None:
    try:
        payload = sys.stdin.read()
        if not payload.strip():
            return
        req = urllib.request.Request(
            INGEST_URL,
            data=payload.encode("utf-8"),
            headers={"Content-Type": "application/json"},
            method="POST",
        )
        urllib.request.urlopen(req, timeout=1.5).read()
    except Exception:
        pass  # never interfere with the CLI


if __name__ == "__main__":
    main()
