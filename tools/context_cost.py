"""Per-turn cost of unattended sessions by context size, and what a lower compact_window would save (todo xqpg).

Usage: python3 -I tools/context_cost.py [DAYS=7]   (reads metrics.db and ~/.claude/projects transcripts; docs/quota.md "Context size")
"""
import json, sqlite3, glob, os, sys, datetime as dt
from collections import defaultdict
DB = os.path.expanduser("~/.local/share/magic-todo/metrics.db")
DAYS = int(sys.argv[1]) if len(sys.argv) > 1 else 7
since = (dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=DAYS)).isoformat()
con = sqlite3.connect(DB)
KINDS = ("run", "reply", "sendback", "status", "job-run", "job-status")
rows = con.execute(f"select distinct session_id, kind from claude_calls where started >= datetime('now','-{DAYS} days') "
                   f"and kind in ({','.join('?'*len(KINDS))}) and session_id is not null", KINDS).fetchall()
sess = {}
for sid, kind in rows:
    sess.setdefault(sid, kind if kind != "reply" else sess.get(sid, "reply"))
logged = con.execute(f"select round(sum(cost_usd),1) from claude_calls where started >= datetime('now','-{DAYS} days') and kind in ({','.join('?'*len(KINDS))})", KINDS).fetchone()[0]
PRICE = {"opus": 3.1, "sonnet": 1.78, "haiku": 0.52, "fable": 6.4}  # $/M input-equivalent, fitted from model_usage
def price(m): return next((v for k, v in PRICE.items() if k in (m or "")), 3.1) / 1e6
files = {os.path.basename(f)[:-6]: f for f in glob.glob(os.path.expanduser("~/.claude/projects/*/*.jsonl"))}
def turns(path):
    msgs, order, comp = {}, [], []
    with open(path) as fh:
        for line in fh:
            try: d = json.loads(line)
            except Exception: continue
            if d.get("timestamp", "") < since: continue
            if d.get("type") == "system" and d.get("subtype") == "compact_boundary":
                comp.append(len(order)); continue
            if d.get("type") != "assistant" or d.get("isSidechain"): continue
            m = d["message"]; u = m.get("usage") or {}
            if m.get("model", "").startswith("<"): continue
            if m["id"] not in msgs: order.append(m["id"])
            msgs[m["id"]] = (m.get("model"), u)
    out = []
    cset = set(comp)
    for i, mid in enumerate(order):
        model, u = msgs[mid]
        cc = u.get("cache_creation") or {}
        w1h = cc.get("ephemeral_1h_input_tokens", u.get("cache_creation_input_tokens", 0)); w5 = cc.get("ephemeral_5m_input_tokens", 0)
        cr = u.get("cache_read_input_tokens", 0); inp = u.get("input_tokens", 0); o = u.get("output_tokens", 0)
        out.append(dict(model=model, inp=inp, cr=cr, w1h=w1h, w5=w5, o=o, ctx=inp + cr + w1h + w5, after_compact=i in cset))
    return out
def cost(t, ctx=None):
    p = price(t["model"])
    if ctx is None:
        return p * (t["inp"] + 5 * t["o"] + 0.1 * t["cr"] + 2 * t["w1h"] + 1.25 * t["w5"])
    new = t["inp"] + t["w1h"] + t["w5"]
    new = min(new, ctx); read = ctx - new
    return p * (5 * t["o"] + 0.1 * read + 2 * new)
def subcost(sid, path):
    tot = 0.0
    for f in glob.glob(os.path.join(path[:-6], "subagents", "*.jsonl")):
        seen = {}
        for line in open(f):
            try: d = json.loads(line)
            except Exception: continue
            if d.get("type") != "assistant" or d.get("timestamp", "") < since: continue
            seen[d["message"]["id"]] = d["message"]
        for m in seen.values():
            u = m.get("usage") or {}; cc = u.get("cache_creation") or {}
            tot += price(m.get("model")) * (u.get("input_tokens", 0) + 5 * u.get("output_tokens", 0) + 0.1 * u.get("cache_read_input_tokens", 0)
                                            + 2 * cc.get("ephemeral_1h_input_tokens", u.get("cache_creation_input_tokens", 0)) + 1.25 * cc.get("ephemeral_5m_input_tokens", 0))
    return tot
BUCKETS = [(0, 60e3, "<60k"), (60e3, 100e3, "60-100k"), (100e3, 140e3, "100-140k"), (140e3, 1e9, "140k+")]
bk = defaultdict(lambda: [0, 0.0, 0.0])  # turns, cost, cache-part cost
POST = []  # context right after a real compaction
data = {}
missing = 0; sub_total = 0.0
for sid in sess:
    f = files.get(sid)
    if not f: missing += 1; continue
    ts = turns(f)
    if not ts: continue
    data[sid] = ts
    sub_total += subcost(sid, f)
    for t in ts:
        if t["after_compact"]: POST.append(t["ctx"])
        c = cost(t); p = price(t["model"])
        for lo, hi, name in BUCKETS:
            if lo <= t["ctx"] < hi:
                b = bk[name]; b[0] += 1; b[1] += c; b[2] += p * (0.1 * t["cr"] + 2 * t["w1h"] + 1.25 * t["w5"])
main_total = sum(b[1] for b in bk.values())
print(f"window {DAYS}d: sessions {len(sess)} (no transcript {missing}), logged cost of these kinds ${logged}")
print(f"estimated main-thread ${main_total:.0f}, subagents ${sub_total:.0f}")
print("bucket     turns   cost   share  $/turn  cache-share")
for _, _, name in BUCKETS:
    n, c, cc = bk[name]
    print(f"{name:9} {n:6} {c:7.0f} {100*c/main_total:5.1f}% {c/max(n,1):6.3f}  {100*cc/max(c,1e-9):4.0f}%")
POST.sort(); B = POST[len(POST)//2] if POST else 20000
print(f"real compactions seen {len(POST)}, median context after {B/1e3:.0f}k (p25 {POST[len(POST)//4]/1e3:.0f}k, p75 {POST[3*len(POST)//4]/1e3:.0f}k)")
SUMMARY, PREFIX, BUFFER = 10000, 13700, 33000  # summary output; system prefix still cached; claude compacts at window-33k (167k seen at 200k)
REORIENT = 3  # extra turns after each compaction to find its place again (README 2026-11-21: "a few greps")
def simulate(W):
    total = 0.0; ncomp = 0; overhead = 0.0
    for sid, ts in data.items():
        off = 0.0  # tokens the simulated session holds fewer than the real one
        for t in ts:
            if t["after_compact"]: off = 0.0
            c = t["ctx"] - off
            if c >= W - BUFFER:
                p = price(t["model"])
                # compaction: read the context once, write a ~6k summary, rewrite the base afterwards; plus re-orientation turns
                oh = p * (0.1 * c + 5 * SUMMARY + 2 * (B - PREFIX) + 0.1 * PREFIX) + REORIENT * p * (0.1 * B + 2 * 2000 + 5 * 300)
                overhead += oh; total += oh; ncomp += 1
                off += c - B; c = B
            total += cost(t, c) if off else cost(t)
    return total, ncomp, overhead
print(f"post-compaction base B={B/1e3:.0f}k, re-orient {REORIENT} turns")
print("window  main$   saved  saved%  extra-compactions  overhead$")
for W in (200e3, 180e3, 160e3, 140e3, 120e3, 100e3):
    t, n, oh = simulate(W)
    print(f"{W/1e3:4.0f}k  {t:6.0f}  {main_total-t:6.0f}  {100*(main_total-t)/main_total:5.1f}%  {n:5}  {oh:7.1f}")
