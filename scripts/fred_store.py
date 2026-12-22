"""One place every builder gets FRED series from, so a FRED outage never empties a dataset.

Order: (1) a copy fetched in the last few hours; (2) FRED itself, through its API when FRED_API_KEY is set (the API answers
GitHub's servers; the fredgraph CSV stopped answering them in December 2026), else the CSV; (3) the sources FRED republishes,
merged onto the last good copy: the US Treasury's daily rate files, the New York Fed's fed funds rate, BLS (CPI, jobs)
and the University of Michigan (sentiment); the Chicago Fed's own NFCI file stopped in April 2026, so NFCI needs FRED; for credit spreads, an estimate from
bond-fund prices, labelled as such; (4) the last good copy as is.
The last good copy lives in .cache/fred (kept between workflow runs by actions/cache) and, the first time, in the
committed seed config/fred_seed/<ID>.json.gz. Every lookup is noted in data/rates_status.json (last date, source) so the
page can say which inputs are behind.
"""
from __future__ import annotations

import csv
import datetime as dt
import gzip
import io
import json
import os
import threading
import time
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STORE = ROOT / ".cache" / "fred"
SEED = ROOT / "config" / "fred_seed"
STATUS = ROOT / "data" / "rates_status.json"
FRESH_HOURS = 4
TREASURY = "https://home.treasury.gov/resource-center/data-chart-center/interest-rates/daily-treasury-rates.csv/{y}/all?type={t}&field_tdr_date_value={y}&page&_format=csv"

# FRED id -> (Treasury file, column). These are the same numbers: FRED republishes Treasury's daily curve.
PAR = {"DGS1MO": "1 Mo", "DGS3MO": "3 Mo", "DGS6MO": "6 Mo", "DGS1": "1 Yr", "DGS2": "2 Yr", "DGS3": "3 Yr", "DGS5": "5 Yr",
       "DGS7": "7 Yr", "DGS10": "10 Yr", "DGS20": "20 Yr", "DGS30": "30 Yr"}
REAL = {"DFII5": "5 YR", "DFII10": "10 YR"}
SPREADS = {"T10Y3M": ("DGS10", "DGS3MO"), "T10Y2Y": ("DGS10", "DGS2"), "T5YIE": ("DGS5", "DFII5"), "T10YIE": ("DGS10", "DFII10")}
MONTHLY_BILL = "TB3MS"  # monthly average of the 3-month bill (discount basis); Treasury's 13-week bank-discount rate
NYFED = {"DFF": "effr"}  # the effective fed funds rate, published by the New York Fed (FRED's own source)
BACKUP = set(PAR) | set(REAL) | set(SPREADS) | {MONTHLY_BILL} | set(NYFED)


def _load(series: str) -> tuple[dict[str, float], float, str]:
    """Last good copy: (values, fetched-at epoch, source)."""
    p = STORE / f"{series}.json"
    if p.exists():
        try:
            d = json.loads(p.read_text(encoding="utf-8"))
            return d["values"], d.get("at", 0.0), d.get("source", "FRED")
        except (ValueError, KeyError):
            pass
    s = SEED / f"{series}.json.gz"
    if s.exists():
        return json.loads(gzip.decompress(s.read_bytes())), 0.0, "seed"
    return {}, 0.0, "none"


def _save(series: str, values: dict[str, float], source: str) -> None:
    STORE.mkdir(parents=True, exist_ok=True)
    tmp = STORE / f"{series}.json.tmp"
    tmp.write_text(json.dumps({"at": time.time(), "source": source, "values": values}, separators=(",", ":")), encoding="utf-8")
    os.replace(tmp, STORE / f"{series}.json")


def _get(url: str, timeout: int = 20, tries: int = 2) -> str | None:
    for attempt in range(tries):
        try:
            with urllib.request.urlopen(urllib.request.Request(url, headers={"User-Agent": "market-analysis-refresh"}), timeout=timeout) as r:
                return r.read().decode()
        except Exception as exc:  # noqa: BLE001
            err = exc
            if attempt < tries - 1:
                time.sleep(2)
    print(f"  {url.split('?')[0]} unavailable: {err}")
    return None


DOWN = STORE / "_fred_down"  # once FRED fails, skip it for 30 minutes (all steps of this run) instead of waiting on every series
DOWN_MINUTES = 30


def _fred_api(series: str) -> dict[str, float] | None:
    """FRED's official API (api.stlouisfed.org). It answers GitHub's servers when the fredgraph CSV does not; it needs a
    free key in the FRED_API_KEY environment variable (a repository secret)."""
    key = os.environ.get("FRED_API_KEY", "").strip()
    if not key:
        return None
    text = _get(f"https://api.stlouisfed.org/fred/series/observations?series_id={series}&api_key={key}&file_type=json", timeout=20)
    try:
        obs = json.loads(text)["observations"] if text else []
    except (ValueError, KeyError):
        return None
    out = {}
    for o in obs:
        try:
            out[o["date"]] = float(o["value"])
        except (KeyError, ValueError):
            continue
    return out or None


def _fred(series: str) -> dict[str, float] | None:
    via_api = _fred_api(series)
    if via_api:
        return via_api
    if DOWN.exists() and time.time() - DOWN.stat().st_mtime < DOWN_MINUTES * 60:
        return None
    text = _get(f"https://fred.stlouisfed.org/graph/fredgraph.csv?id={series}", timeout=15)
    if not text:
        STORE.mkdir(parents=True, exist_ok=True)
        DOWN.write_text(str(time.time()))
        return None
    DOWN.unlink(missing_ok=True)
    out = {}
    for line in text.splitlines()[1:]:
        d, _, v = line.partition(",")
        if v not in (".", ""):
            try:
                out[d] = float(v)
            except ValueError:
                continue
    return out or None


_TREAS: dict[tuple[str, int], list[dict]] = {}
_LOCK = threading.Lock()


def _treasury(kind: str, year: int) -> list[dict]:
    if (kind, year) not in _TREAS:
        text = _get(TREASURY.format(y=year, t=kind))
        _TREAS[(kind, year)] = list(csv.DictReader(io.StringIO(text))) if text else []
    return _TREAS[(kind, year)]


def _iso(us_date: str) -> str:
    m, d, y = us_date.split("/")
    return f"{y}-{int(m):02d}-{int(d):02d}"


def _treasury_daily(series: str, since: str) -> dict[str, float]:
    if series in SPREADS:
        a, b = (_treasury_daily(x, since) for x in SPREADS[series])
        return {d: round(a[d] - b[d], 2) for d in a if d in b}
    kind, col = ("daily_treasury_yield_curve", PAR[series]) if series in PAR else ("daily_treasury_real_yield_curve", REAL[series])
    out = {}
    for y in range(int(since[:4]), dt.date.today().year + 1):
        for row in _treasury(kind, y):
            v = (row.get(col) or "").strip()
            if v:
                out[_iso(row["Date"])] = float(v)
    return {d: v for d, v in out.items() if d >= since}


def _nyfed(series: str, since: str) -> dict[str, float]:
    text = _get(f"https://markets.newyorkfed.org/api/rates/unsecured/{NYFED[series]}/search.json?startDate={since}&endDate={dt.date.today().isoformat()}")
    rows = json.loads(text).get("refRates", []) if text else []
    return {r["effectiveDate"]: float(r["percentRate"]) for r in rows if r.get("percentRate") is not None}


def _treasury_monthly_bill(since: str) -> dict[str, float]:
    by_month: dict[str, list[float]] = {}
    for y in range(int(since[:4]), dt.date.today().year + 1):
        for row in _treasury("daily_treasury_bill_rates", y):
            v = (row.get("13 WEEKS BANK DISCOUNT") or "").strip()
            if v:
                by_month.setdefault(_iso(row["Date"])[:7], []).append(float(v))
    return {f"{m}-01": round(sum(v) / len(v), 2) for m, v in by_month.items() if f"{m}-01" >= since}


# Monthly and weekly series that their publishers post as plain files or a keyless API. FRED republishes the same numbers.
BLS = {"CPIAUCSL": "CUSR0000SA0", "CPILFESL": "CUSR0000SA0L1E", "UNRATE": "LNS14000000", "PAYEMS": "CES0000000001"}
_BLS: dict[str, dict[str, float]] = {}


def _bls(series: str, since: str) -> dict[str, float]:
    """All four BLS series in one request (unregistered use allows 25 requests a day; the 4-hour store keeps us far below)."""
    with _LOCK:
        if not _BLS:
            body = json.dumps({"seriesid": list(BLS.values()), "startyear": str(max(int(since[:4]), dt.date.today().year - 9)), "endyear": str(dt.date.today().year)}).encode()
            try:
                req = urllib.request.Request("https://api.bls.gov/publicAPI/v2/timeseries/data/", data=body, headers={"Content-Type": "application/json", "User-Agent": "market-analysis-refresh"})
                with urllib.request.urlopen(req, timeout=30) as r:
                    res = json.load(r)
                for sr in (res.get("Results") or {}).get("series") or []:
                    _BLS[sr["seriesID"]] = {f"{d['year']}-{d['period'][1:]}-01": float(d["value"]) for d in sr.get("data") or []
                                            if d.get("period", "").startswith("M") and d["period"] != "M13" and d.get("value") not in (None, "-", "")}
            except Exception as exc:  # noqa: BLE001
                print(f"  BLS unavailable: {exc}")
                _BLS["_failed"] = {}
    return {d: v for d, v in _BLS.get(BLS[series], {}).items() if d >= since}


MONTHS = {m: i for i, m in enumerate(["January", "February", "March", "April", "May", "June", "July", "August", "September", "October", "November", "December"], 1)}


def _umich(since: str) -> dict[str, float]:
    text = _get("https://www.sca.isr.umich.edu/files/tbmics.csv")
    out = {}
    for row in csv.DictReader(io.StringIO(text or "")):
        try:
            d = f"{int(row['YYYY'])}-{MONTHS[row['Month'].strip()]:02d}-01"
            if d >= since:
                out[d] = float(row["ICS_ALL"])
        except (KeyError, ValueError):
            continue
    return out


DIRECT = {**{k: ("BLS", lambda s, since: _bls(s, since)) for k in BLS},
          "UMCSENT": ("University of Michigan", lambda s, since: _umich(since))}


# Credit spreads exist only on FRED (ICE and Moody's license them there). When the official figure is old, it is carried
# forward from bond-fund prices, clearly labelled as an estimate and never saved over the official copy: a fund's total
# return over Treasuries of the same duration (IEF, about 7.2 years) is its spread carry minus duration times the spread change.
ESTIMATE = {"BAMLH0A0HYM2": ("HYG", 3.2), "BAA10Y": ("LQD", 8.3)}
IEF_DURATION = 7.2


def _yahoo_adj(symbol: str, since: str) -> dict[str, float]:
    p1 = int(dt.datetime.fromisoformat(since).replace(tzinfo=dt.timezone.utc).timestamp()) - 7 * 86400
    text = _get(f"https://query1.finance.yahoo.com/v8/finance/chart/{symbol}?period1={p1}&period2={int(time.time()) + 86400}&interval=1d&events=div", timeout=25)
    if not text:
        return {}
    res = json.loads(text)["chart"]["result"][0]
    closes = (res["indicators"].get("adjclose") or [{}])[0].get("adjclose") or res["indicators"]["quote"][0]["close"]
    return {dt.datetime.fromtimestamp(t, dt.timezone.utc).date().isoformat(): float(c) for t, c in zip(res["timestamp"], closes) if c is not None}


def _estimate_spread(series: str, values: dict[str, float]) -> dict[str, float]:
    fund, dur = ESTIMATE[series]
    d0 = max(values)
    f, i = _yahoo_adj(fund, d0), _yahoo_adj("IEF", d0)
    if d0 not in f or d0 not in i:
        return {}
    s0, out = values[d0], {}
    for d in sorted(x for x in f if x > d0 and x in i):
        days = (dt.date.fromisoformat(d) - dt.date.fromisoformat(d0)).days
        excess = (f[d] / f[d0] - 1) - (dur / IEF_DURATION) * (i[d] / i[d0] - 1)
        out[d] = round(s0 - (excess - s0 / 100 * days / 365) / dur * 100, 2)
    return out


def _note(series: str, values: dict[str, float], source: str, official: str | None = None) -> None:
    with _LOCK:
        _note_locked(series, values, source, official)


def _note_locked(series: str, values: dict[str, float], source: str, official: str | None = None) -> None:
    try:
        st = json.loads(STATUS.read_text(encoding="utf-8")) if STATUS.exists() else {}
    except ValueError:
        st = {}
    st.setdefault("series", {})[series] = {"last": max(values) if values else None, "source": source,
                                           "checked_at": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z")}
    if official:
        st["series"][series]["official_last"] = official
    st["meta"] = {"generator": "scripts/fred_store.py", "sources": ["FRED (St. Louis Fed)", "US Treasury daily rate files (backup for Treasury yields and bills)", "New York Fed (backup for the fed funds rate)", "BLS and University of Michigan (backups for CPI, jobs and sentiment)"]}
    STATUS.parent.mkdir(parents=True, exist_ok=True)
    tmp = STATUS.with_suffix(".tmp")
    tmp.write_text(json.dumps(st, separators=(",", ":"), sort_keys=True) + "\n", encoding="utf-8")
    os.replace(tmp, STATUS)


def get(series: str) -> dict[str, float]:
    """{ 'YYYY-MM-DD': value } for a FRED series; never raises, never returns less than the last good copy."""
    values, at, source = _load(series)
    if values and time.time() - at < FRESH_HOURS * 3600:
        _note(series, values, source)
        return values
    fresh = _fred(series)
    if fresh:
        _save(series, fresh, "FRED")
        _note(series, fresh, "FRED")
        return fresh
    if series in BACKUP:
        since = (max(values) if values else "1990-01-01")[:7] + "-01"
        try:
            add = _treasury_monthly_bill(since) if series == MONTHLY_BILL else _nyfed(series, since) if series in NYFED else _treasury_daily(series, since)
        except Exception as exc:  # noqa: BLE001
            print(f"  Treasury backup for {series} failed: {exc}")
            add = {}
        if add:
            values = {**values, **add}
            _save(series, values, "New York Fed" if series in NYFED else "Treasury")
            print(f"FRED {series} unavailable; {'New York Fed' if series in NYFED else 'Treasury'} backup through {max(add)}")
            _note(series, values, "New York Fed" if series in NYFED else "Treasury")
            return values
    if series in DIRECT:
        name, fn = DIRECT[series]
        since = (max(values) if values else "1990-01-01")[:7] + "-01"
        try:
            add = fn(series, since)
        except Exception as exc:  # noqa: BLE001
            print(f"  {name} backup for {series} failed: {exc}")
            add = {}
        if add and (not values or max(add) >= max(values)):
            values = {**values, **add}
            _save(series, values, name)
            print(f"FRED {series} unavailable; {name} backup through {max(add)}")
            _note(series, values, name)
            return values
    if values and series in ESTIMATE and (dt.date.today() - dt.date.fromisoformat(max(values))).days > 3:
        try:
            est = _estimate_spread(series, values)
        except Exception as exc:  # noqa: BLE001
            print(f"  credit estimate for {series} failed: {exc}")
            est = {}
        if est:
            fund = ESTIMATE[series][0]
            print(f"FRED {series} unavailable; official through {max(values)}, estimated from {fund} vs IEF through {max(est)}")
            _note(series, {**values, **est}, f"estimate from {fund} vs IEF prices after {max(values)}", official=max(values))
            return {**values, **est}
    if values:
        print(f"FRED {series} unavailable; using the last good copy (through {max(values)})")
    else:
        print(f"FRED {series} unavailable and no stored copy")
    _note(series, values, "last good copy" if values else "missing")
    return values
