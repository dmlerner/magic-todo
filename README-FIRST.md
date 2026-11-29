# magic-todo (shared copy)

This is a snapshot of one person's home-grown to-do system, shared so friends can read it, borrow
ideas or run their own. It was built for one machine and one household, so expect to adapt it:
paths, hostnames, Home Assistant entities and Google Drive folders are the owner's set-up with
names swapped for stand-ins (`/home/you`, `you@example.com`, `example.ts.net`, "Alex").

What it is: a SQLite-backed task store (`magictodo/`), one CLI (`bin/todo`), an HTTPS server with
a JSON API and live events (`bin/todo-server`), a React web app (`web2/`, built copy in
`web2/dist/`), completion-based recurrence (next due = completion + interval), an optional Google
Keep mirror, Home Assistant voice hooks, an Android/Wear shell (`android/`), and a dispatcher
that runs tasks assigned to `claude` as Claude Code sessions (`bin/todo-dispatch`).

Getting started:

    python3 -m venv venv && venv/bin/pip install -r requirements.txt -r requirements-dev.txt
    venv/bin/pytest -q                      # the Python tests use a temp data dir
    bin/todo add "try it" && bin/todo list
    bin/todo-server                         # then open the printed URL

`README.md` documents every command and API route; `docs/install.md` the systemd units
(`systemd/install.sh`); `docs/design-v2.md` the app's design. Secrets are never in the repo: they
live in `~/.config/magic-todo/` (see README "Secrets"). History starts at the first export; the
owner's own history stays private.
