#!/usr/bin/env python3
"""Recent SEC filing events for each stock: what companies told the SEC in the last 120 days that can move a stock,
and whether a quarterly or annual report looks late. Writes data/sec_events.json.

Source: SEC EDGAR submissions API (data.sec.gov/submissions/CIK##########.json), one request per company. Needs
SEC_CONTACT (see sec_facts.py); without it the step skips and the last file stays. Only form types, 8-K item numbers,
dates and links are used, never the filing text, so nothing is copied.

Flags (fixed list; these are events, not a tested signal):
  red     4.02 earlier financials can no longer be relied on (restatement), NT 10-Q / NT 10-K (late filing notice) not
          yet followed by the report, 4.01 auditor change, 1.03 bankruptcy, a 10-Q or 10-K past its usual deadline
          (3.01 is only 'watch': it covers both listing-rule warnings and routine moves such as adding an exchange)
  watch   5.02 director or officer change, 2.05 restructuring costs, 2.06 impairment, share offerings (S-1, S-3,
          424B prospectuses), SC 13D / 13D-A (a holder of 5%+ who may push for change), 1.01 major agreement,
          2.01 acquisition or sale completed
  info    2.02 results, 5.07 shareholder vote, 7.01 / 8.01 other announcements
"""
from __future__ import annotations

import datetime as dt
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
import sec_facts  # noqa: E402

OUT = ROOT / "data" / "sec_events.json"
DAYS = 120
ITEMS = {
    "1.01": ("watch", "signed a major agreement"), "1.02": ("watch", "ended a major agreement"), "1.03": ("red", "bankruptcy or receivership"),
    "2.01": ("watch", "completed an acquisition or sale"), "2.02": ("info", "reported results"), "2.03": ("info", "took on a debt obligation"),
    "2.05": ("watch", "announced restructuring or exit costs"), "2.06": ("watch", "took an impairment charge"),
    "3.01": ("watch", "filed a listing notice (a rule-breach warning or a routine listing move; see the filing)"), "3.02": ("watch", "sold unregistered shares"),
    "4.01": ("red", "changed auditor"), "4.02": ("red", "said earlier financial statements can no longer be relied on"),
    "5.01": ("red", "change in control"), "5.02": ("watch", "director or officer change"), "5.03": ("info", "changed bylaws or fiscal year"),
    "5.07": ("info", "held a shareholder vote"), "7.01": ("info", "made an announcement (Reg FD)"), "8.01": ("info", "other event"),
}
FORMS = {
    "NT 10-Q": ("red", "filed a late-filing notice for its quarterly report"), "NT 10-K": ("red", "filed a late-filing notice for its annual report"),
    "SC 13D": ("watch", "a 5%+ holder filed an activist-style stake (13D)"), "SC 13D/A": ("watch", "a 5%+ activist-style holder changed its stake (13D/A)"),
    "S-1": ("watch", "registered shares for sale (S-1)"), "S-3": ("watch", "registered shares or debt it may sell (S-3)"),
    "S-3ASR": ("info", "filed a standing shelf registration (S-3ASR)"), "424B5": ("watch", "priced an offering (424B5)"), "424B4": ("watch", "priced an offering (424B4)"),
    "10-K/A": ("watch", "amended its annual report"), "10-Q/A": ("watch", "amended a quarterly report"),
}
RANK = {"red": 0, "watch": 1, "info": 2}


def link(cik: int, acc: str) -> str:
    return f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/"


def settle(out: list[dict], last: dict) -> None:
    """A late-filing notice followed by the report itself is a 'filed late' note, not an open red flag."""
    for e in out:
        if e.get("form") in ("NT 10-Q", "NT 10-K"):
            rep = last.get(e["form"][3:])
            if rep and rep["filed"] > e["date"]:
                e["level"] = "watch"
                e["what"] = f"filed its {'quarterly' if e['form'] == 'NT 10-Q' else 'annual'} report late ({rep['filed'][5:]}, after a late notice on {e['date'][5:]})"


def events(sub: dict, cik: int, today: dt.date) -> dict:
    rec = (sub.get("filings") or {}).get("recent") or {}
    n = len(rec.get("form") or [])
    since = today - dt.timedelta(days=DAYS)
    out, last = [], {}
    for i in range(n):
        form, fdate = rec["form"][i], rec["filingDate"][i]
        d = dt.date.fromisoformat(fdate)
        if form in ("10-Q", "10-K") and form not in last:
            last[form] = {"filed": fdate, "period": (rec.get("reportDate") or [""] * n)[i] or None}
        if d < since:
            continue
        acc = rec["accessionNumber"][i]
        if form in ("8-K", "8-K/A"):
            items = [x.strip() for x in (rec.get("items") or [""] * n)[i].split(",") if x.strip()]
            for it in items:
                if it in ITEMS:
                    lvl, what = ITEMS[it]
                    out.append({"date": fdate, "form": form, "item": it, "level": lvl, "what": what, "link": link(cik, acc)})
        elif form in FORMS:
            lvl, what = FORMS[form]
            out.append({"date": fdate, "form": form, "level": lvl, "what": what, "link": link(cik, acc)})
    # a periodic report looks late: nothing filed for a quarter that ended 47+ days ago (fiscal year end: 95+ days)
    late = None
    if last:
        newest = max(last.values(), key=lambda x: x["filed"])
        per = newest.get("period")
        if per:
            nxt_end = dt.date.fromisoformat(per) + dt.timedelta(days=91)  # the following quarter's end
            if nxt_end + dt.timedelta(days=47) < today:  # 10-Q deadline is 40-45 days after quarter end; a little slack for weekends
                # a fiscal year end is due as a 10-K, which gets 60-90 days: only flag after 95
                fye = sub.get("fiscalYearEnd") or ""
                is_fy = False
                if len(fye) == 4:
                    for y in (nxt_end.year - 1, nxt_end.year, nxt_end.year + 1):
                        try:
                            is_fy = is_fy or abs((dt.date(y, int(fye[:2]), min(int(fye[2:]), 28)) - nxt_end).days) <= 12
                        except ValueError:
                            pass
                if not is_fy or nxt_end + dt.timedelta(days=95) < today:
                    late = {"period_end": nxt_end.isoformat(), "last_filed": newest["filed"], "days_since_period": (today - nxt_end).days}
                    out.append({"date": today.isoformat(), "form": "10-Q" if not is_fy else "10-K", "level": "red",
                                "what": f"no {'annual' if is_fy else 'quarterly'} report yet for the period ended about {nxt_end:%b %-d}, past the usual deadline", "link": None})
    settle(out, last)
    out.sort(key=lambda e: e["date"], reverse=True)
    out.sort(key=lambda e: RANK[e["level"]])
    return {"events": out[:12], "last_10q": last.get("10-Q"), "last_10k": last.get("10-K"), "late": late,
            "red": sum(e["level"] == "red" for e in out), "watch": sum(e["level"] == "watch" for e in out)}


def main() -> int:
    if not sec_facts.enabled():
        print("sec events: SEC_CONTACT not set; skipping (the last file stays)")
        return 0
    summ = json.loads((ROOT / "data" / "outlook_summary.json").read_text(encoding="utf-8"))
    cmap = sec_facts.ciks()
    if not cmap:
        print("sec events: could not load the SEC ticker list", file=sys.stderr)
        return 1
    today = dt.date.today()
    rows, tried, got = {}, 0, 0
    for r in summ["rows"]:
        cik = cmap.get(r["symbol"])
        if not cik:
            continue  # funds, crypto and foreign listings without EDGAR filings
        tried += 1
        sub = sec_facts._get(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
        if not sub:
            continue
        got += 1
        rows[r["symbol"]] = {"cik": cik, **events(sub, cik, today)}
    if tried and got < tried * 0.6:
        print(f"sec events: only {got} of {tried} companies answered; keeping the last file", file=sys.stderr)
        return 1
    out = {"generated": dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace("+00:00", "Z"),
           "asof": today.isoformat(), "days": DAYS, "rows": rows}
    OUT.write_text(json.dumps(out, separators=(",", ":")), encoding="utf-8")
    print(f"sec events: {len(rows)} companies; {sum(r['red'] for r in rows.values())} red flags, {sum(r['watch'] for r in rows.values())} watch items")
    return 0


if __name__ == "__main__":
    sys.exit(main())
