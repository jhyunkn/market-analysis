"""Yahoo Finance's crumb-protected endpoints (analyst targets and ratings, earnings history and estimates, option chains),
used when Nasdaq's public API does not answer. Nasdaq blocks GitHub's servers (since about Dec 17 2026), Yahoo does not.

One session per process: a cookie from fc.yahoo.com plus a crumb from /v1/test/getcrumb, refreshed once on a 401/403.
Standard library only. nasdaq_alive() probes Nasdaq once per process so callers skip it quickly when it is blocked.
"""
from __future__ import annotations

import http.cookiejar
import json
import threading
import time
import urllib.parse
import urllib.request

UA = "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0 Safari/537.36"
_LOCK = threading.Lock()
_S: dict = {}


def _session(renew: bool = False):
    with _LOCK:
        if renew or "opener" not in _S:
            jar = http.cookiejar.CookieJar()
            op = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
            op.addheaders = [("User-Agent", UA), ("Accept", "application/json,text/plain,*/*")]
            try:
                op.open("https://fc.yahoo.com", timeout=15).read()
            except Exception:  # noqa: BLE001  (it answers 404 but sets the cookie)
                pass
            crumb = ""
            for host in ("query2", "query1"):
                try:
                    crumb = op.open(f"https://{host}.finance.yahoo.com/v1/test/getcrumb", timeout=15).read().decode().strip()
                    if crumb and "<" not in crumb:
                        break
                except Exception:  # noqa: BLE001
                    crumb = ""
            _S.update(opener=op, crumb=crumb)
        return _S["opener"], _S["crumb"]


def get(path: str, params: dict | None = None, tries: int = 3) -> dict | None:
    """GET https://query2.finance.yahoo.com{path} with the crumb; None when it keeps failing."""
    renew = False
    for attempt in range(tries):
        op, crumb = _session(renew)
        q = urllib.parse.urlencode({**(params or {}), "crumb": crumb})
        try:
            with op.open(f"https://query2.finance.yahoo.com{path}?{q}", timeout=20) as r:
                return json.load(r)
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return None
            renew = e.code in (401, 403)
        except Exception:  # noqa: BLE001
            pass
        time.sleep(1.5 * (attempt + 1))
    return None


def summary(symbol: str, modules: list[str]) -> dict | None:
    d = get(f"/v10/finance/quoteSummary/{urllib.parse.quote(symbol)}", {"modules": ",".join(modules)})
    res = ((d or {}).get("quoteSummary") or {}).get("result") or []
    return res[0] if res else None


def options(symbol: str, date: int | None = None) -> dict | None:
    d = get(f"/v7/finance/options/{urllib.parse.quote(symbol)}", {"date": date} if date else None)
    res = ((d or {}).get("optionChain") or {}).get("result") or []
    return res[0] if res else None


def raw(x):
    """Yahoo wraps numbers as {"raw": 1.2, "fmt": "1.20"}."""
    return x.get("raw") if isinstance(x, dict) else x


_NASDAQ: dict = {}


def nasdaq_alive() -> bool:
    """One quick probe per process: is api.nasdaq.com answering us?"""
    with _LOCK:
        if "ok" not in _NASDAQ:
            ok = False
            try:
                req = urllib.request.Request("https://api.nasdaq.com/api/analyst/AAPL/targetprice", headers={"User-Agent": "Mozilla/5.0", "Accept": "application/json"})
                with urllib.request.urlopen(req, timeout=10) as r:
                    ok = bool((json.load(r) or {}).get("data"))
            except Exception:  # noqa: BLE001
                ok = False
            _NASDAQ["ok"] = ok
            if not ok:
                print("Nasdaq's API is not answering; using Yahoo Finance instead")
        return _NASDAQ["ok"]


def _iso(ts) -> str | None:
    import datetime as dt
    v = raw(ts)
    return dt.datetime.fromtimestamp(v, dt.timezone.utc).date().isoformat() if isinstance(v, (int, float)) else None


def earnings_rows(s: dict) -> list[dict]:
    """Reported quarters, newest first: report date, quarter end, EPS, consensus and surprise %."""
    import datetime as dt
    out = []
    for q in ((s.get("earnings") or {}).get("earningsChart") or {}).get("quarterly") or []:
        rd, pe = _iso(q.get("reportedDate")), _iso(q.get("periodEndDate"))
        try:
            sp = float(q.get("surprisePct")) if q.get("surprisePct") not in (None, "") else None
        except (TypeError, ValueError):
            sp = None
        if rd:
            out.append({"date": rd, "quarter": dt.date.fromisoformat(pe).strftime("%b %Y") if pe else None,
                        "eps": raw(q.get("actual")), "forecast": raw(q.get("estimate")), "surprise_pct": sp})
    return sorted(out, key=lambda r: r["date"], reverse=True)


def estimates(s: dict) -> dict:
    """The fields build_ratings reads from Nasdaq's forecast, momentum, surprise and PEG pages, from one Yahoo summary."""
    import datetime as dt
    f: dict = {}
    rows = earnings_rows(s)
    if rows:
        f["surprises"] = [{"date": dt.date.fromisoformat(r["date"]).strftime("%m/%d/%Y"), "pct": r["surprise_pct"]} for r in rows[:4]]
    tr = {t.get("period"): t for t in (s.get("earningsTrend") or {}).get("trend") or []}
    yrs = [tr.get("0y"), tr.get("+1y")]
    if all(yrs):
        f["eps_fy"] = [raw((t.get("earningsEstimate") or {}).get("avg")) for t in yrs]
        f["fy_up"] = [int(raw((t.get("epsRevisions") or {}).get("upLast30days")) or 0) for t in yrs]
        f["fy_down"] = [int(raw((t.get("epsRevisions") or {}).get("downLast30days")) or 0) for t in yrs]
        cur, mon = raw((yrs[0].get("epsTrend") or {}).get("current")), raw((yrs[0].get("epsTrend") or {}).get("30daysAgo"))
        if cur is not None and mon:
            f["est_1m_pct"] = round((cur / mon - 1) * 100 * (1 if mon > 0 else -1), 2)
    peg = raw((s.get("defaultKeyStatistics") or {}).get("pegRatio"))
    if isinstance(peg, (int, float)):
        f["peg"] = peg
    return f
