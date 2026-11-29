"""One Gmail search for the jobs mail trigger (jobtrig.py), as JSON on stdout.

Runs in the spam project's venv (it has the Google libraries and the OAuth token, the same ones
the gmail skill uses), so magic-todo's own venv needs no Google packages:

    ~/gdrive/life/devtools/spam/venv/bin/python -I gmail_query.py 'QUERY' [--max 200] [--skip-stdin]

`--skip-stdin`: message ids to leave out (already handled), one per line on stdin; they cost
nothing beyond the list call. Prints [{"id", "thread", "from", "subject", "date", "internal"}], newest first (`internal` is
Gmail's internalDate in epoch seconds). Costs 5 quota units per page plus 5 per message, like
mailwatch. Exit 1 with the error on stderr when Gmail cannot be reached.
"""

import json
import sys
from pathlib import Path

SPAM = Path.home() / "gdrive/life/devtools/spam"


def main(argv: list[str]) -> int:
    import argparse
    ap = argparse.ArgumentParser(prog="gmail_query")
    ap.add_argument("query")
    ap.add_argument("--max", type=int, default=200, help="at most this many messages (newest first)")
    ap.add_argument("--skip-stdin", action="store_true", help="ids to leave out, one per line on stdin")
    a = ap.parse_args(argv)
    skip = {line.strip() for line in sys.stdin} if a.skip_stdin else set()
    sys.path.insert(0, str(SPAM))
    from gmail_auth import get_service   # noqa: E402
    msgs = get_service().users().messages()
    ids, token = [], None
    while len(ids) < a.max:
        res = msgs.list(userId="me", q=a.query, pageToken=token, maxResults=100).execute()
        ids += [m["id"] for m in res.get("messages", []) if m["id"] not in skip]
        token = res.get("nextPageToken")
        if not token:
            break
    out = []
    for i in ids[:a.max]:
        m = msgs.get(userId="me", id=i, format="metadata", metadataHeaders=["From", "Subject", "Date"]).execute()
        h = {x["name"]: x["value"] for x in m["payload"].get("headers", [])}
        out.append({"id": i, "thread": m["threadId"], "from": h.get("From", ""), "subject": h.get("Subject", ""),
                    "date": h.get("Date", ""), "internal": int(m["internalDate"]) // 1000})
    json.dump(out, sys.stdout, ensure_ascii=False)
    print()
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main(sys.argv[1:]))
    except Exception as e:   # noqa: BLE001 - one line for the caller, which records it
        print(f"gmail_query: {type(e).__name__}: {e}", file=sys.stderr)
        sys.exit(1)
