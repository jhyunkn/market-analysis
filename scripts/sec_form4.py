"""Insider trades straight from SEC Form 4 filings (EDGAR), replacing Nasdaq's insider pages, which stopped answering scripts.

For each company: its filing list (data.sec.gov/submissions), then each Form 4 of the last year, parsed once and kept in
.cache/sec_form4 (carried between workflow runs by actions/cache), so after the first fill a run only reads new filings.
Counted as in the Nasdaq version: open-market purchases (code P) and sales (code S); a sale flagged as made under a
pre-arranged 10b5-1 plan counts as pre-planned. Grants, option exercises, gifts and tax withholding are left out.
Uses sec_facts' identified client (SEC_CONTACT) and stays under SEC's 10 requests a second.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import threading
import time
import urllib.request
import xml.etree.ElementTree as ET
from pathlib import Path

import sec_facts

ROOT = Path(__file__).resolve().parents[1]
CACHE = ROOT / ".cache" / "sec_form4"
_last = [0.0]
_lock = threading.Lock()


def _raw(url: str, timeout: int = 30) -> bytes | None:
    if not sec_facts.CONTACT:
        return None
    for attempt in range(3):
        with _lock:  # one request at a time across threads, at most ~8 a second
            wait = 0.13 - (time.time() - _last[0])
            if wait > 0:
                time.sleep(wait)
            _last[0] = time.time()
        try:
            req = urllib.request.Request(url, headers={"User-Agent": f"market-analysis dashboard {sec_facts.CONTACT}", "Accept-Encoding": "identity"})
            with urllib.request.urlopen(req, timeout=timeout) as r:
                return r.read()
        except Exception:  # noqa: BLE001
            time.sleep(1.5 * (attempt + 1))
    return None


def _t(node, path: str) -> str | None:
    x = node.find(path)
    return x.text.strip() if x is not None and x.text else None


def parse(xml: bytes) -> list[dict]:
    """Open-market buys and sales in one Form 4: [{date, who, role, kind, shares, price}]."""
    root = ET.fromstring(xml)
    own = root.find("reportingOwner")
    who = _t(own, "reportingOwnerId/rptOwnerName") or "" if own is not None else ""
    rel = own.find("reportingOwnerRelationship") if own is not None else None
    roles = []
    if rel is not None:
        if _t(rel, "isDirector") in ("1", "true"):
            roles.append("Director")
        if _t(rel, "isOfficer") in ("1", "true"):
            roles.append(_t(rel, "officerTitle") or "Officer")
        if _t(rel, "isTenPercentOwner") in ("1", "true"):
            roles.append("10% owner")
    plan_doc = _t(root, "aff10b5One") in ("1", "true")
    out = []
    for tr in root.findall("nonDerivativeTable/nonDerivativeTransaction"):
        code = _t(tr, "transactionCoding/transactionCode")
        if code not in ("P", "S"):
            continue
        try:
            shares = float(_t(tr, "transactionAmounts/transactionShares/value") or 0)
            price = float(_t(tr, "transactionAmounts/transactionPricePerShare/value") or 0)
        except ValueError:
            continue
        day = (_t(tr, "transactionDate/value") or "")[:10]
        if not shares or len(day) != 10:
            continue
        fn = " ".join((x.text or "") for x in root.iter("footnote")).lower()
        planned = code == "S" and (plan_doc or "10b5-1" in fn)
        out.append({"date": day, "who": who, "role": ", ".join(roles), "kind": "buy" if code == "P" else "planned" if planned else "sell",
                    "shares": shares, "price": price or None})
    return out


def _filing(cik: int, acc: str, doc: str) -> list[dict] | None:
    p = CACHE / f"{acc}.json"
    if p.exists():
        return json.loads(p.read_text())
    raw = _raw(f"https://www.sec.gov/Archives/edgar/data/{cik}/{acc.replace('-', '')}/{doc.rsplit('/', 1)[-1]}")
    if raw is None:
        return None
    try:
        rows = parse(raw)
    except ET.ParseError:
        rows = []
    CACHE.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(rows, separators=(",", ":")))
    os.replace(tmp, p)
    return rows


def trades(cik: int, today: dt.date, deadline: float) -> list[dict] | None:
    """All open-market insider trades of the last 366 days, newest first; None if not finished before the deadline."""
    raw = _raw(f"https://data.sec.gov/submissions/CIK{cik:010d}.json")
    if raw is None:
        return None
    rec = json.loads(raw).get("filings", {}).get("recent", {})
    since = (today - dt.timedelta(days=372)).isoformat()
    out = []
    for form, acc, doc, filed in zip(rec.get("form", []), rec.get("accessionNumber", []), rec.get("primaryDocument", []), rec.get("filingDate", [])):
        if form != "4" or filed < since:
            continue
        if time.time() > deadline and not (CACHE / f"{acc}.json").exists():
            return None
        rows = _filing(cik, acc, doc)
        if rows is None:
            return None
        out += rows
    return sorted(out, key=lambda r: r["date"], reverse=True)
