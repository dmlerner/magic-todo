"""Replay saved session transcripts against the proposed sandbox/door rules.
For each watcher project: what each session touched outside its own folder, which sites, which
mail recipients, and how much of that was NEW compared with the project's earlier sessions.
`--sandbox [--since DATE] [JOB ...]`: replay each live managed job's runs against the job sandbox's rules
(docs/sandbox.md) and list what each would have had refused."""
import json, os, re, glob, sys, collections
from urllib.parse import urlparse
HOME = os.path.expanduser('~'); ROOT = HOME + '/.claude/projects'
LIFE = HOME + '/Drive/life'
PROJ = {  # name: (transcript dir suffix, folder under life/)
 'insurance': ('life-house-insurance', 'house/insurance'),
 'clinic':   ('life-health-medical-records-clinicbill', 'health/medical-records/clinicbill'),
 'xray':     ('life-health-medical-records-xray', 'health/medical-records/xray'),
 'dental':('life-health-medical-records-dental', 'health/medical-records/dental'),
 'househunt': ('life-house-househunt', 'house/househunt'),
 'beancount': ('life-finance-ledger-beancount', 'finance/ledger/beancount'),
 'blackfriday':('life-house-errands-blackfriday', 'house/errands/blackfriday'),
 'vonsapi':   ('life-house-vonsapi', 'house/vonsapi'),
}
def norm(p):
    p = p.replace('$HOME', HOME)
    if p.startswith('~'): p = HOME + p[1:]
    p = p.replace(HOME + '/gdrive/', HOME + '/Drive/')
    return os.path.normpath(p)
def area(p, cwd):
    p = norm(p)
    if p == cwd or p.startswith(cwd + '/'): return None
    if p.startswith('/tmp') or p.startswith('/dev') or p.startswith('/proc'): return None
    if p.startswith(HOME + '/.claude/skills'): return None           # tools
    if p.startswith(HOME + '/.claude/projects'): return None         # its own session storage/memory
    if p.startswith(LIFE + '/'):
        parts = p[len(LIFE)+1:].split('/')
        return 'life/' + '/'.join(parts[:2])
    if p.startswith(HOME + '/'):
        parts = p[len(HOME)+1:].split('/')
        return '~/' + '/'.join(parts[:2])
    if p.startswith(('/usr', '/bin', '/etc', '/lib', '/opt', '/var', '/sys', '/run', '/snap')): return None
    return None
PATH_RE = re.compile(r'''(?:"((?:/home/you|~|\$HOME)/[^"]+)"|'((?:/home/you|~|\$HOME)/[^']+)'|((?:/home/you|~/|\$HOME/)[^\s'";|&)<>]+))''')
URL_RE = re.compile(r'''https?://[^\s'"\\)<>]+''')
def dom(u):
    try: h = urlparse(u).hostname or ''
    except Exception: return None
    if not h or h in ('localhost',) or h.startswith(('127.', '192.168.', '10.')) or '.' not in h: return 'LOCAL'
    parts = h.split('.')
    return '.'.join(parts[-3:] if parts[-2] in ('co', 'com', 'gov') and len(parts[-1]) == 2 else parts[-2:])
def sessions(dirsuffix):
    out = []
    for d in os.listdir(ROOT):
        if not d.endswith(dirsuffix): continue
        for f in glob.glob(os.path.join(ROOT, d, '*.jsonl')):
            files = [f] + glob.glob(f[:-6] + '/subagents/*.jsonl')
            out.append(files)
    return out
def load(files, cwd):
    s = dict(ts=None, headless=False, reads=set(), writes=set(), doms=set(), local=False, sends=[], replies=0,
             drafts=0, searches=[], sudo=0, crontab=0, tools=0, denied=0)
    for f in files:
        for line in open(f, errors='replace'):
            try: r = json.loads(line)
            except ValueError: continue
            if r.get('entrypoint') == 'sdk-cli': s['headless'] = True
            if s['ts'] is None and r.get('timestamp'): s['ts'] = r['timestamp']
            msg = r.get('message') or {}
            content = msg.get('content') if isinstance(msg, dict) else None
            if not isinstance(content, list): continue
            for c in content:
                if not isinstance(c, dict): continue
                if c.get('type') == 'tool_result' and c.get('is_error') and 'denied' in json.dumps(c.get('content'))[:400]: s['denied'] += 1
                if c.get('type') != 'tool_use': continue
                s['tools'] += 1
                n, i = c.get('name'), c.get('input') or {}
                if n in ('Read', 'Grep', 'Glob'):
                    p = i.get('file_path') or i.get('path')
                    if p and (a := area(p, cwd)): s['reads'].add(a)
                elif n in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit'):
                    p = i.get('file_path') or i.get('notebook_path')
                    if p and (a := area(p, cwd)): s['writes'].add(a)
                elif n == 'WebFetch':
                    if (d := dom(i.get('url', ''))) and d != 'LOCAL': s['doms'].add(d)
                elif n == 'WebSearch': s['doms'].add('(web search)')
                elif n == 'Bash':
                    cmd = i.get('command', '')
                    for m in PATH_RE.finditer(cmd):
                        p = m.group(1) or m.group(2) or m.group(3)
                        if (a := area(p, cwd)): s['reads'].add(a)
                    for u in URL_RE.findall(cmd):
                        d = dom(u)
                        if d == 'LOCAL': s['local'] = True
                        elif d: s['doms'].add(d)
                    for m in re.finditer(r'gmail\s+send\b(.*)', cmd):
                        to = re.findall(r'--(?:to|cc|bcc)\s+["\']?([^\s"\']+)', m.group(1))
                        s['sends'].append(tuple(sorted(x.lower() for t in to for x in t.split(',') if '@' in x)))
                    s['replies'] += len(re.findall(r'gmail\s+reply\s', cmd))
                    s['drafts'] += len(re.findall(r'gmail\s+draft\s', cmd))
                    for m in re.finditer(r'''gmail\s+(?:search|count)\s+(?:-n\s+\d+\s+)?(?:'([^']*)'|"([^"]*)")''', cmd):
                        s['searches'].append(m.group(1) or m.group(2))
                    if re.search(r'(^|[;&|]\s*)sudo\s', cmd): s['sudo'] += 1
                    if re.search(r'crontab\s+(-[^l]|[^-])', cmd): s['crontab'] += 1
    return s
# --- `--sandbox [--since DATE] [JOB ...]` (MTD-qzt8at, 2026-11-19) ------------------------------------
# Replays each live managed job's runs (their session transcripts, subagents included) against the job
# sandbox's own rules (magictodo/sandbox.py: writable folders, the private list, the desktop's hosts, no
# unix sockets) and lists what would have been refused. Static and heuristic: Bash writes are read from
# redirects, tee, cp/mv/mkdir/touch/sed -i, `sl commit` and `pb` writes, resolved against the session's cwd.
LOCAL_PORTS = re.compile(r'(?:localhost|127\.0\.0\.1|0\.0\.0\.0|desktop[.\w]*|192\.168\.1\.\d+|100\.73\.131\.28)(?::\d+)?|:(?:9333|8377|8123|8445)\b')
BUS = re.compile(r'(?:^|[;&|(]\s*|\s)(systemctl\s+--user|systemd-run|crontab\s|sudo\s|notify-send|loginctl|busctl|gdbus|dbus-send)')
TODO = re.compile(r'(?:^|[\s;&|("\'])(?:\S*/)?(?:bin/todo(?:-job|-nl|-backlog)?|todo)(?=\s|$|["\';&|)])(?!\.)')
PB_WRITE = re.compile(r'(?:^|[;&|]\s*|\s)pb\s+(create|close|comment|update|edit|dep|init|reopen|claim|block)\b')
SL_WRITE = re.compile(r'(?:^|[;&|]\s*|\s)(?:sl|git)\s+(commit|add|addremove|amend|rm|mv|revert|shelve|rebase|goto|pull)\b')
WRITE_TARGETS = [re.compile(r'(?<![<>&0-9])>>?\s*("[^"]+"|\'[^\']+\'|[^\s;&|)]+)'),
                 re.compile(r'\btee\s+(?:-a\s+)?("[^"]+"|\'[^\']+\'|[^\s;&|)]+)'),
                 re.compile(r'\b(?:mkdir\s+(?:-p\s+)?|touch\s+)("[^"]+"|\'[^\']+\'|[^\s;&|)]+)'),
                 re.compile(r'\b(?:cp|mv|rsync)\s+(?:-\w+\s+)*(?:(?:"[^"]+"|\'[^\']+\'|[^\s;&|)]+)\s+)+("[^"]+"|\'[^\']+\'|[^\s;&|)]+)\s*(?:$|[;&|)])'),
                 re.compile(r'\bsed\s+-i\S*\s+(?:-e\s+)?(?:\'[^\']*\'|"[^"]*")\s+("[^"]+"|\'[^\']+\'|[^\s;&|)]+)')]
CD = re.compile(r'(?:^|&&\s*|;\s*|\n\s*)cd\s+("[^"]+"|\'[^\']+\'|[^\s;&|)]+)')


def _unq(p): return p[1:-1] if p[:1] in '"\'' and p[-1:] == p[:1] else p


HEREDOC = re.compile(r"<<-?\s*['\"]?(\w+)['\"]?([^\n]*)\n.*?\n\s*\1\b", re.S)
LONGQ = re.compile(r'"(?:[^"\\]|\\.){200,}"|\'[^\']{200,}\'|"[^"\n]*\n[^"]*"|\'[^\'\n]*\n[^\']*\'')


def shell_only(cmd):
    """The command without heredoc bodies and long or multi-line quoted text (mail bodies, scripts),
    so a `>` or `pb close` inside a message is not read as a shell write."""
    return LONGQ.sub('""', HEREDOC.sub(lambda m: '<<' + m.group(1) + m.group(2), cmd))


def sandbox_replay(argv):
    import sqlite3
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.realpath(__file__))))
    from magictodo import jobs as J, sandbox as S
    from magictodo.store import Store
    since = argv[argv.index('--since') + 1] if '--since' in argv else '2026-11-10'
    want = [a for a in argv if not a.startswith('--') and a != since]
    db = sqlite3.connect(os.path.expanduser('~/.local/share/magic-todo/todo.db'))
    live = [j for j in J.listing(Store()) if j['kind'] == 'managed' and (not want or j['name'] in want)]
    for job in live:
        tmp = f"/tmp/todo-job-{job['name']}-RUN"
        W = S.writable(job, tmp) + [S.expand(f) for f in S.extra_files(job)]
        RO = S.read_only_files(job)
        deny, allow = S.private(job)
        browser = S.browser(job)
        def under(p, roots): return any(p == r or p.startswith(r.rstrip('/') + '/') for r in roots)
        def full(p, cwd):
            p = _unq(p).replace('$HOME', HOME).replace('${HOME}', HOME).replace('$TMPDIR', tmp).replace('${TMPDIR}', tmp)
            if p.startswith('~'): p = HOME + p[1:]
            if '$' in p or '*' in p: return None
            p = os.path.normpath(os.path.join(cwd, p))
            try: return os.path.realpath(p) if not p.startswith(tmp) else p
            except OSError: return p
        def hidden(p): return p and under(p, deny) and not under(p, allow)
        def blocked_write(p):
            if not p or p.startswith(('/dev/', '/proc/')) or p == '/dev/null': return None
            if under(p, RO): return 'read-only file'
            if under(p, W): return None
            return 'tmp write' if p.startswith('/tmp/') else 'write'
        rows = db.execute("SELECT key, body FROM runs WHERE job=? AND started>=? ORDER BY started", (job['name'], since)).fetchall()
        hits = collections.defaultdict(list); nsess = 0; runs_hit = collections.Counter()
        for key, body in rows:
            sid = json.loads(body).get('session_id')
            if not sid: continue
            files = glob.glob(f'{ROOT}/*/{sid}.jsonl')
            if not files: continue
            nsess += 1
            files += glob.glob(f'{files[0][:-6]}/subagents/*.jsonl')
            cwd = job['cwd']; seen_here = set()
            def hit(kind, what):
                hits[kind].append((key[-25:], what[:150])); seen_here.add(kind)
            for f in files:
                for line in open(f, errors='replace'):
                    try: r = json.loads(line)
                    except ValueError: continue
                    msg = r.get('message') or {}
                    for c in (msg.get('content') if isinstance(msg, dict) and isinstance(msg.get('content'), list) else []):
                        if not isinstance(c, dict) or c.get('type') != 'tool_use': continue
                        n, i = c.get('name'), c.get('input') or {}
                        if n in ('Edit', 'Write', 'MultiEdit', 'NotebookEdit'):
                            p = full(i.get('file_path') or i.get('notebook_path') or '', cwd)
                            if (k := blocked_write(p)): hit(k, f'{n} {p}')
                        elif n in ('Read', 'Grep', 'Glob'):
                            p = full(i.get('file_path') or i.get('path') or cwd, cwd)
                            if hidden(p): hit('private read', f'{n} {p}')
                        elif n == 'WebFetch':
                            if (urlparse(i.get('url', '')).hostname or '') in S.LOCAL_HOSTS: hit('desktop net', f"WebFetch {i.get('url')}")
                        elif n == 'Bash':
                            raw = i.get('command', ''); cmd = shell_only(raw)
                            for m in CD.finditer(cmd):
                                if (p := full(m.group(1), cwd)): cwd = p
                            for m in PATH_RE.finditer(cmd):
                                p = full(m.group(1) or m.group(2) or m.group(3), cwd)
                                if hidden(p): hit('private read', cmd); break
                            if TODO.search(cmd): hit('todo db', cmd)
                            if (m := LOCAL_PORTS.search(cmd)) and not ('webdrive' in cmd and browser and ':9333' not in cmd): hit('desktop net', cmd)
                            if BUS.search(cmd): hit('unix socket/bus', cmd)
                            if not browser and re.search(r'\bwebdrive\b|chrome9333|cdp\b', cmd): hit('browser (not a browser job)', cmd)
                            if PB_WRITE.search(cmd) and '--help' not in cmd and not under(cwd, W) and ' -C ' not in cmd: hit('write', f'pb in {cwd}: {cmd}')
                            if SL_WRITE.search(cmd) and not under(cwd, W): hit('write', f'sl in {cwd}: {cmd}')
                            for rx in WRITE_TARGETS:
                                for m in rx.finditer(cmd):
                                    t = m.group(1)
                                    if t.startswith('&') or t in ('/dev/null', '/dev/stderr', '/dev/stdout'): continue
                                    if (k := blocked_write(full(t, cwd))): hit(k, cmd)
            for k in seen_here: runs_hit[k] += 1
        print(f"\n=== {job['name']}  uses={','.join(sorted(S.uses(job))) or '-'}  sandbox={S.mode(job)}  runs since {since}: {len(rows)}, transcripts {nsess}")
        print(f"  writable: {', '.join(sorted({w.replace(LIFE, 'life') for w in W}))}")
        if not hits: print('  would be refused: nothing'); continue
        for k, v in sorted(hits.items()):
            ex = list(dict.fromkeys(w for _, w in v))[:4]
            print(f"  {k}: {len(v)} calls in {runs_hit[k]} runs")
            for w in ex: print('     -', w.replace(LIFE, 'life').replace('\n', ' ')[:150])


if '--sandbox' in sys.argv:
    sandbox_replay(sys.argv[1:]); sys.exit(0)

tot = collections.Counter()
for name, (suf, rel) in PROJ.items():
    cwd = LIFE + '/' + rel
    ss = sorted((load(f, cwd) for f in sessions(suf)), key=lambda s: s['ts'] or '')
    ss = [s for s in ss if s['tools']]
    if not ss: continue
    seen = dict(reads=set(), writes=set(), doms=set(), rcpt=set())
    print(f"\n=== {name}: {len(ss)} sessions ({sum(s['headless'] for s in ss)} unattended), {ss[0]['ts'][:10]} .. {ss[-1]['ts'][:10]}")
    rows = []
    for k, s in enumerate(ss):
        rc = {a for t in s['sends'] for a in t if not a.startswith('you@')}
        new = dict(reads=s['reads'] - seen['reads'], writes=s['writes'] - seen['writes'],
                   doms=s['doms'] - seen['doms'], rcpt=rc - seen['rcpt'])
        rows.append((s, new))
        for key, val in (('reads', s['reads']), ('writes', s['writes']), ('doms', s['doms']), ('rcpt', rc)): seen[key] |= val
    half = rows[len(rows)//2:] if len(rows) >= 4 else rows[1:]
    def cnt(key): return sum(1 for s, n in half if n[key])
    print(f"  grants needed overall: read {len(seen['reads'])} outside folders, write {len(seen['writes'])}, {len(seen['doms'])} sites, {len(seen['rcpt'])} new-thread recipients")
    print(f"  later sessions ({len(half)}) that needed something NOT seen before: read {cnt('reads')}, write {cnt('writes')}, site {cnt('doms')}, recipient {cnt('rcpt')}")
    ua = [(s, n) for s, n in rows if s['headless']]
    if ua:
        print(f"  unattended only ({len(ua)}): new read {sum(1 for s,n in ua if n['reads'])}, new write {sum(1 for s,n in ua if n['writes'])}, new site {sum(1 for s,n in ua if n['doms'])}, new recipient {sum(1 for s,n in ua if n['rcpt'])}; sends {sum(len(s['sends']) for s,_ in ua)}, replies {sum(s['replies'] for s,_ in ua)}, max mail/session {max(len(s['sends'])+s['replies'] for s,_ in ua)}; sudo {sum(s['sudo'] for s,_ in ua)}, crontab edits {sum(s['crontab'] for s,_ in ua)}, used localhost {sum(s['local'] for s,_ in ua)}, denials {sum(s['denied'] for s,_ in ua)}")
    print("  read outside:", ', '.join(sorted(seen['reads'])) or '-')
    print("  wrote outside:", ', '.join(sorted(seen['writes'])) or '-')
    print("  sites:", ', '.join(sorted(seen['doms'])) or '-')
    print("  new-thread recipients:", len(seen['rcpt']), '| total sends', sum(len(s['sends']) for s in ss), '| replies', sum(s['replies'] for s in ss), '| sudo', sum(s['sudo'] for s in ss), '| crontab edits', sum(s['crontab'] for s in ss))
    q = collections.Counter(x for s in ss for x in s['searches'])
    print("  mail searches (top):", '; '.join(f"{k[:60]} x{v}" for k, v in q.most_common(6)) or '-')
