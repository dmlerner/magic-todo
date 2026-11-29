# Installing the web app (phone, tablet, desktop)

The app is served over HTTPS on the tailnet so Android offers **Install app** and it works away
from home:

**https://desktop.example.ts.net:8445/**

The phone or tablet needs Tailscale on. Plain `http://192.168.1.40:8377` still works on the LAN,
but Chrome only installs apps from HTTPS, and the service worker (offline mode) only runs on
HTTPS or localhost.

## How it is set up

- **tailscale serve**, tailnet only (not Funnel), port 8445, whole site to the server:

  ```sh
  sudo tailscale serve --bg --https=8445 http://127.0.0.1:8377
  tailscale serve status        # shows "https://desktop.example.ts.net:8445 (tailnet only)"
  sudo tailscale serve --https=8445 off   # to remove it
  ```

  `sudo` because this user isn't the tailscale operator (tailscaled is the snap,
  `snap.tailscale.tailscaled`, enabled at boot). `--bg` stores the config in tailscaled's state
  (`/var/snap/tailscale/common`), so it comes back after a reboot with no unit of ours.
  Port 443 on this machine is a public Funnel for other projects and 8444 is tailnet-only
  path routes for mealprep/jordan-budget; both are left alone. The app wants its own port
  because it lives at `/` and calls `/api`. The certificate is tailscale's Let's Encrypt cert for
  `desktop.example.ts.net`, renewed by tailscaled.
- **Auth:** Alex's own tailnet devices need no token (since 2026-11-16, todo dak1: the server asks
  `tailscale whois` about the forwarded client address; README "Auth"). Anything else arriving
  through the proxy carries `X-Forwarded-For` / `Tailscale-User-Login`, so it needs the token even
  though it comes from 127.0.0.1. The login link still works (a cookie on the LAN URL doesn't carry over):

  ```
  https://desktop.example.ts.net:8445/login?token=$(cat ~/.config/magic-todo/token)
  ```

- **Manifest and icons**: `web2/public/manifest.json` (name "Magic to-do", short name "To-do",
  standalone; `id`, `start_url` and `scope` are all `/`, exactly as in v1, so the app installed from
  v1 is the same app and picks up v2 by itself), `web2/public/icons/` (192 and 512 px, a 512 px
  maskable one for Android's adaptive icons, and a 180 px apple-touch-icon; v2's lime check on black).
  The PNGs are rendered from the two SVGs there:
  `cd web2/public/icons && convert -background none -density 300 icon.svg -resize 512x512 icon-512.png`
  (and so on; the maskable one has no rounded corners or transparency: `-alpha off`).
- **Launcher shortcuts and share target** (MTD-hxxf9f), both in `manifest.json`: long-pressing the icon
  lists Add task (`/?capture=me`), Claude job (`/?capture=claude`), Today (`/#/today`) and Needs you
  (`/#/claude`); sharing text or a link from another app lists "To-do" and opens `/?share=1&title=&text=&url=`.
  `web2/src/launch.ts` reads that once at start: the shared title, text and link go into the capture
  box as a draft (nothing is saved until Add or Claude is tapped; an existing draft keeps its text and
  the share is added below it), the shortcut's send button is the one marked last used, the sheet opens
  (phone) or the bar takes focus (tablet, desktop), and the query is removed from the address.
  Chrome only shows shortcuts and a share target for a **WebAPK** (a real installed app that Chrome
  asks Google's WebAPK server to mint); a plain "Add to Home screen" shortcut shows neither. **Checked 2026-11-13 on Alex's phone
  (MTD-nz3gu8): his install is a plain shortcut, not a WebAPK.** `pm list packages | grep -i webapk` lists
  nothing; the "To-do" icon is a pinned shortcut owned by `com.android.chrome` (`dumpsys shortcut`, label
  "To-do", flags PinIc-fIc-aStr). So the manifest shortcuts and the share target do not show for it. A WebAPK
  would need removing the icon and installing again from Chrome's menu (not done: it would change the
  phone, and the private tailnet host may not get one anyway). The native app (`android/`) has its own shortcuts and
  share target, so these matter for the tablet and for a PWA install only.
- **Service worker** `web2/sw.template.js`, built into `web2/dist/sw.js` with the build's file list and
  hash: it precaches the whole shell (`/`, `assets/app.js`, `assets/app.css`, fonts, manifest, icons).
  Shell files are **stale-while-revalidate** (MTD-94ue2k): the cached copy is served at once and the
  network is asked in the background to refresh it, so a slow or reconnecting tailnet costs nothing
  (before, it was network-first with a 3 s timeout: up to 3 s of blank screen). The very first load
  has nothing cached and waits on the network. The page on screen can therefore be one build behind;
  see below for how it catches up. It never touches `/api` or
  `/login`. Every build has its own cache (`mt2-<build>`): the new worker installs, takes over at once
  and deletes every older cache (v1's `mt-shell-v1` included), and the page reloads into the new
  build (`web2/src/sw-register.ts`): at once when it loaded less than 10 s ago and nothing is typed,
  otherwise when the app is next hidden. Nothing
  to bump by hand.
- **Upgrading from v1**: the installed v1 app's worker is network-first too, so the first online launch
  after the switch loads v2's page from the server; v2 then registers its worker (same `/sw.js` URL,
  new content), which replaces v1's and clears its cache.
- **Offline mode** (`web2/src/data/live.ts`): every full fetch of the list is saved on the device
  (`localStorage` key `mt2.snapshot`). When the server can't be reached (no network, or tailscale serve
  answering 502/503/504 because the server is down), the app draws that list at once on every start (not only offline) and replaces it with the fresh one
  when the fetch answers; only when the fetch fails does it show that list with a bar "Offline · last
  known list, from 14:05", turns off ticking, capture and the editors, and goes back to normal on the
  first poll that gets through (every 3 s).

## Installing on Android (phone, tablet)

1. With Tailscale on, open the login link above in Chrome. It lands on the app.
2. Chrome menu (⋮) > **Add to Home screen** (on some versions: **Install app**).
3. Tap **Install**.

It opens full screen from its own icon, like an app. On the desktop, Chrome's address bar
offers the same install icon; a bookmark works just as well.

## Checking it

- `venv/bin/python -m pytest tests/test_web.py -k "installable or offline or service_worker"`:
  `test_installable` runs Chrome's own installability check (full Chromium with a
  non-incognito profile, because the headless shell skips the check and reports nothing) and waits
  for `beforeinstallprompt`. `test_offline_shows_last_known_list` goes offline, reloads,
  and fakes a 502. `test_service_worker_replaces_v1_cache` checks v1's cache is cleared.
- On 2026-11-09 the live URL passed the same check: no installability errors, and
  `beforeinstallprompt` fired. Curl shows a valid certificate (`ssl_verify_result=0`).
- 2026-11-09, v2 (MTD-bppl7x): the same URL serves v2; through the tailnet with the login link, the
  worker took control with one cache (`mt2-...`), no console errors at phone, tablet and desktop sizes.

## A fresh machine (or after a rebuild)

`systemd/install.sh` is safe to rerun. It makes `venv/` if missing, turns on linger (user units start at
boot without a login), copies and enables the eleven units, restarts them, and then prints a `TODO:` line
for each thing it can't do itself: `~/gdrive` pointing at the Drive folder (the units run
`%h/gdrive/life/personal/magic-todo/bin/...`), the `tailscale serve` line above, `~/.config/claude/oauth-token`,
the Keep master token, and Claude Code itself. Nothing else needs building: `web2/dist/` is committed.
The server makes `~/.config/magic-todo/token` on first start; HA's `secrets.yaml` `magictodo_bearer` must
then be set to it (docs/voice.md).

Checked 2026-11-09 (MTD-3hk7hy) on this desktop without rebooting: the installed unit files match
`systemd/`, every timer, path and the server are enabled (`WantedBy` default/timers), linger is on, and
the `tailscale serve` config lives in tailscaled's state, so all of it comes back after a reboot.
