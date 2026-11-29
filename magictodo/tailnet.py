"""Who is on the other end of a tailnet connection, from Tailscale itself.

The server lets in, without the token, a request whose client address is a tailnet address
(100.64.0.0/10 or fd7a:115c:a1e0::/48) belonging to an untagged device of the same Tailscale user
that owns this machine (todo dak1: a browser that lost its cookie, e.g. a fresh profile on the
desktop, just works on every device of Alex's). The address is genuine: a direct connection's
source can't be forged over WireGuard, and uvicorn takes X-Forwarded-For only from loopback, i.e.
from `tailscale serve`. A Funnel request's forwarded address is a public one, so never matches.
Headers such as Tailscale-User-Login are not trusted: anything on the tailnet can send them
straight to port 8377.
"""

from __future__ import annotations

import ipaddress
import json
import shutil
import subprocess
import threading
import time

TAILNET_NETS = (ipaddress.ip_network("100.64.0.0/10"), ipaddress.ip_network("fd7a:115c:a1e0::/48"))
HIT_TTL = 600     # seconds a positive or negative answer is kept
MISS_TTL = 60     # a failed lookup (tailscale down, unknown peer) is retried sooner


def is_tailnet_ip(host: str) -> bool:
    try:
        ip = ipaddress.ip_address(host)
    except ValueError:
        return False
    return any(ip in n for n in TAILNET_NETS)


def _tailscale() -> str:
    return shutil.which("tailscale") or "/snap/bin/tailscale"


def _run_json(cmd: str, *args: str) -> dict | None:
    try:
        out = subprocess.run([_tailscale(), cmd, "--json", *args], capture_output=True, text=True, timeout=5)
    except (OSError, subprocess.SubprocessError):
        return None
    if out.returncode != 0:
        return None
    try:
        return json.loads(out.stdout)
    except ValueError:
        return None


class Owner:
    """`owns(ip)`: is `ip` an untagged device of this machine's Tailscale user? Cached per ip."""

    def __init__(self, status=lambda: _run_json("status"), whois=lambda ip: _run_json("whois", ip)):
        self._status, self._whois = status, whois
        self._login: str | None = None
        self._cache: dict[str, tuple[float, bool]] = {}
        self._lock = threading.Lock()

    def login(self) -> str | None:
        if self._login is None:
            st = self._status() or {}
            uid = str((st.get("Self") or {}).get("UserID", ""))
            self._login = ((st.get("User") or {}).get(uid) or {}).get("LoginName") or None
        return self._login

    def owns(self, ip: str) -> bool:
        if not is_tailnet_ip(ip):
            return False
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(ip)
            if hit and hit[0] > now:
                return hit[1]
        ok, known = self._check(ip)
        with self._lock:
            self._cache[ip] = (now + (HIT_TTL if known else MISS_TTL), ok)
        return ok

    def _check(self, ip: str) -> tuple[bool, bool]:
        """(owned, answer is firm)."""
        owner = self.login()
        who = self._whois(ip)
        if not owner or not who:
            return False, False
        node = who.get("Node") or {}
        login = (who.get("UserProfile") or {}).get("LoginName")
        return (login == owner and not node.get("Tags")), True
