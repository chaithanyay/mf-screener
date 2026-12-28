"""Weekly build of the website: update the screener's data, rebuild the SWP data, write the three pages into site/.

Run:  python build_site.py            (full update: downloads NAVs, expense ratios, AUM, finds new funds)
      python build_site.py --no-update (just re-render the pages from the data already in engine/)
"""
import json, os, sys, html, datetime as dt

ROOT = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.join(ROOT, 'engine'))
sys.path.insert(0, os.path.join(ROOT, 'swp'))
import mf_engine as E
import swp_build

SITE = os.path.join(ROOT, 'site')
REPO_URL = 'https://github.com/chaithanyay/mf-screener'

NAV = """<nav class="sitenav" aria-label="Site">
<style>
.sitenav{display:flex;flex-wrap:wrap;align-items:center;gap:6px 18px;padding:10px 22px;background:#F3EFFA;border-bottom:1px solid #E4DDF0;font:14px/1.4 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
.sitenav b{color:#3D3550;margin-right:6px}.sitenav a{color:#5B4E7A;text-decoration:none;padding:4px 10px;border-radius:999px}
.sitenav a:hover{background:#E8E1F5}.sitenav a[aria-current=page]{background:#5B4E7A;color:#fff}
.sitefoot{max-width:1200px;margin:10px auto 30px;padding:0 22px;color:#6E6684;font:12.5px/1.5 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}
.sitefoot a{color:#5B4E7A}
</style>
<b>MF analysis</b>
<a href="./"__A1__>Mutual Fund Screener</a><a href="swp.html"__A2__>Well and Bucket SWP strategy</a><a href="methodology.html"__A3__>Methodology &amp; sources</a>
</nav>"""

FOOT = """<footer class="sitefoot">Educational analysis, not investment advice or a recommendation to buy or sell any fund. The author is not a
SEBI-registered investment adviser or research analyst. Past returns do not guarantee future returns; read each scheme's documents and consult a
registered adviser before investing. Data: AMFI via mfapi.in, fund-house expense-ratio filings, AMFI average AUM. Updated every Saturday;
last run __BUILT__. <a href="methodology.html">Methodology &amp; sources</a> · <a href="__REPO__">Code and data</a></footer>"""


def chrome(page_html, which, built):
    nav = NAV
    for i in (1, 2, 3):
        nav = nav.replace(f'__A{i}__', ' aria-current="page"' if i == which else '')
    foot = FOOT.replace('__BUILT__', built).replace('__REPO__', REPO_URL)
    page_html = page_html.replace('<body>', '<body>' + nav, 1)
    return page_html.replace('</body>', foot + '</body>', 1)


def screener_page(data, built):
    t = open(E.TEMPLATE, encoding='utf-8').read()
    meta = dict(end=data['end'], generated=data['generated'], live=False, site=True, built=built, added=data.get('added', []),
                ter_date=data.get('ter_date'), aum_period=data.get('aum_period'))
    t = t.replace('__DATA__', json.dumps(data['cats']).replace('<', '\\u003c')).replace('__META__', json.dumps(meta))
    t = t.replace('<title>', '<meta name="description" content="Indian mutual fund screener: rolling returns, Sharpe ratios and scores for 11 categories, updated weekly.">\n<title>', 1)
    return chrome(t, 1, built)


def swp_page(swp_data, built):
    t = open(os.path.join(ROOT, 'swp', 'swp_template.html'), encoding='utf-8').read()
    t = t.replace('__DATA__', json.dumps(swp_data, separators=(',', ':')).replace('<', '\\u003c'))
    return chrome(t, 2, built)


def methodology_page(data, built):
    cfg = json.load(open(E.CFG_PATH))['categories']
    rows = []
    for k, c in cfg.items():
        n = len([r for r in data['cats'][k]['rows'] if not r['benchmark']]) if k in data['cats'] else 0
        rows.append(f"<tr><td><b>{html.escape(c['label'])}</b><div class='m'>{n} funds</div></td><td>{html.escape(c['bench_label'])}</td>"
                    f"<td class='src'>{c['source']}</td></tr>")   # source text is our own config, already HTML
    end = dt.date.fromisoformat(data['end']).strftime('%d %b %Y').lstrip('0')
    body = f"""<!DOCTYPE html><html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>Methodology and sources · MF analysis</title>
<style>
body{{margin:0;background:#FBFAFD;color:#2E2A3A;font:15px/1.6 -apple-system,BlinkMacSystemFont,"Segoe UI",Roboto,sans-serif}}
.wrap{{max-width:1000px;margin:0 auto;padding:26px 22px 20px}}
h1{{font-size:28px;margin:0 0 6px}}h2{{font-size:19px;margin:30px 0 8px}}
.lede{{color:#6E6684;margin:0 0 10px}}.card{{background:#fff;border:1px solid #E4DDF0;border-radius:14px;padding:16px 20px;margin:12px 0}}
ul{{padding-left:1.2em}}li{{margin:5px 0}}
table{{border-collapse:collapse;width:100%;font-size:13.5px}}th,td{{text-align:left;vertical-align:top;padding:9px 10px;border-bottom:1px solid #EEE9F6}}
th{{font-size:12.5px;color:#6E6684;font-weight:600}}td.src{{color:#4B4560}}.m{{color:#8A83A0;font-size:12px}}
.scroll{{overflow-x:auto}}code{{background:#F3EFFA;padding:1px 5px;border-radius:5px}}
.warn{{background:#FFF6EC;border-color:#F3DCC0}}
</style></head><body>
<div class="wrap">
<h1>Methodology and sources</h1>
<p class="lede">How the fund screener and the Well and Bucket SWP strategy page are built, where every number comes from, and what they can and can't tell you.
Data currently runs to {end}; the site rebuilds itself every Saturday morning (India time).</p>

<div class="card warn"><b>Not investment advice.</b> This is an educational analysis tool. It ranks funds by past measures that you can
adjust; it does not recommend buying or selling any fund, and its author is not a SEBI-registered investment adviser or research analyst.
Past returns do not guarantee future returns. Read each scheme's documents and consult a registered adviser before investing.</div>

<h2>Where the data comes from</h2>
<div class="card"><ul>
<li><b>Fund NAVs</b>: AMFI's daily NAVs for every direct-plan growth option, through <a href="https://www.mfapi.in/">mfapi.in</a>. The scheme list and AMFI category are used to find newly launched funds automatically.</li>
<li><b>Expense ratios</b>: fund houses' total expense ratio filings, collected by the open <a href="https://github.com/captn3m0/india-mutual-fund-ter-tracker">india-mutual-fund-ter-tracker</a>. Since SEBI's 2026 format the total ratio includes brokerage, transaction costs and statutory levies; the base ratio is shown alongside.</li>
<li><b>Fund size (AUM)</b>: AMFI's quarterly scheme-wise average AUM. If AMFI's site refuses the weekly download, the last good figures are kept and their quarter is shown.</li>
<li><b>Benchmarks, recent years</b>: NAVs of index funds tracking each index (for example UTI Nifty 50, Axis Nifty 100, Motilal Oswal Midcap 150, Smallcap 250 and Nifty 500, HDFC NIFTY500 Multicap 50:25:25), plus a small yearly add-back for each index fund's costs; hybrid and multi-asset yardsticks mix these with gilt, arbitrage, short-duration and liquid funds, gold and silver ETFs (see the table below).</li>
<li><b>Benchmarks, earlier years</b>: daily index prices from Zerodha Kite with NSE's published dividend yields (from niftyindices.com) to estimate total-return indices, built once and stored.</li>
<li><b>Inflation (SWP page)</b>: RBI Handbook yearly CPI (CPI for industrial workers to 2011-12, all-India CPI combined after), spread evenly over each April–March year.</li>
<li><b>Checks only</b>: official index returns from NSE factsheets and fund factsheets were used to test the rebuilt benchmarks; they are not shown on the site.</li>
</ul></div>

<h2>How the screener works</h2>
<div class="card"><ul>
<li><b>Rolling periods.</b> Returns are measured over every 3-year period (1-year for arbitrage funds) starting at each month-end from 31 Dec 2018, so one lucky start date can't flatter a fund. Younger funds count fewer periods; the fine-tune panel can require 3+ years, 5+ years or the full record.</li>
<li><b>Step 1, consistency.</b> Keep funds that beat their benchmark in at least the chosen share of those periods.</li>
<li><b>Step 2, risk-adjusted return.</b> Keep the top N by Sharpe ratio: 3-year (last 36 monthly returns, default) or 1-year (daily returns). Both use a 6% risk-free rate.</li>
<li><b>Step 3, score.</b> Each shortlisted fund gets 0–100 points on each measure (best = 100, worst = 0; lowest volatility = 100), and a weighted score. Presets: Balanced 25/25/25/25, Higher returns 15/20/30/35, Smaller falls 30/30/20/20, Low volatility 50/25/10/15.</li>
<li><b>Windows.</b> Volatility, Sharpe 3Y and alpha use the last 3 years; up/down capture and the 10-year rolling return use the last 10 years (or since launch for younger funds, which are tagged).</li>
<li><b>Returns tables.</b> Lumpsum CAGR and SIP XIRR over 1, 3, 5 and 10 years for every fund, to the last month-end.</li>
<li><b>Merged and renamed schemes</b> are joined to their predecessors where the record continues (listed under each category's sources); schemes that stopped publishing NAVs are left out. One-day NAV jumps of 5× or more (unit splits, face-value changes) are treated as splits, not returns.</li>
</ul></div>

<h2>Benchmarks and sources by category</h2>
<div class="card scroll"><table><thead><tr><th>Category</th><th>Benchmark</th><th>How it is built, and fund-level notes</th></tr></thead>
<tbody>{''.join(rows)}</tbody></table></div>

<h2>The Well and Bucket SWP strategy</h2>
<div class="card"><ul>
<li>Seven buckets (equity savings, balanced advantage, aggressive hybrid, flexi, multi, mid and small cap) are spent one after another; each grows at its category benchmark (or a fund you pick), monthly from May 2006.</li>
<li><b>Backtest</b> replays history from any start month; <b>forward test</b> builds 1,000 futures from random 12-month blocks of that history, nudged to your expected returns, and shows the middle one. Bull and bear cases add or take away a yearly shift.</li>
<li>Tax follows equity-fund rules (20% within 12 months, 12.5% above ₹1.25 lakh of gains a year after), with average cost per bucket. Full notes are at the foot of that page.</li>
</ul></div>

<h2>Limits worth knowing</h2>
<div class="card"><ul>
<li>Everything is past performance. Fund managers, mandates and fund sizes change.</li>
<li>Returns, Sharpe ratios and scores use month-end data, so they move once a month; expense ratios and fund sizes can change any week.</li>
<li>Benchmarks before index funds existed are estimates, accurate to within a few tenths of a percent a year where they could be checked.</li>
<li>Results are before tax and exit loads, except the SWP page, which models tax.</li>
</ul></div>

<p class="lede">Code and data: <a href="{REPO_URL}">{REPO_URL}</a></p>
</div></body></html>"""
    return chrome(body, 3, built)


def main():
    built = dt.datetime.now(dt.timezone(dt.timedelta(hours=5, minutes=30))).strftime('%d %b %Y, %H:%M IST').lstrip('0')
    if '--no-update' not in sys.argv:
        E.update(scan=True)
        if E.STATE.get('error'):
            raise SystemExit('Screener update failed: ' + E.STATE['error'])
    data = json.load(open(E.DATA_PATH))
    swp_data = swp_build.build(os.path.join(ROOT, 'swp', 'swp_data.json'))
    os.makedirs(SITE, exist_ok=True)
    open(os.path.join(SITE, 'index.html'), 'w', encoding='utf-8').write(screener_page(data, built))
    open(os.path.join(SITE, 'swp.html'), 'w', encoding='utf-8').write(swp_page(swp_data, built))
    open(os.path.join(SITE, 'methodology.html'), 'w', encoding='utf-8').write(methodology_page(data, built))
    open(os.path.join(SITE, '.nojekyll'), 'w').write('')
    print('Site built:', built, '| screener data to', data['end'], '| SWP data to', swp_data['months'][-1])


if __name__ == '__main__':
    main()
