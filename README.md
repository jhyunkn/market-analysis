# Market analysis

A market and single-stock analysis page: rule-based long-term and short-term ratings for about 260 US companies (about 315 symbols with funds and crypto), a strategy lab that tests published rules against simply holding the S&P 500, then what is moving the market, the macro backdrop, breadth and volatility, momentum and factors, and for any of about 315 US stocks and ETFs, its trend, likely price range, bottom zones and crash record. Open a stock directly with a link like `#NVDA`.

**Live page:** https://jhyunkn.github.io/market-analysis/

Analysis only, not investment advice. The page states where its own tests show no predictive edge.

## Sections (top to bottom)

- **Today in brief:** a bottom line and short plain lines (background ones folded) generated from the data on each refresh (a bottom line, what changed since the previous close, the latest move, market state, fear gauge, breadth, macro, history, rotation, leaders, the week ahead, the strategy lab, and TQQQ against its high, its 200-day average and the tested daily rule), each linking to its section.
- **Strategy lab:** seventeen published rules, including leveraged trend (Gayed and Bilello 2016, both on Faber's monthly signal and as published: a daily 200-day line, for 2x and 3x S&P funds and TQQQ), volatility-managed exposure (Moreira and Muir 2017), holding QQQ or TQQQ, and Laoer's TQQQ infinite buying method. Each is scored against holding SPY over its whole record, each half, since publication and (S&P-only rules) 1951-1992; daily rules also show how 150- and 250-day lines did. Leveraged funds are rebuilt daily from their index and checked against real UPRO and TQQQ. Cards show what each rule holds now and what decides its next switch; the table adds taxes and a live out-of-sample record.
- **TQQQ lab:** ways to own TQQQ (hold; daily 200-day and monthly 10-month trend; 9Sig and 50/50 quarterly rebalancing; volatility-managed; Laoer's method; and rebalancing combined with the 200-day exit), each scored on the real fund since February 2010 and on a record rebuilt from QQQ since 1999 (adds the dot-com bust and 2008), with returns in the four big falls and where each rule stands now. The pick rule (highest growth since 1999 among rules that beat holding QQQ in both halves) was fixed in advance; the hybrids were added after the first results and are labeled so.
- **Stock ratings:** the long-term list is the top third of stocks for earnings backed by cash (low accruals, Sloan 1996), the one rule of nine published ones that passed a pass bar fixed before testing (both halves ahead, t >= 3; +4.0 points a year over all rated stocks from 2010, t 3.5). Every stock is also screened for a long-term investor (8 business checks, no tested edge: sales growth, profits, margins, debt, gross profitability, PEG, estimates, analysts; 7 for financials and property trusts) and a short-term investor (6 checks: trend, momentum, strength vs SPY, estimate revisions, last earnings beat, no report in 10 days). Strong = every check passes. Cyclical companies are flagged. A weekly live log grades each Strong list against SPY after 1 and 3 months, and a point-in-time history test from SEC filings (`scripts/backtest_ratings.py`) measures the business checks since 2017. Rules applied the same way to every stock, not personal advice. On SEC filings since 2017, stocks passing the business checks did no better than the other rated stocks (`scripts/backtest_ratings.py`).
- **Looking ahead:** option-implied ranges and earnings moves, the 10-month trend rule, recession odds and GDPNow, with a live scorecard, plus a ten-year view from valuation (Shiller CAPE, walk-forward tested).
- **Century view:** the S&P 500 since 1871 after inflation with valuation, rates, inflation and credit stress; every bear market; the 7 past months most like today and what followed, graded walk-forward from 1950.

- **Since the close (strip at the top):** S&P 500, Nasdaq, Dow and Russell futures and after-hours or pre-market prices since the last official close, updated with each refresh. Every other section uses official closing prices.

Each comparison is one chart on one shared scale (ranked bars, a heatmap, multi-line charts, a 0–100 percentile chart); the underlying numbers sit under "Show the numbers".


- **What is moving the market:** written for anyone: a headline and four plain sentences (what happened, how people feel, where the money went, biggest winners and losers), a fear dial, a scoreboard of this week's moves for stocks, tech, chips, bond rates, oil, gold, bitcoin and the dollar (each labeled normal, bigger than usual or very unusual for that market), one chart of who went up and down (day, week or month), what it costs to borrow (Treasury rates and the 30-year mortgage, now vs a year ago), and the next big dates (Fed decision, major earnings, latest official releases). Expert detail (market monitor heatmap, fear by market, yield curve, all Fed and BEA releases) is folded underneath; then news, which stocks move with chips, rates or oil, and a compare chart.
- **Macro:** is the economy helping or hurting stocks? Verdict tiles (the economy, the cost of money, where the cycle is), a plain-language bottom line, and one scorecard of 23 FRED signals: latest reading, where it sits against its full history, which way it moved over 3 months, and whether it is good or bad for stocks (with the threshold behind each call). Then, for each condition, how much better or worse than a normal year the S&P's next 12 months were since 1950, and rate and inflation charts.
- **Today's market against history:** ten stress gauges (VIX, VIX term structure, S&P drawdown, past month, vs 200-day, Nasdaq and bitcoin drawdowns, credit spread, yield curve, 10-year yield), each ranked against its full history with what the S&P did over the next 3 and 12 months after similar readings; and a table of setups like today (VIX 30+, S&P 8–20% off its high, split by credit stress) with episode counts, medians, 1-in-10 outcomes and worst years.
- **Breadth (all S&P 500 stocks):** a takeaway, then how many of the ~500 stocks are in an uptrend, rose vs fell this week, hit new 52-week highs vs lows, and how the average stock (equal-weight) compares with the index; breadth history and breadth by sector. Then volatility, share of stocks above their 50- and 200-day averages over three years; VIX against 3-month VIX and realized volatility; earnings in the next four weeks; S&P bottom zones; sectors ranked by the past month; the week's biggest movers.
- **Momentum and factors:** every stock's past-year trend against this month's strength versus the S&P (Leader, Holding up, Turning up, Breaking down, Weak); which sectors beat the S&P in the 3 months after past sell-offs; a factor monitor (12-1 momentum, 1-month reversal, low volatility, nearness to the 52-week high, trend) rebalanced quarterly since 2018, with spread, hit rate and t-statistic. Factor spreads are not beta-adjusted.
- **Insiders and big money:** insider open-market buying and discretionary selling over 3 months (pre-planned 10b5-1 sales separate), net institutional buying last quarter from 13F filings, how many notable hedge funds added or cut each stock, and the most-shorted stocks. Per stock: insider trades, fund ownership and named fund moves, and a short-interest chart.
- **Where the checks line up now:** stocks ranked by how many checks agree, shown next to a walk-forward test of those checks (no separation so far), so the ranking reads as a description, not a forecast.
- **Stock analysis:** 1-day to 1-year returns; prices over 6 months, 1 year or 5 years (5 by default; weekly candles beyond 6 months) with the 50- and 200-day averages, S&P 500 falls of 10%+ shaded and the Fed funds rate and 10-year yield underneath; a five-year read of how the stock moved with the market, rates, the dollar and oil and in each S&P fall; then a twelve-month fan of likely (2 in 3) and possible (9 in 10) outcomes, the path if the S&P repeats past sell-offs, analyst targets and the trend-confirmation level; next earnings; what moved the stock (market, AI and chips, rates, oil, dollar, gold, bitcoin and a remainder; co-movement, not proof of cause).
- **Chart tools (on the bottom-map candle chart):** toggles for events (E earnings with EPS surprise, F Fed rate decisions including upcoming ones, I insider open-market buying, G gaps of 3% or more), trendlines (swing lows or highs at least 15 sessions apart with no break in between, marked broken once price is through them), Fibonacci retracements of the 6-month swing, and RSI (14). They never feed the action labels. Tested: price held the nearest Fibonacci level 23% of the times it reached it, the same as a random level.
- **Bottom map:** daily candles with volume, a one-year volume profile and scored bottom zones. Each zone clusters levels from separate kinds of evidence (swing lows and the 52-week low, heavy-volume prices, the 200-day, the stock's typical drop after past S&P sell-offs, macro base and stress cases scaled by five-year beta). Track record: main zones held 34% of the time when reached, against 33% for a random zone of the same width.
- **Crash replay:** next-year return and worst 3-month drop after each past S&P sell-off like today (VIX 30+, S&P 8–20% off its high), against SPY, from full price history.
- **Action board and All stocks:** every stock grouped by action state, and the 3-month likely range against the average analyst target with the full numbers table.
- **What this is based on:** each input and its weaknesses.

## Data sources

- Yahoo Finance: daily prices and OHLC, headlines, futures and extended-hours quotes. Nasdaq's price history is the backup for daily closes when Yahoo fails.
- Nasdaq company and analyst data: financial statements, earnings surprises, estimates and revisions, PEG (ratings).
- SEC EDGAR XBRL company facts: backup statements and the point-in-time ratings test. SEC requires a contact email; it is read from the `SEC_CONTACT` repository secret and never stored in the repo.
- FRED: macro series (public `fredgraph.csv`).
- Nasdaq public earnings calendar.
- Nasdaq company pages for insider trades (SEC Form 4), institutional holdings (SEC 13F) and short interest (FINRA).
- Nasdaq public analyst price targets, refreshed on every build by `scripts/refresh_analysts.py` into `config/analyst_targets.json`. Each stock has its own `as_of` date; one that stops refreshing keeps its last value and is marked stale (not scored) after 45 days.

The "Data sources and freshness" panel at the top of the page shows the age of each source.

## Files

- `index.html`: the whole page (no build step). Colors are CSS variables at the top; d3 7.9.0 loads from jsDelivr.
- `drivers.js`, `drivers.css`: the market drivers, news and macro sections.
- `scripts/refresh_analysts.py`: analyst consensus from Nasdaq; keeps the previous file if fewer than half the names return.
- `scripts/build_data.py`: stock datasets (`outlook_summary`, `outlook_cone`, `outlook_history`), `market.json` and `news.json`. Standard library only.
- `scripts/macro_regime.py`: `macro_regime.json`.
- `scripts/backtest_rsi.py`: tests the RSI signals drawn on the candle chart (crossing 30 or 70, bullish and bearish divergences) on daily and weekly bars since 2017, against the average stock over the same days, with a pass bar fixed in advance; `data/rsi_backtest.json`.
- `scripts/build_buyzone.py`: buy price vs time. For buy orders 3–20% below today's close, the chance each fills within 1 week to 6 months, the likeliest window, and the even-odds price per horizon; `data/buyzone.json`. The odds come from how far 300+ stocks fell within each window since 2018, measured in each stock's own volatility (75% last month, 25% last year), and are checked year by year on 2020 onward using only earlier data (published as `track_record`). 18 pattern and macro signals were tested as extra inputs and left out because none helped on unseen years. Each odds figure carries the range it landed in during 5 of 7 test years (`range`, `track_record.*.by_band`), and the long-run miss by type of stock is published (`by_kind`); correcting the odds by past misses (overall, by type, or per stock) made later years worse, so the odds are not adjusted. `validate_extra.check_buyzone` blocks odds that fall with time, deeper orders with better odds, a model that misses by 6+ points, broken ranges, or a typical single-year miss of 15+ points.
- `scripts/backtest_technicals.py`: the 14 textbook technical signals (MACD crosses, golden/death cross, crossing the 200-day, Bollinger bands, 52-week highs/lows, heavy-volume days, ADX trend starts), each tested since 2017 against the average stock over the next 1 and 3 months, grouped by month, with the same pass bar as the RSI test (both halves, t >= 2); plus each stock's readings today (RSI, MACD, bands, ADX, volume, 6-month support and resistance); `data/technicals.json`. None of the 14 passed; heavy-volume down days went the opposite way of the textbook.
- `scripts/build_street.py`: what the street says. Analyst consensus and its monthly trend (Nasdaq), and rating changes by named banks parsed from the news headlines (broker, action, ratings, target from/to, link). Full bank reports are paywalled and are not read or copied. Whether a rising Buy share helps is tested once 36+ months of history exist; until then it is shown, not counted; `data/street.json`.
- `scripts/build_sec_events.py`: recent SEC filing events per company from EDGAR's submissions API (8-K item numbers, late-filing notices, offerings, 13D stakes, amended reports) plus a check that the latest 10-Q/10-K is not past its deadline; red / watch / info levels, links to the filings, no filing text copied; needs SEC_CONTACT (cloud build only); `data/sec_events.json`.
- `scripts/build_deepdive.py`: the full check at the top of each stock: trend, business rating, buy price vs time, chart readings, analysts and banks, earnings, insiders and institutions, SEC filings, and macro (the backdrop plus how the last 3 months of S&P, 10-year yield, dollar and oil moves reached this stock through its own measured 5-year sensitivity, and how much of its move was the company itself). Each area is labelled tested edge / tested no edge / untested / event flag, and leans are shown as a tally, never a score; `data/deepdive.json`.
- `scripts/build_fundamentals.py`: business and valuation for each stock from SEC filings (weekly): quarterly revenue, margins, free cash flow, share count and net debt; P/E, EV/EBIT, EV/sales, free-cash-flow yield and P/B month by month since 2012 (point in time), against the stock's own history and its sector; a peer table; and a test of "cheap against its own history" as a signal (did not pass); `data/fund/`. `.github/workflows/fundamentals.yml` rebuilds it on demand; `sec-sample.yml` saves a few public SEC files for offline checks.
- `scripts/build_tqqq_entry.py`: the TQQQ price check: today's price, price zones from how far below its high TQQQ sat on each day since 2010, what followed similar days (since 2010 and rebuilt since 1999), and a test of saving cash for a dip against buying every month (rule fixed in advance; none passed); `data/tqqq_entry.json`.
- `scripts/build_tqqq_lab.py`: the TQQQ lab: hold, 200-day and 10-month trend, 9Sig and 50/50 rebalancing, volatility-managed and Laoer's method, plus two hybrids (rebalancing with the 200-day exit) added afterwards at the reader's request; scored on the real fund since 2010 and on a rebuilt record since 1999, with the pick rule fixed in advance; `data/tqqq_lab.json`.
- `scripts/build_stock_history.py`: five years of weekly candles per symbol in `data/history/<SYMBOL>.json` (loaded only when that stock is opened) and the shared macro backdrop in `data/history/macro.json`.
- `scripts/backtest_candidates.py`: a pre-registered search for a long-term rating with an edge: nine published rules, one pass bar (both halves ahead and t >= 3), point in time from SEC filings and prices since 2010, weekly; results in `data/candidates_backtest.json`.
- `scripts/record_states.py`: one snapshot per close of the page's key states (market state, fear level, breadth, trend-rule holdings, Strong lists) in `data/states_log.json`; Today in brief's "Changed" line compares the last two. `--backfill` rebuilds past closes from git history.
- `scripts/record_narrative.py`: appends each day's news-theme counts to `data/narrative.json` (not shown yet; builds a narrative timeline over time).
- `scripts/build_breadth.py`: `breadth.json` (S&P 500 breadth, sector breadth, equal-weight vs index, momentum counts, factor tests); members and sectors from Wikipedia into `config/sp500.json`, weekly.
- `scripts/build_live.py`: `live.json` (index futures and each stock's pre-market or after-hours price since the last official close).
- `scripts/build_cross_asset.py`: `cross_asset.json` (yield curve, fear gauges, FOMC calendar, official releases).
- `scripts/build_flows.py`: `flows.json` (insider trades, 13F ownership changes, notable funds, short interest), daily.
- `scripts/market_history.py`: `market_history.json` (gauges and setups against history).
- `scripts/build_valuation.py` (with `scripts/xls_lite.py`, a standard-library reader for Shiller's `.xls`): `valuation.json`, the ten-year view from CAPE, graded walk-forward.
- `scripts/build_cycles.py`: `cycles.json`, the century view (monthly since 1871, bear markets, analog months graded walk-forward).
- `scripts/build_drivers.py`: `drivers.json` (news ranking, drivers, macro table, what moved each stock).
- `scripts/validate_data.py`, `scripts/validate_drivers.py`: fail on stale, incomplete or inconsistent data. A failed drivers check keeps the previous file.
- `scripts/validate_extra.py`: checks the macro, market-history, flows, forward, strategies, ratings, valuation and century datasets (and the page's own stylesheet and data links); any that fail are restored to the last published version and flagged as a warning on the run.
- `scripts/refresh.sh [--publish]`: runs every builder and validator locally; `--publish` commits and pushes the data.
- `scripts/build_forward.py`, `scripts/build_strategies.py`: `forward.json` (looking ahead) and `strategies.json` (strategy lab, `decisions.ics`).
- `scripts/build_ratings.py`: `ratings.json` and `ratings_log.json`; `scripts/sec_facts.py` and `scripts/backtest_ratings.py`: SEC filings and the weekly history test (`ratings_backtest.json`).
- `scripts/health_check.py`: is every dataset on the latest NYSE session (holiday-aware); writes `health.json`.
- `scripts/page_test.mjs`: loads the live page in headless Chromium (desktop and phone width) and fails on errors, empty sections, sections that could not be drawn, bad values, overflow, or serious accessibility problems (axe-core, WCAG 2 AA).
- `.github/workflows/refresh-data.yml` and `live-quotes.yml`: the full build and the quote refresh. GitHub's own cron skips most runs, so three Claude cloud routines (weekdays 9:45 AM, 12:30 PM and 4:30 PM New York time) push a timestamp to `triggers/` to start them.
- `.github/workflows/health.yml`: after every build and twice a day, runs the health check and the page test and opens (or closes) one GitHub issue labelled `data-health`. Run it by hand with `drill: true` to test the alert.
- `config/leveraged.json`: each daily-reset leveraged fund's underlying (TQQQ on QQQ, UPRO on SPY, TECL on XLK, SOXL on SOXX), leverage, inception and assumed yearly fee drag. Their zones, confirmation levels and history paths are built on the underlying.
- `scripts/calibrate_bands.py`: reproducible test of the price bands (non-overlapping windows on a shared calendar, window-clustered bootstrap intervals, terminal coverage and intraperiod touches, high-volatility windows separately, leveraged and ordinary ETFs separately). Writes `data/calibration.json`.
- `config/universe.json`: the curated stocks for per-stock analysis, grouped by sector (edit names and groups here).
- `config/sp500.json`: S&P 500 members and sectors (refreshed weekly) for market-wide statistics.

## Quality bar

- Accessibility: WCAG 2 AA contrast in light and dark, landmarks, keyboard-reachable tables; checked by axe-core in the daily page test.
- Light and dark themes follow the system, with a switch in the header that is remembered per device.
- Phone layout: one-row section menu, sticky first column in wide tables, no sideways scrolling.
- Every dataset is validated before publishing; a failed one keeps its last good version, and a section that cannot draw shows a short note instead of a blank.
- Page test (daily, headless Chromium at 1280px and 390px): no errors while every button, fold and dropdown is used; no "undefined", unrounded numbers or "−0%"; no part that fails to draw; no sideways overflow on a phone.
- Dates are New York dates: builders that stamp "today" use America/New_York, since the evening refresh runs after midnight UTC. The "what moved" attribution must end on the latest close or validation fails.
- Reliability: each refresh step has a time limit; the analyst step works through the stalest names first within a 9-minute budget and stops early if Nasdaq is not answering, keeping earlier values.

## How errors are kept out

The Dec 13 2026 review found readings that were each computed correctly but told the reader something false (a Fed hike shown as "on hold", one analyst counted as a consensus, "near its high" for a stock 78% below it, a takeover stock analysed for trend). The rules that came out of it:

1. **Every bug found becomes a check that runs on every refresh.** Data-level contradictions go in `check_consistency` (`scripts/validate_extra.py`, blocks publishing), what a visitor reads goes in `scripts/page_test.mjs`, and the computation goes in `tests/test_regressions.py`. Each check is first run against the old, wrong data to prove it would have caught it.
2. **Check what the page says, not only the numbers.** A headline, label or verdict is tested against the figure it describes ("near its high" needs a drawdown under 15%; "yes" needs the cited rule to agree).
3. **Thin evidence is shown, never counted.** Fewer than 3 analysts, too few past episodes, or a target beyond a normal year is displayed as "not counted" and left out of scores, charts' rankings and scales.
4. **Dates travel with values.** A value that can change within the month (a policy rate) uses its latest reading and shows its date; a refresh more than a few days behind the prices is flagged.
5. **Detectors are backtested before use.** A new rule is run over every stock's full history first; the takeover check flagged 450 stocks in its first form and 21 after tightening, so it pairs the price pattern with a deal headline.
6. **Validation rules are revisited when the stock list changes.** A check written for large companies rejected real small ones after the Dec 3 expansion and froze valuations for a week.
7. **Each change is opened in a browser** at desktop and phone width, on the stock it was meant to fix, before publishing.

## Tests

```bash
python3 -m unittest discover -s tests -v      # corrected statistics on frozen fixtures (data to 2026-12-03); no network
npm ci && node scripts/page_test.mjs [url]     # the page in a browser (pinned versions in package-lock.json)
python3 scripts/validate_data.py --as-of 2026-12-04T01:00Z   # validators and health_check.py accept --as-of
```

Every refresh step runs through `scripts/run_step.py`, which records its last attempt and success in `data/build_status.json`; if a step fails while an older copy is still published, the health check reports it and the page shows a warning.

## Update the data

```bash
scripts/refresh.sh
```

Cached Yahoo responses live in `.cache/market-data`. To preview locally: `python3 -m http.server` in this folder, then open http://localhost:8000.

## Known limits

- Why the stock counts differ: the Stock board lists about 315 symbols (about 260 companies plus funds such as SPY and TQQQ, and crypto). Each other section covers only the companies its data reaches, so the counts there are lower: ratings, analyst targets and insider buying depend on Nasdaq's data; the long-term ranking and fundamentals need SEC filings, so funds, crypto and a few foreign or newly listed companies drop out. Breadth uses all ~500 S&P 500 members.
- Per-stock analysis covers about 315 names: about 205 large, well-known ones plus about 110 added later on request (marked `"research": false` in config/universe.json). The added names get the same analysis but are kept out of the pooled history tests (rating search, ratings and short-term backtests, RSI test, zone track and rule test), so those tests are not tilted toward hand-picked stocks; market-wide breadth, momentum counts and factor tests use all S&P 500 members. Both use today's members for history, so survivorship bias applies.
- Walk-forward tests of the bottom zones, the check ranking and the macro regimes show no reliable edge; the page presents them as description.
- Nasdaq's analyst counts are smaller than some other providers'; a few names have thin coverage.
- The short-term rating and the PEG, estimate and analyst checks have no free history, so only the live log tests them.
