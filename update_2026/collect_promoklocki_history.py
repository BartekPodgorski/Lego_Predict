"""Collect published Promoklocki history pages, with a resumable per-URL cache."""
from __future__ import annotations

import argparse
from concurrent.futures import ThreadPoolExecutor
from datetime import UTC, date, datetime
import hashlib
import json
from pathlib import Path
import re
from threading import Lock, local
import time
from urllib.parse import urlsplit
from urllib.robotparser import RobotFileParser

from bs4 import BeautifulSoup
import pandas as pd
import requests

HOST = "promoklocki.pl"
AGENT = "LEGOResearch-UCU/1.0"
MONTHS = dict(zip(
    "styczeń luty marzec kwiecień maj czerwiec lipiec sierpień wrzesień październik listopad grudzień".split(),
    range(1, 13),
))
CHART = re.compile(
    r"rows\.push\(\[\s*new Date\(\s*(\d{4})\s*,\s*(\d{1,2})\s*-\s*1\s*,\s*(\d{1,2})\s*\)"
    r"\s*,\s*(null|\d+(?:\.\d+)?)\s*,\s*(true|false)\s*\]\)"
)
RRP = re.compile(r"\bcatalogue\s*=\s*(\d+(?:\.\d+)?)\s*;")
NUM = re.compile(r"[\d\u00a0\u202f ]+(?:,[\d]{1,2})?")


def parse_page(content, number):
    soup = BeautifulSoup(content, "html.parser")
    title = soup.title.get_text(" ", strip=True) if soup.title else ""
    heading = soup.select_one("h1")
    identity = (heading.get_text(" ", strip=True) if heading else "") + " " + title
    if not re.search(r"(?<![\w])" + re.escape(number) + r"(?![\w])", identity):
        return {"status": "title_does_not_match", "title": title}
    chart_text = next((tag.string for tag in soup.find_all("script") if tag.string and CHART.search(tag.string)), "")
    chart = []
    for year, month, day, amount, weekly in CHART.findall(chart_text):
        day = date(int(year), int(month), int(day)).isoformat()
        chart.append([day, None if amount == "null" else float(amount), "week" if weekly == "true" else "month"])

    published = []
    for table in soup.find_all("table"):
        headers = [cell.get_text(" ", strip=True).casefold() for cell in table.select("th")]
        if headers[:2] != ["miesiąc", "najniższa cena"]:
            continue
        for tr in table.select("tr"):
            cells = [cell.get_text(" ", strip=True) for cell in tr.select("td")]
            if len(cells) < 2:
                continue
            match = re.fullmatch(r"([^\d]+)\s+(\d{4})", cells[0].casefold())
            if match is None or match[1].strip() not in MONTHS:
                continue
            month = f"{match[2]}-{MONTHS[match[1].strip()]:02d}"
            amount = cells[1].removesuffix("zł").strip()
            amount = float(re.sub(r"\s+", "", amount).replace(",", ".")) if NUM.fullmatch(amount) else None
            published.append([month, amount])
    rrp = RRP.search(chart_text)
    return {
        "status": "ok" if chart or published else "no_verifiable_history",
        "title": title,
        "chart": chart,
        "published_monthly_table": published,
        "catalogue_pln_as_displayed": float(rrp[1]) if rrp else None,
    }


def queue_rows(audit_file, candidates_file, scope):
    audit = pd.read_csv(audit_file, dtype="string")
    candidates = pd.read_csv(candidates_file, dtype={"set_id": "string"})
    candidates = candidates.merge(
        audit[audit["resolution"].eq("verified_unique_candidate")][["set_id", "promoklocki_history_url"]],
        on="set_id", how="inner", validate="one_to_one", suffixes=("", "_verified"),
    )
    candidates = candidates.rename(columns={"promoklocki_history_url_verified": "verified_url"})
    candidates["priority"] = candidates["target_month"].gt("2023-06").astype(int)
    if scope == "post-2023":
        candidates = candidates[candidates["priority"].eq(1)]
    candidates = candidates[candidates["outcome_status"].ne("target_month_incomplete")].copy()
    candidates = candidates.sort_values(["priority", "target_month", "set_id"], ascending=[False, False, True])
    return list(candidates[["set_id", "verified_url"]].itertuples(index=False, name=None))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--url-audit", type=Path, required=True)
    p.add_argument("--candidates", type=Path, required=True)
    p.add_argument("--cache", type=Path, required=True)
    p.add_argument("--scope", choices=("post-2023", "all"), default="all")
    p.add_argument("--limit", type=int)
    p.add_argument("--workers", type=int, default=5)
    p.add_argument("--seconds-between-starts", type=float, default=0.65)
    p.add_argument("--retry-failures", action="store_true")
    args = p.parse_args()
    if args.workers < 1 or args.seconds_between_starts <= 0:
        p.error("workers and seconds-between-starts must be positive")
    args.cache.mkdir(parents=True, exist_ok=True)
    robots_response = requests.get(f"https://{HOST}/robots.txt", headers={"User-Agent": AGENT}, timeout=20)
    robots_response.raise_for_status()
    robots = RobotFileParser()
    robots.parse(robots_response.text.splitlines())
    lock, state = Lock(), local()
    next_start = 0.0
    stop_requested = False
    completed = 0

    def cached_path(url):
        return args.cache / (hashlib.sha256(url.encode()).hexdigest() + ".json")

    def not_done(url):
        path = cached_path(url)
        return not path.exists() or (args.retry_failures and json.loads(path.read_text())["status"] != "ok")

    candidates = [
        (sid, url) for sid, url in queue_rows(args.url_audit, args.candidates, args.scope)
        if urlsplit(url).hostname == HOST and robots.can_fetch(AGENT, url) and not_done(url)
    ]
    if args.limit is not None:
        candidates = candidates[:args.limit]
    print(f"Queued {len(candidates)} authorized public history URLs", flush=True)

    def fetch(task):
        nonlocal next_start, stop_requested, completed
        sid, url = task
        with lock:
            if stop_requested:
                return
            pause = next_start - time.monotonic()
            if pause > 0:
                time.sleep(pause)
            next_start = time.monotonic() + args.seconds_between_starts
        if not hasattr(state, "http"):
            state.http = requests.Session()
            state.http.headers["User-Agent"] = AGENT
        try:
            response = state.http.get(url, timeout=(8, 15))
            status = response.status_code
            if status == 429:
                with lock:
                    stop_requested = True
            if status != 200:
                result = {"status": f"http_{status}"}
            elif urlsplit(response.url).hostname != HOST:
                result = {"status": "outside_source"}
            else:
                result = parse_page(response.content, sid.rsplit("-", 1)[0])
        except (requests.RequestException, ValueError) as exc:
            result = {"status": type(exc).__name__}
        captured = {"set_id": sid, "source_url": url, "retrieved_at_utc": datetime.now(UTC).isoformat(), **result}
        path = cached_path(url)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(captured, ensure_ascii=False) + "\n", encoding="utf-8")
        tmp.replace(path)
        with lock:
            completed += 1
            if completed <= 5 or completed % 25 == 0 or status_is_limited(result):
                print(f"{completed}/{len(candidates)} {sid} {result['status']}", flush=True)

    with ThreadPoolExecutor(max_workers=args.workers) as pool:
        for _ in pool.map(fetch, candidates):
            pass
    print(f"Saved {completed} responses. Rate limit observed: {stop_requested}.", flush=True)


def status_is_limited(result):
    return result["status"] == "http_429"


if __name__ == "__main__":
    main()
