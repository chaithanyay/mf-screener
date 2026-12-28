# Indian mutual fund screener and Well and Bucket SWP strategy

A static website, rebuilt every Saturday morning (India time) by GitHub Actions:

- **Fund screener** (`index.html`): 11 categories of direct-plan funds, ranked by rolling returns against their benchmark,
  Sharpe ratio and a weighted score you can tune. Lumpsum CAGR and SIP XIRR tables for every fund.
- **Well and Bucket SWP strategy** (`swp.html`): a seven-bucket "well and bucket" withdrawal plan replayed over history since 2006,
  plus a forward test with bull, base and bear cases.
- **Methodology and sources** (`methodology.html`).

## How it updates

`.github/workflows/weekly.yml` runs `python build_site.py`, which

1. downloads the latest NAVs (AMFI via mfapi.in), expense ratios and AMFI average AUM, and finds newly launched funds (`engine/mf_engine.py`);
2. rebuilds the SWP data from the screener's benchmark series plus the stored pre-2013/2016 history (`swp/swp_build.py`);
3. writes the three pages to `site/`, which is deployed to GitHub Pages.

Run it now from the **Actions** tab: *Weekly update* → *Run workflow*.

Locally: `pip install pandas numpy`, then `python build_site.py` (or `--no-update` to re-render from the stored data).

## Not investment advice

Educational analysis only. The author is not a SEBI-registered investment adviser or research analyst. Past returns do not
guarantee future returns.
