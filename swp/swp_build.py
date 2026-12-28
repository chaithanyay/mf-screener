"""Builds the SWP dashboard's data (swp_data.json) from the screener's benchmark series.

Months before each screener series begins (2006 to 2013/2016) come from swp_pre_frozen.json: index price + dividend-yield
estimates (Zerodha Kite prices, NSE dividend yields), regular-plan gilt, arbitrage, short-term and liquid funds adjusted to
direct-plan costs, built once and kept as they are. Everything after that is the screener's own benchmark series, rebuilt
on every run, so the SWP history grows by a month each month without needing Kite.
"""
import json, os, sys, datetime as dt
import pandas as pd

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(HERE, '..', 'engine'))
import mf_engine as E

BUCKETS = ('EquitySavings', 'BAF', 'AggHybrid', 'Flexicap', 'Multicap', 'Midcap', 'Smallcap')
# CPI: RBI Handbook, yearly % change (CPI-IW to 2011-12, CPI Combined from 2012-13), keyed by the April that starts the year.
# 2025-26 is 2.0 and 2026-27 an assumed 4.0; any later year takes the latest rate until it is added here.
CPI_FY = {2006: 6.7, 2007: 6.2, 2008: 9.1, 2009: 12.4, 2010: 10.4, 2011: 8.4, 2012: 9.9, 2013: 9.4, 2014: 5.9, 2015: 4.9, 2016: 4.5,
          2017: 3.6, 2018: 3.4, 2019: 4.8, 2020: 6.2, 2021: 5.5, 2022: 6.7, 2023: 5.4, 2024: 4.6, 2025: 2.0, 2026: 4.0}


def me(daily):
    s = pd.Series({pd.Timestamp(d): v for d, v in daily}).sort_index()
    return s.resample('ME').last().dropna()


def build(out_path):
    cfg = json.load(open(E.CFG_PATH))
    bases = json.load(open(E.BENCH_PATH))
    data = json.load(open(E.DATA_PATH))
    end_d = dt.date.fromisoformat(data['end'])
    END = end_d.year * 12 + end_d.month - 1
    built = {}
    for key, c in cfg['categories'].items():
        built[key] = E.build_benchmark(c['bench'], bases[key], END, built)
    frozen = json.load(open(os.path.join(HERE, 'swp_pre_frozen.json')))
    idx = pd.date_range('2006-05-31', pd.Timestamp(end_d), freq='ME')
    R = {}
    for k in BUCKETS:
        B = built[k][0]
        s = pd.Series({pd.Timestamp(E.month_end(m)): v for m, v in sorted(B.items())}).pct_change().dropna()
        f = frozen[k]
        pre = pd.Series(f['r'], index=pd.to_datetime([m + '-01' for m in f['months']]) + pd.offsets.MonthEnd(0))
        r = pd.concat([pre[pre.index < s.index[0]], s]).reindex(idx)
        if r.isna().any():
            raise SystemExit(f'{k}: missing months {list(r[r.isna()].index.strftime("%Y-%m"))}')
        R[k] = r
    funds = {}
    for k in BUCKETS:
        c = cfg['categories'][k]
        live = {r['fund'] for r in data['cats'][k]['rows'] if not r['benchmark']}
        lst = []
        for code, name in c['codes'].items():
            if name not in live or code in c.get('drop', []):
                continue
            d, _ = E.load_nav(code)
            for old, new in c.get('stitch', {}).items():
                if new == code:
                    d = E.stitch(E.load_nav(old)[0], d)
            r = me(d).pct_change().reindex(idx)
            first = r.first_valid_index()
            if first is None:
                continue
            lst.append(dict(name=name, start=str(first.date())[:7], r=[None if pd.isna(x) else round(float(x), 6) for x in r]))
        funds[k] = sorted(lst, key=lambda x: x['name'])
    last_fy = max(CPI_FY)
    cpi = [round((1 + CPI_FY.get(d.year if d.month >= 4 else d.year - 1, CPI_FY[last_fy]) / 100) ** (1 / 12) - 1, 6) for d in idx]
    out = dict(months=[str(d.date())[:7] for d in idx], bench={k: [round(float(x), 6) for x in R[k]] for k in BUCKETS},
               bench_names={k: cfg['categories'][k]['bench_label'] for k in BUCKETS}, funds=funds, cpi=cpi,
               end=data['end'], end_label=end_d.strftime('%d %b %Y').lstrip('0'), made=dt.date.today().isoformat())
    json.dump(out, open(out_path, 'w'), separators=(',', ':'))
    return out


def render(data, out_html):
    t = open(os.path.join(HERE, 'swp_template.html'), encoding='utf-8').read()
    open(out_html, 'w', encoding='utf-8').write(t.replace('__DATA__', json.dumps(data, separators=(',', ':'))))


if __name__ == '__main__':
    d = build(os.path.join(HERE, 'swp_data.json'))
    print('SWP data:', d['months'][0], 'to', d['months'][-1], {k: len(v) for k, v in d['funds'].items()})
