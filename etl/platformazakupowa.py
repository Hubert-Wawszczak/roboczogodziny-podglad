"""Pull Platforma Zakupowa proceedings for the forestry phrase.

Ongoing hits come from the public search. Finished ones come from the Ofertowa
list that the same site links as zakończone, limited to Platforma Zakupowa and
titles that contain the phrase. Attachment files land in etl/raw/pz, and the
parsed rows stay in etl/state-pz until --merge appends them to the snapshot.

"""

from __future__ import annotations

import html
import json
import re
import threading
import time
import urllib.parse
import urllib.request
from concurrent.futures import ThreadPoolExecutor, as_completed
from datetime import date, timedelta
from http.cookiejar import CookieJar
from pathlib import Path

from etl.sync_missing import (
    RAW,
    WEB,
    fold_header,
    fold_key,
    parse_local_directory,
    write_state,
)

ROOT = Path(__file__).resolve().parents[1]
STATE = ROOT / "etl" / "state-pz"
SEARCH = "https://platformazakupowa.pl/all"
FINISHED = "https://api.platformaofertowa.pl/tenders/search/best-match"
PHRASE = "gospodarki leśnej"
PHRASE_FOLDED = "gospodarki lesnej"
USER_AGENT = "roboczogodziny-etl"
CANDIDATE_EXT = {".xlsx", ".xls", ".xlsm", ".ods", ".csv", ".docx", ".doc", ".pdf", ".zip", ".7z", ".rar"}

_thread = threading.local()


def opener():
    current = getattr(_thread, "opener", None)
    if current is None:
        current = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(CookieJar()))
        _thread.opener = current
    return current


def fetch(url: str, dest: Path | None = None) -> bytes | None:
    last_error = None
    for attempt in range(4):
        partial = None
        try:
            request = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
            with opener().open(request, timeout=90) as response:
                if dest is None:
                    return response.read()
                dest.parent.mkdir(parents=True, exist_ok=True)
                partial = dest.with_suffix(dest.suffix + ".part")
                with partial.open("wb") as handle:
                    while True:
                        chunk = response.read(1 << 20)
                        if not chunk:
                            break
                        handle.write(chunk)
                partial.replace(dest)
                return None
        except Exception as error:
            last_error = error
            if partial is not None and partial.exists():
                partial.unlink()
            time.sleep(2 * (attempt + 1))
    raise last_error


def plain(fragment: str) -> str:
    text = re.sub(r"<[^>]+>", " ", fragment)
    return " ".join(html.unescape(text).split())


def post_json(url: str, body: dict) -> dict:
    last_error = None
    for attempt in range(4):
        try:
            request = urllib.request.Request(
                url,
                data=json.dumps(body).encode(),
                headers={
                    "User-Agent": USER_AGENT,
                    "Accept": "application/json",
                    "Content-Type": "application/json",
                    "Origin": "https://platformaofertowa.pl",
                },
            )
            with opener().open(request, timeout=90) as response:
                return json.loads(response.read())
        except Exception as error:
            last_error = error
            time.sleep(2 * (attempt + 1))
    raise last_error


def title_matches(title: str) -> bool:
    return PHRASE_FOLDED in fold_header(title)


def external_id(tender: dict) -> str:
    extra = tender.get("sourceExtraData") or {}
    external = extra.get("externalId")
    if external:
        return str(external)
    for address in [tender.get("websiteUrl") or "", *(tender.get("originUrls") or [])]:
        match = re.search(r"/transakcja/(\d+)", address)
        if match:
            return match.group(1)
    return ""


def deadline_window(start: date, end: date) -> dict:
    return {
        "provider": "pz",
        "submitting_offers_deadline_from": f"{start.isoformat()}T00:00:00+01:00",
        "submitting_offers_deadline_to": f"{end.isoformat()}T23:59:59+01:00",
    }


def search_window(start: date, end: date, seen: set[str]) -> list[str]:
    probe = post_json(FINISHED, {
        "query": PHRASE,
        "limit": 1,
        "offset": 0,
        "active_status": 0,
        "sort_by": "submitting_offers_deadline_desc",
        "search_config": {"reranking_limit": 0},
        "filters": deadline_window(start, end),
    })
    total = (probe.get("pagination") or {}).get("total_count") or 0
    if total >= 5000 and (end - start).days > 31:
        mid = start + timedelta(days=(end - start).days // 2)
        return search_window(start, mid, seen) + search_window(mid + timedelta(days=1), end, seen)
    found = []
    offset = 0
    limit = 50
    while offset < total:
        payload = probe if offset == 0 and (probe.get("tenders") or []) and limit == 1 else None
        if payload is None or offset > 0:
            payload = post_json(FINISHED, {
                "query": PHRASE,
                "limit": limit,
                "offset": offset,
                "active_status": 0,
                "sort_by": "submitting_offers_deadline_desc",
                "search_config": {"reranking_limit": 0},
                "filters": deadline_window(start, end),
            })
        for tender in payload.get("tenders") or []:
            if not title_matches(tender.get("title") or ""):
                continue
            identifier = external_id(tender)
            if not identifier or identifier in seen:
                continue
            seen.add(identifier)
            found.append(identifier)
        if offset and offset % 500 == 0:
            print(f"window {start}..{end} offset {offset}/{total} hits {len(found)}", flush=True)
        offset += limit
        if not (payload.get("pagination") or {}).get("has_more"):
            break
    return found


def search_finished_ids() -> list[str]:
    found = []
    seen = set()
    year = 2026
    year_hits = search_window(date(year, 1, 1), date(year, 12, 31), seen)
    found.extend(year_hits)
    print(f"finished {year} phrase {len(year_hits)}", flush=True)
    return found


def search_ids() -> list[str]:
    found = []
    seen = set()
    for page in range(1, 21):
        query = urllib.parse.urlencode({"limit": 100, "page": page, "query": PHRASE})
        body = fetch(SEARCH + "?" + query).decode("utf-8", errors="replace")
        ids = []
        for match in re.finditer(r"/transakcja/(\d+)", body):
            if match.group(1) not in ids:
                ids.append(match.group(1))
        fresh = [item for item in ids if item not in seen]
        if not fresh:
            break
        found.extend(fresh)
        seen.update(fresh)
    return found


def labeled_date(page: str, label: str) -> str:
    for item in re.findall(r'class="proceeding-info-list-item">(.*?)</li>', page, re.S):
        text = plain(item)
        if text.startswith(label):
            match = re.search(r"(\d{4}-\d{2}-\d{2})", text)
            return match.group(1) if match else ""
    return ""


def proceeding_page(tender_id: str) -> dict:
    page = fetch(f"https://platformazakupowa.pl/transakcja/{tender_id}").decode("utf-8", errors="replace")
    title_match = re.search(r'info-box">ID:\s*\d+</span>\s*:\s*(.*?)</div>', page, re.S)
    org_match = re.search(r"<div>\s*Organizacja\s*</div>.*?<a[^>]*>(.*?)</a>", page, re.S)
    title = plain(title_match.group(1)) if title_match else ""
    organization = plain(org_match.group(1)) if org_match else ""
    files = []
    for row in re.findall(r"<tr>(.*?)</tr>", page, re.S):
        link = re.search(r'href="(//platformazakupowa.pl/file/get_new/[^"]+)"', row)
        if not link:
            continue
        name_match = re.search(r'<td class="text-left">(.*?)</td>', row, re.S)
        name = plain(name_match.group(1)) if name_match else Path(link.group(1)).name
        suffix = Path(name).suffix.lower() or Path(urllib.parse.urlparse(link.group(1)).path).suffix.lower()
        if suffix not in CANDIDATE_EXT:
            continue
        files.append({"name": name, "url": "https:" + link.group(1), "suffix": suffix})
    published = labeled_date(page, "Zamieszczenia")
    offer = labeled_date(page, "Składania")
    return {
        "tender_id": tender_id,
        "organization": organization,
        "title": title,
        "published": published,
        "offer": offer,
        "files": files,
    }


def city_from_buyer(name: str) -> str:
    match = re.search(r"nadleśnictw\w*\s+(.+)$", name or "", flags=re.IGNORECASE)
    if not match:
        return ""
    city = match.group(1).strip(" .,")
    return re.sub(r"\s+w\s+roku\b.*$", "", city, flags=re.IGNORECASE).strip()


def safe_filename(name: str, suffix: str, number: int) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", Path(name).stem)[:80] or f"plik-{number}"
    return f"{number:02d}-{stem}{suffix}"


def download_proceeding(info: dict) -> Path:
    directory = RAW / "pz" / info["tender_id"]
    directory.mkdir(parents=True, exist_ok=True)
    for number, item in enumerate(info["files"], start=1):
        dest = directory / safe_filename(item["name"], item["suffix"], number)
        if dest.exists() and dest.stat().st_size > 0:
            continue
        fetch(item["url"], dest)
    return directory


def remember(info: dict, parsed: list) -> dict:
    published = info["published"]
    year = int(published[:4]) if published else None
    outcome = {
        "tender_id": info["tender_id"],
        "organization": info["organization"],
        "title": info["title"],
        "city": city_from_buyer(info["organization"]),
        "published": published,
        "offer": info["offer"],
        "year": year,
        "province": "",
        "files": len(info["files"]),
        "rows": len(parsed),
        "located": any(len(item) >= 4 and (item[2] or item[3]) for item in parsed),
        "reason": None if parsed else "no_rows",
        "proceeding_index": None,
    }
    path = STATE / f"{info['tender_id']}.json"
    write_state(path, outcome, [list(item) for item in parsed])
    return outcome


def catalogued_titles() -> dict[str, int]:
    meta = json.loads((WEB / "snapshot-meta.json").read_text())
    present = set()
    for name in meta["parts"]:
        for row in json.loads((WEB / name).read_text()):
            present.add(row[0])
    titles = {}
    for index, item in enumerate(meta["proceedings"]):
        if index in present:
            titles.setdefault(fold_header(item[2]), index)
    return titles


def identifier_list() -> list[str]:
    done = STATE / "_ids.done"
    cache = STATE / "_ids.txt"
    if done.exists() and cache.exists():
        return [line for line in cache.read_text().splitlines() if line]
    identifiers = []
    seen = set()
    for identifier in search_ids() + search_finished_ids():
        if identifier in seen:
            continue
        seen.add(identifier)
        identifiers.append(identifier)
    cache.write_text("\n".join(identifiers) + "\n")
    done.write_text("ok\n")
    return identifiers


def collect_one(number: int, tender_id: str, total: int, known: dict[str, int]) -> dict:
    state_path = STATE / f"{tender_id}.json"
    if state_path.exists():
        print(f"{number}/{total} cached {tender_id}", flush=True)
        return json.loads(state_path.read_text())
    info = proceeding_page(tender_id)
    if not title_matches(info["title"]):
        print(f"{number}/{total} skip phrase {tender_id}", flush=True)
        return {"tender_id": tender_id, "rows": 0, "reason": "phrase_missing"}
    title_key = fold_header(info["title"])
    if title_key in known:
        outcome = remember(info, [])
        outcome["reason"] = "already_catalogued"
        outcome["rows"] = 0
        outcome["proceeding_index"] = known[title_key]
        write_state(state_path, outcome, [])
        print(f"{number}/{total} already catalogued {info['organization'][:40]}", flush=True)
        return outcome
    download_proceeding(info)
    parsed = parse_local_directory(RAW / "pz" / tender_id) or []
    outcome = remember(info, parsed)
    print(f"{number}/{total} rows={outcome['rows']} {outcome['organization'][:40]}", flush=True)
    return outcome


def collect() -> list[dict]:
    STATE.mkdir(parents=True, exist_ok=True)
    known = catalogued_titles()
    identifiers = identifier_list()
    print("found", len(identifiers), flush=True)
    total = len(identifiers)
    outcomes = []
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = [
            pool.submit(collect_one, number, tender_id, total, known)
            for number, tender_id in enumerate(identifiers, start=1)
        ]
        for future in as_completed(futures):
            outcomes.append(future.result())
    return outcomes


def index_lookup(items):
    return {value: index for index, value in enumerate(items)}


def add_label(items, lookup, value) -> int:
    text = value or ""
    if text in lookup:
        return lookup[text]
    lookup[text] = len(items)
    items.append(text)
    return lookup[text]


def catalog_key(organization, title):
    return (fold_key(organization), fold_key(title))


def merge_snapshot() -> dict:
    meta = json.loads((WEB / "snapshot-meta.json").read_text())
    present = set()
    for name in meta["parts"]:
        for row in json.loads((WEB / name).read_text()):
            present.add(row[0])
    by_key = {}
    by_title = {}
    for index, item in enumerate(meta["proceedings"]):
        by_key.setdefault(catalog_key(item[0], item[2]), index)
        by_title.setdefault(fold_header(item[2]), index)
    codes = index_lookup(meta["codes"])
    forestries = meta.setdefault("forestries", [""])
    addresses = meta.setdefault("addresses", [""])
    packages = meta.setdefault("packages", [""])
    forest_index = index_lookup(forestries)
    address_index = index_lookup(addresses)
    package_index = index_lookup(packages)
    added_rows = []
    added_proceedings = 0
    skipped = 0
    for path in sorted(STATE.glob("*.json")):
        payload = json.loads(path.read_text())
        if not title_matches(payload.get("title") or ""):
            continue
        published = str(payload.get("published") or "")
        offer = str(payload.get("offer") or "")
        if payload.get("year") != 2026 and not published.startswith("2026") and not offer.startswith("2026"):
            continue
        key = catalog_key(payload.get("organization"), payload.get("title"))
        title_key = fold_header(payload.get("title"))
        index = payload.get("proceeding_index")
        if index is None:
            index = by_key.get(key)
        if index is None:
            index = by_title.get(title_key)
        if index is not None and index in present:
            skipped += 1
            continue
        if index is None:
            published = payload.get("published") or ""
            meta["proceedings"].append([
                payload.get("organization") or "",
                payload.get("city") or "",
                payload.get("title") or "",
                payload.get("year"),
                published,
                payload.get("offer") or "",
                payload.get("province") or "",
            ])
            index = len(meta["proceedings"]) - 1
            by_key[key] = index
            by_title.setdefault(title_key, index)
            added_proceedings += 1
        payload["proceeding_index"] = index
        path.write_text(json.dumps(payload, ensure_ascii=False))
        for item in payload.get("parsed") or []:
            code = item[0] or ""
            if code not in codes:
                codes[code] = len(meta["codes"])
                meta["codes"].append(code)
            added_rows.append([
                index,
                codes[code],
                item[1],
                add_label(forestries, forest_index, item[2] if len(item) > 2 else ""),
                add_label(addresses, address_index, item[3] if len(item) > 3 else ""),
                add_label(packages, package_index, item[4] if len(item) > 4 else ""),
            ])
            present.add(index)
    if added_rows:
        start = len(meta["parts"])
        for offset in range(0, len(added_rows), 20000):
            name = f"snapshot-rows-{start:02d}.json"
            start += 1
            (WEB / name).write_text(json.dumps(added_rows[offset:offset + 20000], ensure_ascii=False))
            meta["parts"].append(name)
    meta["phrase"] = "Gospodarki Leśnej, e-Zamówienia i Platforma Zakupowa"
    from datetime import datetime
    from zoneinfo import ZoneInfo
    meta["stamp"] = datetime.now(ZoneInfo("Europe/Warsaw")).strftime("%d.%m.%Y %H:%M Europe/Warsaw")
    (WEB / "snapshot-meta.json").write_text(json.dumps(meta, ensure_ascii=False))
    return {
        "added_proceedings": added_proceedings,
        "added_rows": len(added_rows),
        "skipped_existing": skipped,
        "parts": meta["parts"][-3:],
    }


def main():
    import argparse
    parser = argparse.ArgumentParser()
    parser.add_argument("--merge", action="store_true")
    args = parser.parse_args()
    if args.merge:
        print("merged", merge_snapshot(), flush=True)
        return
    print("collected", len(collect()), flush=True)


if __name__ == "__main__":
    main()
