"""MF screener update engine. Python standard library only (uses the Mac's built-in curl to download).

update(progress) downloads fresh NAVs from mfapi.in (free copy of AMFI data), adds newly launched funds,
extends the benchmarks to the last month-end, recomputes every metric and writes mf_data.json plus the
standalone dashboard HTML.
"""
import json, os, re, math, shutil, subprocess, time, datetime as dt, threading, urllib.request
from concurrent.futures import ThreadPoolExecutor

HERE = os.path.dirname(os.path.abspath(__file__))
CACHE = os.path.join(HERE, 'cache')
CFG_PATH = os.path.join(HERE, 'mf_config.json')
BENCH_PATH = os.path.join(HERE, 'mf_benchmarks.json')
DATA_PATH = os.path.join(HERE, 'mf_data.json')
KNOWN_PATH = os.path.join(HERE, 'known_schemes.json')
TEMPLATE = os.path.join(HERE, 'dashboard_template.html')
RF = 0.06
RFM = (1 + RF) ** (1 / 12) - 1
BEAT_START = 2018 * 12 + 11          # Dec 2018 (month index = year*12 + month-1)
API = 'https://api.mfapi.in/mf'

# ---------------------------------------------------------------- helpers
def ym(d): return d.year * 12 + d.month - 1
def ym_str(m): return f'{m // 12}-{m % 12 + 1:02d}'
def month_end(m):
    y, mo = m // 12, m % 12 + 1
    nxt = dt.date(y + (mo == 12), mo % 12 + 1, 1)
    return nxt - dt.timedelta(days=1)
def mean(x): return sum(x) / len(x)
def std(x):
    m = mean(x); return math.sqrt(sum((v - m) ** 2 for v in x) / (len(x) - 1))
def cov(x, y):
    mx, my = mean(x), mean(y); return sum((a - mx) * (b - my) for a, b in zip(x, y)) / (len(x) - 1)
def gm(x):
    p = 1.0
    for v in x: p *= 1 + v
    return p ** (1 / len(x)) - 1
def cagr(a, b, y): return (b / a) ** (1 / y) - 1

def uopen(path):
    return open(path, encoding='utf-8')

CURL = shutil.which('curl')

def curl(url, path, timeout=90):
    """Download url to path. Uses the system curl (macOS, Windows 10/11); falls back to Python's own downloader."""
    tmp = path + '.part'
    ok = False
    if CURL:
        r = subprocess.run([CURL, '-s', '-f', '-L', '--max-time', str(timeout), '-o', tmp, url])
        ok = r.returncode == 0
    else:
        try:
            req = urllib.request.Request(url, headers={'User-Agent': 'Mozilla/5.0 (MF screener)'})
            with urllib.request.urlopen(req, timeout=timeout) as resp, open(tmp, 'wb') as f:
                shutil.copyfileobj(resp, f)
            ok = True
        except Exception:
            ok = False
    if ok and os.path.exists(tmp) and os.path.getsize(tmp) > 50:
        os.replace(tmp, path); return True
    if os.path.exists(tmp): os.remove(tmp)
    return False

def fetch_nav(code, tries=3):
    path = os.path.join(CACHE, f'{code}.json')
    for i in range(tries):
        if curl(f'{API}/{code}', path):
            try:
                json.load(uopen(path)); return True
            except Exception:
                pass
        time.sleep(1.5 * (i + 1))        # back off: mfapi.in sometimes refuses bursts of requests
    return os.path.exists(path)          # fall back to the cached copy

def load_nav(code):
    j = json.load(uopen(os.path.join(CACHE, f'{code}.json')))
    pts = {}
    for x in j.get('data', []):
        try:
            v = float(x['nav'])
            if v > 0: pts[dt.datetime.strptime(x['date'], '%d-%m-%Y').date()] = v
        except Exception:
            pass
    daily = sorted(pts.items())
    # a one-day jump of 5x or more is a face-value change (e.g. HDFC Liquid went from Rs 10 to Rs 1,000 units on
    # 30 Aug 2015), not a return: scale the earlier NAVs so the series runs on smoothly
    for i in range(len(daily) - 1, 0, -1):
        r = daily[i][1] / daily[i - 1][1]
        if r >= 5 or r <= 0.2:
            daily[:i] = [(d, v * r) for d, v in daily[:i]]
    return daily, j.get('meta', {})

def monthly(daily):
    """last NAV of each calendar month -> {month_index: value}"""
    out = {}
    for d, v in daily: out[ym(d)] = v
    return out

def stitch(old, new):
    if not new: return old
    first = new[0][0]
    return [p for p in old if p[0] < first] + new

def tidy(n):
    n = re.split(r'\s*-\s*(Direct|Growth|Plan\b)|\s+Direct\b|\s+Growth\b', n, flags=re.I)[0].strip(' -')
    n = re.sub(r'\s*\(\s*(formerly|erstwhile)[^)]*\)?', '', n, flags=re.I).strip()
    keep = ('SBI', 'HDFC', 'ICICI', 'DSP', 'UTI', 'ITI', 'LIC', 'HSBC', 'PGIM', 'BNP', 'JM', 'MF', 'SL', 'ONE', 'NJ')
    n = re.sub(r'\b([A-Z]{3,})\b', lambda m: m.group(1) if m.group(1) in keep else m.group(1).title(), n)
    n = re.sub(r'\bOF\b', 'of', n).replace('Trustmf', 'TrustMF')
    return re.sub(r'\bfund$', 'Fund', n)

# ---------------------------------------------------------------- metrics
def window_returns(M, start, end):
    ms = [m for m in range(start, end + 1) if m in M]
    return {m: M[m] / M[m - 1] - 1 for m in ms if m - 1 in M and m - 1 >= start}

def rolls(M, B, start, end):
    out = []
    for s in sorted(k for k in B if k >= start):
        e = s + 36
        if e > end: break
        if s in M and e in M: out.append((cagr(M[s], M[e], 3), cagr(B[s], B[e], 3)))
    return out

def trailing3(M, B, end):
    t0 = end - 36
    r = window_returns(M, t0, end); b = window_returns(B, t0, end)
    j = sorted(set(r) & set(b))
    if len(j) < 36: return None
    r = [r[k] for k in j]; b = [b[k] for k in j]
    ex = [x - RFM for x in r]; bx = [x - RFM for x in b]
    beta = cov(r, b) / std(b) ** 2
    vol = std(r) * math.sqrt(12)
    return dict(vol3=vol * 100, sharpe3=mean(ex) * 12 / vol,
                alpha3=((1 + mean(ex) - beta * mean(bx)) ** 12 - 1) * 100)

def sharpe1(daily, end_date):
    t0 = end_date.replace(year=end_date.year - 1)
    if not daily or daily[0][0] > t0: return None
    v = [x for d, x in daily if t0 <= d <= end_date]
    r = [v[i] / v[i - 1] - 1 for i in range(1, len(v))]
    if len(r) < 150: return None
    return (mean(r) * 252 - RF) / (std(r) * math.sqrt(252))

def capture(M, B, start, end):
    r = window_returns(M, start, end); b = window_returns(B, start, end)
    j = sorted(set(r) & set(b))
    up = [k for k in j if b[k] > 0]; dn = [k for k in j if b[k] < 0]
    uc = gm([r[k] for k in up]) / gm([b[k] for k in up]) * 100
    dc = gm([r[k] for k in dn]) / gm([b[k] for k in dn]) * 100
    return uc, dc

def fund_row(name, daily, B, end, end_date):
    M = {k: v for k, v in monthly(daily).items() if k <= end}
    first = min(M); t0 = end - 120; s0 = max(t0, first)
    months = len([k for k in M if s0 <= k <= end]) - 1
    row = dict(fund=name, benchmark=False, launched=str(daily[0][0]), data_from=str(month_end(s0)),
               months=months, full=s0 == t0, vol3=None, uc=None, dc=None, ucdc=None, roll3=None, roll3_19=None,
               beat=None, beat_n=None, sharpe3=None, alpha3=None, sharpe1=None)
    if months >= 36:
        uc, dc = capture(M, B, s0, end)
        rr = rolls(M, B, s0, end); bb = rolls(M, B, max(BEAT_START, first), end)
        row.update(uc=round(uc, 1), dc=round(dc, 1), ucdc=round(uc / dc, 2),
                   roll3=round(mean([a for a, _ in rr]) * 100, 2) if rr else None,
                   roll3_19=round(mean([a for a, _ in bb]) * 100, 2) if bb else None,
                   beat=round(100 * mean([1.0 if a > b else 0.0 for a, b in bb])) if bb else None,
                   beat_n=len(bb))
        tr = trailing3(M, B, end)
        if tr: row.update(vol3=round(tr['vol3'], 2), sharpe3=round(tr['sharpe3'], 2), alpha3=round(tr['alpha3'], 2))
        s1 = sharpe1(daily, end_date)
        if s1 is not None: row['sharpe1'] = round(s1, 2)
    return row

def roll1(M, B, start, end):
    out = []
    for s in sorted(k for k in B if k >= start):
        e = s + 12
        if e > end: break
        if s in M and e in M: out.append((M[e] / M[s] - 1, B[e] / B[s] - 1))
    return out

def arb_row(name, daily, B, end, end_date, bench=False):
    """Arbitrage funds: compared with the liquid-fund yardstick. Up/down capture and alpha mean little here,
    so the screen uses worst month, excess return over the yardstick and the 1-yr rolling return."""
    M = {k: v for k, v in monthly(daily).items() if k <= end}
    first = min(M); t0 = end - 120; s0 = max(t0, first)
    months = len([k for k in M if s0 <= k <= end]) - 1
    row = dict(fund=name, benchmark=bench, launched='' if bench else str(daily[0][0]), data_from=str(month_end(s0)),
               months=months, full=s0 == t0, vol3=None, worst=None, excess3=None, roll1=None, roll1_19=None,
               beat=None, beat_n=None, sharpe3=None, sharpe1=None)
    if months >= 36:
        r = window_returns(M, s0, end)
        rr = roll1(M, B, s0, end); bb = roll1(M, B, max(BEAT_START, first), end)
        t = window_returns(M, end - 36, end); b = window_returns(B, end - 36, end); j = sorted(set(t) & set(b))
        vol = std([t[k] for k in j]) * math.sqrt(12)
        row.update(worst=round(min(r.values()) * 100, 2),
                   roll1=round(mean([a for a, _ in rr]) * 100, 2) if rr else None,
                   roll1_19=round(mean([a for a, _ in bb]) * 100, 2) if bb else None,
                   vol3=round(vol * 100, 2),
                   sharpe3=round((mean([t[k] for k in j]) - RFM) * 12 / vol, 2) if vol > 0 else None,
                   excess3=round(((1 + mean([t[k] - b[k] for k in j])) ** 12 - 1) * 100, 2))
        if not bench:
            row.update(beat=round(100 * mean([1.0 if a > c else 0.0 for a, c in bb])) if bb else None, beat_n=len(bb))
        s1 = sharpe1(daily, end_date)
        if s1 is not None: row['sharpe1'] = round(s1, 2)
    return row

def bench_row(name, B, bdaily, end, end_date):
    t0 = end - 120
    tr = trailing3(B, B, end); br = rolls(B, B, t0, end); b19 = rolls(B, B, BEAT_START, end)
    s1 = sharpe1(bdaily, end_date)
    return dict(fund=name, benchmark=True, launched='', data_from=str(month_end(t0)), months=120, full=True,
                vol3=round(tr['vol3'], 2), uc=100.0, dc=100.0, ucdc=1.0,
                roll3=round(mean([a for a, _ in br]) * 100, 2), roll3_19=round(mean([a for a, _ in b19]) * 100, 2),
                beat=None, beat_n=None, sharpe3=round(tr['sharpe3'], 2), alpha3=0.0,
                sharpe1=round(s1, 2) if s1 is not None else None)


# ---------------------------------------------------------------- point-to-point returns
PERIODS = (1, 3, 5, 10)
def xirr(flows):
    """flows: list of (date, amount); returns annual rate by bisection."""
    d0 = flows[0][0]
    def npv(r): return sum(a / (1 + r) ** ((d - d0).days / 365.25) for d, a in flows)
    lo, hi = -0.99, 5.0
    if npv(lo) * npv(hi) > 0: return None
    for _ in range(200):
        mid = (lo + hi) / 2
        if npv(lo) * npv(mid) <= 0: hi = mid
        else: lo = mid
    return (lo + hi) / 2

def nav_on_or_before(daily, d):
    lo, hi = 0, len(daily) - 1
    if daily[0][0] > d: return None
    while lo < hi:
        m = (lo + hi + 1) // 2
        if daily[m][0] <= d: lo = m
        else: hi = m - 1
    return daily[lo][1]

def first_in_month(daily, m):
    """first NAV on or after the 1st of month m (start-of-month SIP instalment)."""
    start = month_end(m - 1) + dt.timedelta(days=1)
    for d, v in daily[bisect_left_date(daily, start):]:
        if ym(d) == m: return d, v
        break
    return None

def bisect_left_date(daily, d):
    lo, hi = 0, len(daily)
    while lo < hi:
        mid = (lo + hi) // 2
        if daily[mid][0] < d: lo = mid + 1
        else: hi = mid
    return lo

def fund_returns(daily, end, end_date):
    out = {}
    v_end = nav_on_or_before(daily, end_date)
    for n in PERIODS:
        st = month_end(end - 12 * n)
        v0 = nav_on_or_before(daily, st)
        ok = v0 is not None and daily[0][0] <= st + dt.timedelta(days=5)
        out[f'l{n}'] = round(((v_end / v0) ** (1 / n) - 1) * 100, 2) if ok else None
        # SIP: one instalment at the first NAV of each of the last 12n months, valued at the last month-end
        inst = [first_in_month(daily, m) for m in range(end - 12 * n + 1, end + 1)]
        if all(inst) and inst[0][0] - month_end(end - 12 * n) <= dt.timedelta(days=7):
            units = sum(1 / v for _, v in inst)
            r = xirr([(d, -1.0) for d, _ in inst] + [(end_date, units * v_end)])
            out[f's{n}'] = round(r * 100, 2) if r is not None else None
        else:
            out[f's{n}'] = None
    return out

def bench_returns(B, end, end_date):
    """Benchmark is monthly: lumpsum from month-end values; SIP buys at the previous month-end value
    (the index level at the start of the month)."""
    out = {}
    for n in PERIODS:
        s = end - 12 * n
        out[f'l{n}'] = round(((B[end] / B[s]) ** (1 / n) - 1) * 100, 2) if s in B else None
        ms = list(range(s + 1, end + 1))
        if all(m - 1 in B for m in ms):
            units = sum(1 / B[m - 1] for m in ms)
            flows = [(month_end(m - 1) + dt.timedelta(days=1), -1.0) for m in ms] + [(end_date, units * B[end])]
            r = xirr(flows); out[f's{n}'] = round(r * 100, 2) if r is not None else None
        else:
            out[f's{n}'] = None
    return out

# ---------------------------------------------------------------- benchmarks
def addback_daily(daily, a):
    d0 = daily[0][0]
    return [(d, v * (1 + a) ** ((d - d0).days / 365.25)) for d, v in daily]

def mixed_daily(parts):
    """parts: list of (weight, daily list); daily rebalanced mix on common dates, start 100"""
    ds = [dict(d) for _, d in parts]
    dates = sorted(set.intersection(*[set(d) for d in ds]))
    out = []; v = 100.0
    for i, d in enumerate(dates):
        if i:
            p = dates[i - 1]; v *= 1 + sum(w * (D[d] / D[p] - 1) for (w, _), D in zip(parts, ds))
        out.append((d, v))
    return out

def avg_daily(codes, add=0.0):
    return mixed_daily([(1 / len(codes), addback_daily(load_nav(c)[0], add)) for c in codes])

def build_benchmark(spec, base, end, built=None):
    """base: {month_index: value} stored history; extend month by month from the proxy funds.
    built: {category: (monthly series, daily series)} of benchmarks already built this run (for composites)."""
    B = {int(k): v for k, v in base.items()}
    last = max(B)
    if spec['type'] == 'index':
        f, _ = load_nav(spec['fund']); fd = addback_daily(f, spec['add']); FM = monthly(fd)
        for m in range(last + 1, end + 1):
            if m in FM and m - 1 in FM: B[m] = B[m - 1] * FM[m] / FM[m - 1]
        daily = fd
    elif spec['type'] == 'fundavg':
        Ms = [monthly(addback_daily(load_nav(c)[0], spec.get('add', 0))) for c in spec['funds']]
        for m in range(last + 1, end + 1):
            if all(m in D and m - 1 in D for D in Ms):
                B[m] = B[m - 1] * (1 + mean([D[m] / D[m - 1] - 1 for D in Ms]))
        # liquid funds publish a NAV every calendar day; keep weekdays so the 1-yr Sharpe's 252-day scaling holds
        daily = [(d, v) for d, v in avg_daily(spec['funds'], spec.get('add', 0)) if d.weekday() < 5]
    elif spec['type'] == 'composite':
        # each part is another category's benchmark ("bench") or an equal mix of funds ("funds", + "add" a year);
        # a part whose funds have no data yet in a month uses its "fallback" funds that month
        comps = []
        for p in spec['parts']:
            if 'bench' in p: comps.append((p, [built[p['bench']][0]], None))
            else:
                Ms = [monthly(addback_daily(load_nav(c)[0], p.get('add', 0))) for c in p['funds']]
                fb = [monthly(addback_daily(load_nav(c)[0], p.get('fallback_add', 0))) for c in p.get('fallback', [])]
                comps.append((p, Ms, fb))
        def ret(Ms, m):
            if all(m in D and m - 1 in D for D in Ms): return mean([D[m] / D[m - 1] - 1 for D in Ms])
            return None
        for m in range(last + 1, end + 1):
            tot = 0.0; ok = True
            for p, Ms, fb in comps:
                r = ret(Ms, m)
                if r is None and fb: r = ret(fb, m)
                if r is None: ok = False; break
                tot += p['w'] * r
            if ok: B[m] = B[m - 1] * (1 + tot)
        parts = []
        for p in spec['parts']:
            if 'bench' in p: parts.append((p['w'], built[p['bench']][1]))
            else: parts.append((p['w'], avg_daily(p['funds'], p.get('add', 0))))
        daily = mixed_daily(parts)          # last-year Sharpe only needs the recent daily mix
    else:
        e, _ = load_nav(spec['eq_fund']); ed = addback_daily(e, spec['eq_add']); EM = monthly(ed)
        debts = [monthly(load_nav(c)[0]) for c in spec['debt_funds']]
        w = spec['w']
        for m in range(last + 1, end + 1):
            if m in EM and m - 1 in EM and all(m in D and m - 1 in D for D in debts):
                er = EM[m] / EM[m - 1] - 1
                dr = mean([D[m] / D[m - 1] - 1 for D in debts]) + spec.get('debt_add', 0) / 12
                B[m] = B[m - 1] * (1 + w * er + (1 - w) * dr)
        # daily hybrid series (rebalanced daily) for the 1-year Sharpe
        dd = [dict(load_nav(c)[0]) for c in spec['debt_funds']]
        dates = [d for d, _ in ed if all(d in D for D in dd)]
        E = dict(ed); daily = []; v = 100.0
        for i, d in enumerate(dates):
            if i:
                p = dates[i - 1]
                er = E[d] / E[p] - 1; dr = mean([D[d] / D[p] - 1 for D in dd])
                v *= 1 + w * er + (1 - w) * dr
            daily.append((d, v))
    return {k: v for k, v in B.items() if k <= end}, daily

def bench_codes(spec):
    t = spec['type']
    if t == 'index': return {spec['fund']}
    if t == 'fundavg': return set(spec['funds'])
    if t == 'composite':
        return {c for p in spec['parts'] for c in p.get('funds', []) + p.get('fallback', [])}
    return {spec['eq_fund'], *spec['debt_funds']}

# ---------------------------------------------------------------- expense ratio and AUM
TER_URL = 'https://raw.githubusercontent.com/captn3m0/india-mutual-fund-ter-tracker/main/data.csv'
AUM_URL = 'https://www.amfiindia.com/api/average-aum-schemewise?strType=Categorywise&fyId=1&periodId=1&MF_ID=0'
AUM_PERIODS_URL = 'https://www.amfiindia.com/api/average-aum-schemewise?fyId=1&strType=Categorywise&MF_ID=0'
TER_PATH = os.path.join(HERE, 'mf_ter_aum.json')     # last good expense-ratio and AUM figures

def name_key(n):
    n = n.lower().replace('&', ' and ')
    n = re.sub(r'\(.*?\)', ' ', n)
    n = re.sub(r'\b(formerly|erstwhile)\b.*$', ' ', n)
    n = re.sub(r'[^a-z0-9]+', ' ', n)
    n = re.sub(r'\b(the|fund|scheme|plan|direct|growth|option|mf|mutual)\b', ' ', n)
    return re.sub(r'\s+', ' ', n).strip()

def parse_ter(path):
    import csv
    out = {}
    with open(path, newline='', encoding='utf-8') as f:
        rd = csv.reader(f); head = next(rd)
        col = lambda p, w: [i for i, h in enumerate(head) if h.startswith(p) and w in h][0]
        di, ri = col('Direct Plan', 'Total TER'), col('Regular Plan', 'Total TER')
        bd = [i for i, h in enumerate(head) if h.startswith('Direct Plan') and ('Base' in h or 'BER' in h)]
        br = [i for i, h in enumerate(head) if h.startswith('Regular Plan') and ('Base' in h or 'BER' in h)]
        for row in rd:
            try:
                d = float(row[di]); r = float(row[ri])
                b = float(row[bd[0]]) if bd else None; b2 = float(row[br[0]]) if br else None
            except (ValueError, IndexError):
                continue
            out[name_key(row[1])] = [d, b] if d > 0 else [r, b2]      # ETFs list a single plan in either column
    return out

AUM_WORDS = re.compile(r'\b(direct|regular|growth|idcw|payout|reinvestment|reinvest|dividend|plan|option|monthly|quarterly|'
                       r'half yearly|halfyearly|annual|weekly|daily|bonus|income distribution cum capital withdrawal|of|fund|eco|institutional|retail)\b')
def aum_norm(n):
    n = re.sub(r'[^a-z0-9&]+', ' ', n.lower())
    return re.sub(r'\s+', ' ', AUM_WORDS.sub(' ', n)).strip()

def parse_aum(j):
    """AMFI scheme-wise average AUM (Rs lakh, one row per plan/option) -> {AMFI code: whole-scheme AUM in Rs crore}"""
    tot, key = {}, {}
    for d in j.get('data', []):
        for s in d.get('schemes', []):
            a = s.get('AverageAumForTheMonth') or {}
            v = float(a.get('ExcludingFundOfFundsDomesticButIncludingFundOfFundsOverseas') or 0) + float(a.get('FundOfFundsDomestic') or 0)
            k = (d.get('Mfname', ''), aum_norm(s.get('SchemeNAVName', '')))
            tot[k] = tot.get(k, 0) + v; key[str(s.get('AMFI_Code'))] = k
    return {c: round(tot[k] / 100, 1) for c, k in key.items()}

def refresh_ter_aum(log):
    """Download expense ratios (AMFI TER file, via a daily GitHub copy) and AMFI's latest quarterly average AUM.
    Keeps the last good figures if a download fails."""
    saved = json.load(uopen(TER_PATH)) if os.path.exists(TER_PATH) else {}
    p = os.path.join(CACHE, '_ter.csv')
    if curl(TER_URL, p, timeout=60):
        try:
            t = parse_ter(p)
            if len(t) > 500: saved['ter'] = t; saved['ter_date'] = str(dt.date.today())
        except Exception as e:
            log(f'Expense ratio file could not be read ({e}); using the last saved figures.')
    else:
        log('Could not download expense ratios; using the last saved figures.')
    p = os.path.join(CACHE, '_aum.json'); pp = os.path.join(CACHE, '_aum_periods.json')
    if curl(AUM_URL, p, timeout=120):
        try:
            a = parse_aum(json.load(uopen(p)))
            if len(a) > 1000:
                saved['aum'] = a
                if curl(AUM_PERIODS_URL, pp, timeout=60):
                    j = json.load(uopen(pp)); saved['aum_period'] = j['data']['periods'][0]['period']
        except Exception as e:
            log(f'AUM file could not be read ({e}); using the last saved figures.')
    else:
        log('Could not download AUM from AMFI; using the last saved figures.')
    json.dump(saved, open(TER_PATH, 'w'))
    return saved

def ter_for(name, ter, alias):
    """-> (total TER, base expense ratio) for the direct plan, or (None, None)"""
    v = ter.get(name_key(alias.get(name, name)))
    if v is None: return None, None
    return (v, None) if isinstance(v, (int, float)) else (v[0], v[1])

# ---------------------------------------------------------------- new-fund scan
def scan_new_funds(cfg, known, log):
    lst = os.path.join(CACHE, '_scheme_list.json')
    if not curl(API, lst, timeout=180):
        log('Could not download the scheme list; skipping the new-fund check.'); return []
    schemes = json.load(uopen(lst))
    excl = re.compile(cfg['exclude_regex'], re.I)
    todo = []
    plainword = re.compile(r'direct|regular|growth|idcw|dividend|bonus|payout', re.I)
    for s in schemes:
        c, n = str(s['schemeCode']), s['schemeName']
        if c in known or excl.search(n): continue
        plain = not plainword.search(n)          # some fund houses list every option under the bare scheme name
        if not plain and not (re.search(r'direct', n, re.I) and re.search(r'growth', n, re.I)): continue
        if any(re.search(cat['name_regex'], n, re.I) for cat in cfg['categories'].values()): todo.append(c)
    log(f'Checking {len(todo)} schemes not seen before...')
    added = []
    def look(c):
        if fetch_nav(c, tries=2):
            try:
                daily, meta = load_nav(c)
                active = bool(daily) and daily[-1][0] >= dt.date.today() - dt.timedelta(days=30)
                growth = not meta.get('isin_div_reinvestment')
                return c, meta.get('scheme_category') or '', (meta.get('scheme_name', '') if active else None), growth, (daily[-1][1] if daily else 0)
            except Exception:
                pass
        return c, None, '', False, 0
    found = {}
    with ThreadPoolExecutor(6) as ex:
        for c, catname, n, growth, last in ex.map(look, todo):
            if catname is None: continue
            known[c] = catname
            if n is None or not growth: continue        # closed/merged scheme or a dividend option: remember it, don't add it
            for key, cat in cfg['categories'].items():
                if re.search(cat['category_regex'], catname) and not re.search(cat.get('category_not', '^$'), catname) \
                        and c not in cat['codes'] and c not in cat['drop']:
                    # bare-named schemes list regular and direct growth separately: keep the higher NAV (direct)
                    k = (key, tidy(n)); prev = found.get(k)
                    if prev is None or last > prev[1]: found[k] = (c, last)
    for (key, name), (c, _) in found.items():
        cat = cfg['categories'][key]
        if name in cat['codes'].values(): continue
        cat['codes'][c] = name; added.append(f"{cat['label']}: {name}")
    return added

# ---------------------------------------------------------------- main update
STATE = dict(running=False, message='', done=0, total=0, error=None, finished_at=None)
LOCK = threading.Lock()

def update(scan=True, end_override=None):
    def log(msg):
        STATE['message'] = msg; print(msg, flush=True)
    with LOCK:
        STATE.update(running=True, error=None, done=0, total=0)
        try:
            os.makedirs(CACHE, exist_ok=True)
            cfg = json.load(uopen(CFG_PATH)); bases = json.load(uopen(BENCH_PATH))
            known = json.load(uopen(KNOWN_PATH)) if os.path.exists(KNOWN_PATH) else {}
            today = dt.date.today()
            end = end_override if end_override is not None else ym(today) - 1     # last complete month
            end_date = month_end(end)
            added = scan_new_funds(cfg, known, log) if scan else []
            json.dump(known, open(KNOWN_PATH, 'w'))
            codes = set()
            for cat in cfg['categories'].values():
                codes |= set(cat['codes']) | set(cat['stitch'])
                codes |= bench_codes(cat['bench'])
            codes = sorted(codes); STATE['total'] = len(codes)
            log(f'Downloading NAVs for {len(codes)} schemes...')
            failed = []
            def get(c):
                ok = fetch_nav(c)
                STATE['done'] += 1; STATE['message'] = f"Downloading NAVs: {STATE['done']} of {len(codes)}"
                return c, ok
            with ThreadPoolExecutor(6) as ex:
                for c, ok in ex.map(get, codes):
                    if not ok: failed.append(c)
            if failed:                        # second pass, one at a time, for anything the busy first pass missed
                log(f'Retrying {len(failed)} schemes...')
                time.sleep(5)
                failed = [c for c in failed if not fetch_nav(c, tries=3)]
            log('Downloading expense ratios and AUM...')
            ta = refresh_ter_aum(log); ter = ta.get('ter', {}); aum = ta.get('aum', {}); alias = cfg.get('ter_alias', {})
            log('Computing metrics...')
            out = {}; built = {}
            for key, cat in cfg['categories'].items():
                B, bdaily = build_benchmark(cat['bench'], bases[key], end, built); built[key] = (B, bdaily)
                if end not in B: raise RuntimeError(f"{cat['label']}: benchmark data does not reach {ym_str(end)} yet; try again in a few days.")
                arb = cat.get('mode') == 'arb'
                br = arb_row(cat['bench_name'], bdaily, B, end, end_date, bench=True) if arb else bench_row(cat['bench_name'], B, bdaily, end, end_date)
                if arb:
                    br.update(sharpe1=br.get('sharpe1'))
                    s1 = sharpe1(bdaily, end_date); br['sharpe1'] = round(s1, 2) if s1 is not None else None
                    # the yardstick's own rolling/worst-month figures come from its monthly series, not the daily mix
                    bm = {k: v for k, v in B.items()}
                    r = window_returns(bm, end - 120, end); rr = roll1(bm, bm, end - 120, end); bb = roll1(bm, bm, BEAT_START, end)
                    t = window_returns(bm, end - 36, end); vol = std(list(t.values())) * math.sqrt(12)
                    br.update(worst=round(min(r.values()) * 100, 2), roll1=round(mean([a for a, _ in rr]) * 100, 2),
                              roll1_19=round(mean([a for a, _ in bb]) * 100, 2), vol3=round(vol * 100, 2),
                              sharpe3=round((mean(list(t.values())) - RFM) * 12 / vol, 2), excess3=0.0, full=True, months=120)
                br.update(bench_returns(B, end, end_date)); rows = [br]
                for c, name in cat['codes'].items():
                    if c in cat['drop'] or not os.path.exists(os.path.join(CACHE, f'{c}.json')): continue
                    daily, meta = load_nav(c)
                    for old, new in cat['stitch'].items():
                        if new == c and os.path.exists(os.path.join(CACHE, f'{old}.json')): daily = stitch(load_nav(old)[0], daily)
                    if not daily or daily[-1][0] < end_date - dt.timedelta(days=10): continue     # closed / merged away
                    if daily[0][0] > end_date: continue
                    row = arb_row(name, daily, B, end, end_date) if arb else fund_row(name, daily, B, end, end_date)
                    row.update(fund_returns(daily, end, end_date))
                    row['ter'], row['ter_base'] = ter_for(name, ter, alias); row['aum'] = aum.get(c)
                    rows.append(row)
                out[key] = dict(label=cat['label'], noun=cat['noun'], group=cat.get('group', 'Other'), mode=cat.get('mode', 'equity'),
                                bench=cat['bench_label'], source=cat['source'], rows=rows)
            cfg_out = dict(cfg); json.dump(cfg_out, open(CFG_PATH, 'w'), indent=1)
            data = dict(end=str(end_date), generated=str(dt.datetime.now().replace(microsecond=0)),
                        added=added, failed=failed, cats=out, ter_date=ta.get('ter_date'), aum_period=ta.get('aum_period'))
            json.dump(data, open(DATA_PATH, 'w'))
            write_standalone(data, cfg.get('standalone_path'))
            msg = f'Updated to {end_date:%d %b %Y}.'
            if added: msg += f' New funds added: {", ".join(added)}.'
            if failed: msg += f' {len(failed)} schemes could not be downloaded; their last saved data was used.'
            log(msg); STATE['finished_at'] = str(dt.datetime.now().replace(microsecond=0))
        except Exception as e:
            STATE['error'] = str(e); log('Update failed: ' + str(e))
        finally:
            STATE['running'] = False

def render(data, live):
    t = open(TEMPLATE, encoding='utf-8').read()
    meta = dict(end=data['end'], generated=data['generated'], live=live, added=data.get('added', []),
                ter_date=data.get('ter_date'), aum_period=data.get('aum_period'))
    return t.replace('__DATA__', json.dumps(data['cats']).replace('<', '\\u003c')).replace('__META__', json.dumps(meta))

def write_standalone(data, rel):
    if not rel: return
    path = os.path.normpath(os.path.join(HERE, rel))
    os.makedirs(os.path.dirname(path), exist_ok=True)
    open(path, 'w', encoding='utf-8').write(render(data, False))
