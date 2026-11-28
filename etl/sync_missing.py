"""Download and parse the proceedings that are listed but have no labour rows.

The snapshot catalog already contains every SearchTenders hit. This script
visits the ones with no rows, keeps a sheet only when it has a labour-hours
column, and writes an audit line for each proceeding.
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import subprocess
import threading
import time
import unicodedata
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict
from concurrent.futures import ThreadPoolExecutor, as_completed
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
WEB = ROOT / "web" / "data"
RAW = ROOT / "etl" / "raw"
STATE = ROOT / "etl" / "state"
AUDIT = ROOT / "etl" / "audit.jsonl"
BASE = ROOT / "etl" / "base.json"
STATE_LOC = ROOT / "etl" / "state-loc"
ACTIVE_STATE = STATE
SEARCH = "https://ezamowienia.gov.pl/mp-readmodels/api/Search/SearchTenders"
DOCS = "https://ezamowienia.gov.pl/mp-readmodels/api/Search/GetTenderDocuments"
DOWNLOAD = "https://ezamowienia.gov.pl/mp-readmodels/api/Tender/DownloadDocument"
USER_AGENT = "roboczogodziny-etl"
SHEET_EXT = {".xlsx", ".xls", ".xlsm", ".ods", ".csv", ".docx", ".doc", ".pdf"}
ARCHIVE_EXT = {".zip", ".7z", ".rar"}
CANDIDATE_EXT = SHEET_EXT | ARCHIVE_EXT
HEADER_SCAN = 80
MAX_ARCHIVE_DEPTH = 4
MAX_EXTRACT_FILES = 2000
MAX_EXTRACT_BYTES = 2 * 1024 * 1024 * 1024

_limit = threading.Lock()
_next_request = 0.0


def fold_key(value: str | None) -> str:
    return " ".join((value or "").replace("\\n", " ").split()).casefold()


def fold_header(value) -> str:
    text = unicodedata.normalize("NFKD", "" if value is None else str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    return " ".join(text.replace("\n", " ").casefold().split())


def tokens(text: str) -> set[str]:
    return set(re.findall(r"[a-z0-9]+", text))


def hours_rank(text: str) -> int | None:
    compact = text.replace(" ", "").replace("-", "")
    words = tokens(text)
    if "roboczogodz" in compact:
        return 0
    if "godzin" in words and ("ilosc" in words or "liczba" in words):
        return 1
    if "rbg" in words and len(words) > 1:
        return 2
    if "rbh" in words and len(words) > 1:
        return 3
    return None


def code_rank(text: str) -> int | None:
    if "kod" in text and "czynn" in text:
        return 0
    return None


def wait_turn() -> None:
    global _next_request
    with _limit:
        now = time.monotonic()
        delay = max(0.0, _next_request - now)
        _next_request = max(now, _next_request) + 0.2
    if delay:
        time.sleep(delay)


def request(url: str, dest: Path | None = None, timeout: int = 180) -> bytes | None:
    last_error = None
    for attempt in range(4):
        wait_turn()
        req = urllib.request.Request(url, headers={"User-Agent": USER_AGENT})
        try:
            with urllib.request.urlopen(req, timeout=timeout) as response:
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
        except urllib.error.HTTPError as error:
            last_error = error
            if error.code not in {403, 429, 500, 502, 503, 504} or attempt == 3:
                raise
        except (urllib.error.URLError, TimeoutError, ConnectionError) as error:
            last_error = error
            if attempt == 3:
                raise
        time.sleep(2 * (attempt + 1))
    raise last_error


def search_tenders() -> list[dict]:
    found = []
    page = 1
    while True:
        query = urllib.parse.urlencode({
            "title": "Gospodarki Leśnej",
            "PageNumber": page,
            "PageSize": 100,
            "SortingColumnName": "InitiationDate",
            "SortingDirection": "DESC",
        })
        payload = json.loads(request(SEARCH + "?" + query).decode())
        found.extend(payload)
        if len(payload) < 100:
            break
        page += 1
    return found


def list_documents(tender_id: str) -> list[dict]:
    url = DOCS + "?tenderId=" + urllib.parse.quote(tender_id)
    payload = json.loads(request(url).decode())
    return payload if isinstance(payload, list) else []


def extension_of(document: dict) -> str:
    name = document.get("fileName") or document.get("name") or ""
    suffix = Path(name).suffix.lower()
    return suffix


def load_catalog():
    meta = json.loads((WEB / "snapshot-meta.json").read_text())
    has_rows = set()
    for name in meta["parts"]:
        for row in json.loads((WEB / name).read_text()):
            has_rows.add(row[0])
    by_key = defaultdict(list)
    by_title = defaultdict(list)
    for index, item in enumerate(meta["proceedings"]):
        key = (fold_key(item[0]), fold_key(item[2]), (item[4] or "")[:10])
        by_key[key].append(index)
        by_title[(fold_key(item[0]), fold_key(item[2]))].append(index)
    return meta, has_rows, by_key, by_title


def catalog_index(tender, proceedings, by_key, by_title):
    org = fold_key(tender.get("organizationName"))
    title = fold_key(tender.get("title"))
    date = (tender.get("initiationDate") or "")[:10]
    city = fold_key(tender.get("organizationCity"))

    def choose(indexes):
        if not indexes:
            return None
        city_hits = [index for index in indexes if fold_key(proceedings[index][1]) == city]
        return city_hits[0] if city_hits else indexes[0]

    found = choose(by_key.get((org, title, date), []))
    if found is not None:
        return found
    return choose(by_title.get((org, title), []))


def all_tenders(meta, by_key, by_title):
    chosen = []
    seen = set()
    for tender in search_tenders():
        index = catalog_index(tender, meta["proceedings"], by_key, by_title)
        if index in seen and index is not None:
            continue
        if index is not None:
            seen.add(index)
        chosen.append((tender, index))
    return chosen


def find_index(tender, proceedings, has_rows, by_key, by_title):
    org = fold_key(tender.get("organizationName"))
    title = fold_key(tender.get("title"))
    date = (tender.get("initiationDate") or "")[:10]
    city = fold_key(tender.get("organizationCity"))

    def choose(indexes):
        open_indexes = [index for index in indexes if index not in has_rows]
        pool = open_indexes or []
        if not pool:
            return None
        city_hits = [index for index in pool if fold_key(proceedings[index][1]) == city]
        return city_hits[0] if city_hits else pool[0]

    found = choose(by_key.get((org, title, date), []))
    if found is not None:
        return found
    return choose(by_title.get((org, title), []))


def parse_decimal(value):
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)):
        return float(value)
    text = str(value).strip().replace("\u00a0", "").replace(" ", "")
    if not text or text in {"-", "–", "—"}:
        return None
    if "," in text and "." in text:
        if text.rfind(",") > text.rfind("."):
            text = text.replace(".", "").replace(",", ".")
        else:
            text = text.replace(",", "")
    elif "," in text:
        text = text.replace(",", ".")
    try:
        return float(text)
    except ValueError:
        return None


def code_text(value) -> str:
    if value is None or isinstance(value, bool):
        return ""
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    if isinstance(value, int):
        return str(value)
    return " ".join(str(value).replace("\n", " ").split())


def cell(row, index) -> str:
    if index >= len(row) or row[index] is None:
        return ""
    return str(row[index])


def header_band(rows, index):
    current = rows[index] if index < len(rows) else []
    previous = rows[index - 1] if index else []
    width = max(len(current), len(previous), 0)
    band = []
    for column in range(width):
        above = fold_header(cell(previous, column)) if index else ""
        here = fold_header(cell(current, column))
        if above and here and above != here:
            band.append(above + " " + here)
        else:
            band.append(here or above)
    return band


def find_header(rows):
    best = None
    limit = min(HEADER_SCAN, len(rows))
    for index in range(limit):
        band = header_band(rows, index)
        hours_at = None
        hours_score = None
        code_at = None
        for column, text in enumerate(band):
            if not text:
                continue
            score = hours_rank(text)
            if score is not None and (hours_score is None or score < hours_score):
                hours_score = score
                hours_at = column
            if code_rank(text) is not None and code_at is None:
                code_at = column
        if hours_at is None:
            continue
        candidate = (hours_score, index, hours_at, code_at)
        if best is None or candidate < best:
            best = candidate
    if best is None:
        return None
    _, index, hours_at, code_at = best
    return index, hours_at, code_at


HOUR_UNITS = {"h", "rbg", "rbh", "godz", "godzina", "godziny", "roboczogodzina", "roboczogodziny", "rh", "rg"}


def is_total(text: str) -> bool:
    folded = fold_header(text)
    return folded in {"suma", "razem", "ogolem", "suma koncowa"} or folded.startswith("suma ")


def is_hour_unit(value) -> bool:
    text = fold_header(value).replace(".", " ")
    text = " ".join(text.split())
    compact = text.replace(" ", "")
    return text in HOUR_UNITS or compact in HOUR_UNITS or "roboczogodz" in compact


DASHES = {"-", "–", "—", "−"}


def is_dash(value) -> bool:
    if value is None or isinstance(value, (int, float, bool)):
        return False
    text = str(value).strip().replace("\u00a0", "").replace(" ", "")
    return text in DASHES


def hours_with_dash_fallback(hours_raw, unit_raw, qty_raw):
    if is_dash(hours_raw) and is_hour_unit(unit_raw):
        return parse_decimal(qty_raw)
    return parse_decimal(hours_raw)


def column_kind(text: str) -> str | None:
    text = " ".join(text.replace(".", " ").split())
    if "cena" in text:
        return None
    if hours_rank(text) is not None:
        return "hours"
    if code_rank(text) is not None:
        return "code"
    words = tokens(text)
    if text in {"jednostka", "jedn miary", "jednostka miary", "jm", "j m"} or text.startswith("jedn "):
        return "unit"
    if "ilosc" in words or text.startswith("rozmiar"):
        return "qty"
    if "lesnictw" in text:
        return "forest"
    if "wykonawc" not in text and (text == "adres" or text.endswith(" adres") or "adres les" in text):
        return "address"
    if text in {"pakiet", "nr pakietu"} or words <= {"pakiet", "nr"}:
        return "package"
    if "rodzaj prac" in text or text.startswith("czynnosc") or "opis prac" in text:
        return "desc"
    return None


def locate_columns(rows):
    best = None
    limit = min(HEADER_SCAN, len(rows))
    for index in range(limit):
        band = header_band(rows, index)
        kinds = {}
        hour_score = None
        for column, text in enumerate(band):
            kind = column_kind(text) if text else None
            if kind == "hours":
                score = hours_rank(text)
                if hour_score is None or (score is not None and score < hour_score):
                    hour_score = score
                    kinds["hours"] = column
            elif kind and kind not in kinds:
                kinds[kind] = column
        if "hours" not in kinds and not ("unit" in kinds and "qty" in kinds):
            continue
        rank = (0 if "hours" in kinds else 1, hour_score if hour_score is not None else 9, -len(kinds), index)
        if best is None or rank < best[0]:
            best = (rank, index, kinds)
    if best is None:
        return None, {}
    return best[1], best[2]


def row_value(row, index):
    if index is None or index >= len(row):
        return None
    return row[index]


def clean_package(value) -> str:
    text = code_text(value)
    folded = fold_header(text)
    if not folded.startswith("pakiet"):
        return text[:80]
    rest = text.split(":", 1)[1].strip() if ":" in text else ""
    if not rest:
        parts = text.split(None, 1)
        rest = parts[1].strip() if len(parts) > 1 else ""
    return (rest or text)[:80]


def banner_package(rows, header_index) -> str:
    for row in rows[:header_index]:
        for value in row:
            folded = fold_header(value)
            if folded.startswith("pakiet"):
                return clean_package(value)
    return ""


def package_from_name(name: str) -> str:
    folded = fold_header(name).replace("_", " ")
    match = re.search(r"pakiet(?:\s+nr)?\s+([0-9]+(?:\s*/\s*[0-9a-z]+)*)", folded)
    if match:
        return match.group(1).replace(" ", "")
    match = re.search(r"pakiet\s*:?\s*([0-9]+(?:/[0-9a-z]+)*)", folded)
    return match.group(1) if match else ""


def rows_from_sheet(rows, package_hint=""):
    header_index, columns = locate_columns(rows)
    if header_index is None:
        return None
    parsed = []
    code_at = columns.get("code")
    desc_at = columns.get("desc")
    fallback_package = banner_package(rows, header_index) or package_from_name(package_hint)
    for row in rows[header_index + 1:]:
        if not row or not any(item not in (None, "") for item in row):
            continue
        code = code_text(row_value(row, code_at))
        if not code:
            code = code_text(row_value(row, desc_at))
        if is_total(code):
            continue
        if "hours" in columns:
            hours = hours_with_dash_fallback(
                row_value(row, columns["hours"]),
                row_value(row, columns.get("unit")),
                row_value(row, columns.get("qty")),
            )
            if not code and hours is None:
                continue
        else:
            if not is_hour_unit(row_value(row, columns.get("unit"))):
                continue
            hours = parse_decimal(row_value(row, columns.get("qty")))
            if hours is None:
                continue
        forest = code_text(row_value(row, columns.get("forest")))
        address = code_text(row_value(row, columns.get("address")))
        package = clean_package(row_value(row, columns.get("package"))) or fallback_package
        if fold_header(forest).startswith("lesnictw") or fold_header(address) in {"adres", "adres lesny"}:
            continue
        if len(code) > 160:
            code = code[:160]
        parsed.append((code[:160], hours, forest[:160], address[:160], package))
    if not parsed:
        return None
    return parsed, "hours" if "hours" in columns else "unit"


def read_csv(path: Path):
    raw = path.read_bytes()
    text = None
    for encoding in ("utf-8-sig", "cp1250"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    if text is None:
        text = raw.decode("utf-8", errors="replace")
    sample = text.splitlines()[0] if text.splitlines() else ""
    delimiter = ";" if sample.count(";") >= sample.count(",") else ","
    import csv
    return [row for row in csv.reader(text.splitlines(), delimiter=delimiter)]


def pdf_hour_rows(path: Path):
    completed = subprocess.run(
        ["pdftotext", "-layout", str(path), "-"],
        capture_output=True,
    )
    if completed.returncode != 0:
        return None
    text = completed.stdout.decode("utf-8", errors="replace")
    head = fold_header("\n".join(text.splitlines()[:80]))
    if "roboczo" not in head or "godzin" not in head:
        return None
    package = ""
    for line in text.splitlines()[:40]:
        if fold_header(line).startswith("pakiet"):
            package = clean_package(line.strip())
            break
    package = package or package_from_name(path.name)
    pattern = re.compile(
        r"([A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż][\wĄĆĘŁŃÓŚŹŻąćęłńóśźż-]{1,})\s+"
        r"(\d{2}-\d{2}-\d-\d{2,3}-\d+\s*-[A-Za-zĄĆĘŁŃÓŚŹŻąćęłńóśźż]\s*-\d{2})"
        r".*?\b(HA|H|M3P|M3|TSZT|SZT|KMTR|HM|AR|KG|GODZ|RBG|RBH)\s+"
        r"([\d][\d\s.,]*|-)\s+([\d][\d\s.,]*|-)\s+(\d+)\s+(\S+)\s*$",
        re.IGNORECASE,
    )
    rows = []
    seen = set()
    plain = re.compile(
        r"\b(HA|H|M3P|M3|TSZT|SZT|KMTR|HM|AR|KG|GODZ|RBG|RBH)\s+"
        r"([\d][\d\s.,]*|-)\s+([\d][\d\s.,]*|-)\s+(\d+)\s+(\S+)\s*$",
        re.IGNORECASE,
    )
    for line in text.splitlines():
        compact = " ".join(line.split())
        match = pattern.search(compact)
        if match:
            forest, address, _unit, _qty, hours, _pos, code = match.groups()
            if fold_header(forest) in {"dzial", "grupa", "lesnictwo"}:
                continue
            key = (code, hours, address)
            if key in seen:
                continue
            seen.add(key)
            rows.append((
                code_text(code)[:160],
                hours_with_dash_fallback(hours, _unit, _qty),
                code_text(forest)[:160],
                " ".join(address.split())[:160],
                package,
            ))
            continue
        match = plain.search(compact)
        if not match:
            continue
        _unit, _qty, hours, _pos, code = match.groups()
        key = (code, hours, "")
        if key in seen:
            continue
        seen.add(key)
        rows.append((
            code_text(code)[:160],
            hours_with_dash_fallback(hours, _unit, _qty),
            "",
            "",
            package,
        ))
    return rows or None


def read_docx(path: Path):
    from docx import Document
    document = Document(str(path))
    for index, table in enumerate(document.tables):
        rows = [[cell.text for cell in row.cells] for row in table.rows]
        yield f"table-{index}", rows


def convert_doc(path: Path) -> Path:
    dest = RAW / "_sheets" / f"{path.stem}.docx"
    dest.parent.mkdir(parents=True, exist_ok=True)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    subprocess.run(
        ["soffice", "--headless", "--convert-to", "docx", "--outdir", str(dest.parent), str(path)],
        capture_output=True, check=False,
    )
    produced = dest.parent / f"{path.stem}.docx"
    return produced if produced.exists() else path


def read_workbook(path: Path):
    suffix = path.suffix.lower()
    if suffix == ".csv":
        yield path.name, read_csv(path)
        return
    if suffix == ".docx":
        yield from read_docx(path)
        return
    if suffix == ".doc":
        converted = convert_doc(path)
        if converted.suffix.lower() == ".docx":
            yield from read_docx(converted)
        return
    from python_calamine import CalamineWorkbook
    workbook = CalamineWorkbook.from_path(str(path))
    for name in workbook.sheet_names:
        yield name, workbook.get_sheet_by_name(name).to_python()


def extract_rar(path: Path, dest: Path) -> int:
    completed = subprocess.run(
        ["unrar", "x", "-o+", str(path), str(dest) + "/"],
        capture_output=True,
    )
    return completed.returncode


def extract_archives(path: Path, dest: Path, depth: int = 0):
    if depth > MAX_ARCHIVE_DEPTH:
        return "nested_limit"
    dest.mkdir(parents=True, exist_ok=True)
    if path.suffix.lower() == ".rar":
        code = extract_rar(path, dest)
        if code not in {0, 1}:
            return "archive_error"
    else:
        completed = subprocess.run(
            ["7z", "x", "-y", f"-o{dest}", str(path),
             "-ir!*.xlsx", "-ir!*.xls", "-ir!*.xlsm", "-ir!*.ods", "-ir!*.csv",
             "-ir!*.docx", "-ir!*.doc", "-ir!*.pdf",
             "-ir!*.zip", "-ir!*.7z", "-ir!*.rar"],
            capture_output=True,
        )
        if completed.returncode != 0:
            return "archive_error"
    files = [item for item in dest.rglob("*") if item.is_file()]
    total_bytes = 0
    for item in files:
        try:
            total_bytes += item.stat().st_size
        except OSError:
            continue
    if len(files) > MAX_EXTRACT_FILES or total_bytes > MAX_EXTRACT_BYTES:
        return "nested_limit"
    nested_error = None
    for archive in list(files):
        if archive.suffix.lower() not in ARCHIVE_EXT:
            continue
        nested = dest / f"nested-{depth + 1}-{len(list(dest.glob('nested-*')))}"
        status = extract_archives(archive, nested, depth + 1)
        if status:
            nested_error = status
    return nested_error


def remember(parsed, seen_sheets):
    if not parsed:
        return []
    signature = tuple(parsed)
    if signature in seen_sheets:
        return []
    seen_sheets.add(signature)
    return parsed


def readable_workbook(path: Path) -> Path:
    if path.suffix.lower() in {".docx", ".doc", ".csv"}:
        return path
    from python_calamine import CalamineWorkbook
    try:
        CalamineWorkbook.from_path(str(path))
        return path
    except OSError:
        pass
    encoded = os.fsencode(path)
    suffix = path.suffix.lower() if path.suffix.isascii() else ".bin"
    cache = RAW / "_sheets"
    cache.mkdir(parents=True, exist_ok=True)
    dest = cache / f"sheet-{abs(hash(encoded)) % 10**12}{suffix}"
    if not dest.exists() or dest.stat().st_size == 0:
        try:
            dest.write_bytes(path.read_bytes())
        except OSError:
            with os.fdopen(os.open(encoded, os.O_RDONLY), "rb") as source, dest.open("wb") as target:
                shutil.copyfileobj(source, target)
    return dest


def sheets_in_file(path: Path, seen_sheets):
    if path.suffix.lower() == ".pdf":
        try:
            parsed = pdf_hour_rows(path)
        except Exception:
            return [], 0
        if not parsed:
            return [], 0
        kept = remember(parsed, seen_sheets)
        return ([(kept, "hours")] if kept else []), 1
    found = []
    try:
        for name, sheet in read_workbook(readable_workbook(path)):
            parsed = rows_from_sheet(sheet, path.name)
            if parsed:
                rows, mode = parsed
                found.append((name, remember(rows, seen_sheets), mode))
    except Exception:
        return [], 0
    primary = [item for item in found if "opcja" not in fold_header(item[0])]
    chosen = primary or found
    kept = [(rows, mode) for _name, rows, mode in chosen if rows]
    return kept, 1 if found else 0


def sheets_in_tree(path: Path, seen_sheets):
    kept = []
    opened = 0
    for file in path.rglob("*"):
        if not file.is_file() or file.suffix.lower() not in SHEET_EXT:
            continue
        parsed, count = sheets_in_file(file, seen_sheets)
        opened += count
        kept.extend(parsed)
    return kept, opened


def safe_name(document_id: str, document: dict) -> str:
    suffix = extension_of(document) or ".bin"
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", document_id)[:120]
    return stem + suffix


def download_document(tender_id: str, document: dict) -> Path:
    dest = RAW / tender_id / safe_name(document["objectId"], document)
    if dest.exists() and dest.stat().st_size > 0:
        return dest
    url = DOWNLOAD + "/" + urllib.parse.quote(tender_id) + "/" + urllib.parse.quote(document["objectId"])
    request(url, dest)
    return dest


def process_tender(tender, proceeding_index: int | None) -> dict:
    tender_id = tender["objectId"]
    outcome = {
        "tender_id": tender_id,
        "organization": tender.get("organizationName") or "",
        "title": tender.get("title") or "",
        "initiation_date": (tender.get("initiationDate") or "")[:10],
        "proceeding_index": proceeding_index,
        "rows": 0,
        "reason": None,
        "files": 0,
    }
    state_path = ACTIVE_STATE / f"{re.sub(r'[^A-Za-z0-9._-]+', '_', tender_id)}.json"
    if state_path.exists():
        return json.loads(state_path.read_text())
    if proceeding_index is None:
        outcome["reason"] = "unmatched"
        write_state(state_path, outcome, [])
        return outcome
    try:
        documents = list_documents(tender_id)
    except Exception as error:
        outcome["reason"] = "http_error"
        outcome["detail"] = str(error)
        write_state(state_path, outcome, [])
        return outcome
    published = [item for item in documents if item.get("tenderDocumentState") == "Published"]
    candidates = [item for item in published if extension_of(item) in CANDIDATE_EXT]
    office = [item for item in published if extension_of(item) == ".pdf"]
    outcome["files"] = len(candidates)
    if not candidates:
        outcome["reason"] = "pdf_only" if office or published else "no_candidate"
        write_state(state_path, outcome, [])
        return outcome
    collected = []
    hour_rows = []
    unit_rows = []
    opened = 0
    saw_archive_error = False
    saw_nested = False
    saw_http = False
    seen_sheets = set()
    with ThreadPoolExecutor(max_workers=2) as pool:
        futures = {pool.submit(download_document, tender_id, item): item for item in candidates}
        downloaded = []
        for future in as_completed(futures):
            try:
                downloaded.append(future.result())
            except Exception:
                saw_http = True
    for path in downloaded:
        suffix = path.suffix.lower()
        try:
            if suffix in ARCHIVE_EXT:
                extract_dir = path.with_suffix("")
                if extract_dir.exists():
                    shutil.rmtree(extract_dir)
                status = extract_archives(path, extract_dir)
                parsed, count = sheets_in_tree(extract_dir, seen_sheets)
                opened += count
                for rows, mode in parsed:
                    (hour_rows if mode == "hours" else unit_rows).extend(rows)
                if count == 0 and status == "archive_error":
                    saw_archive_error = True
                elif count == 0 and status == "nested_limit":
                    saw_nested = True
            elif suffix in SHEET_EXT:
                parsed, count = sheets_in_file(path, seen_sheets)
                opened += count
                for rows, mode in parsed:
                    (hour_rows if mode == "hours" else unit_rows).extend(rows)
        except Exception:
            saw_archive_error = True
    collected = hour_rows or unit_rows
    outcome["located"] = any(len(item) >= 4 and (item[2] or item[3]) for item in collected)
    if collected and proceeding_index is not None:
        outcome["rows"] = len(collected)
        outcome["reason"] = None
        write_state(state_path, outcome, collected)
        return outcome
    if saw_http and opened == 0:
        outcome["reason"] = "http_error"
    elif saw_nested:
        outcome["reason"] = "nested_limit"
    elif opened:
        outcome["reason"] = "rejected_no_column"
    elif saw_archive_error:
        outcome["reason"] = "archive_error"
    elif office or any(extension_of(item) in ARCHIVE_EXT for item in candidates):
        outcome["reason"] = "pdf_only"
    else:
        outcome["reason"] = "no_candidate"
    write_state(state_path, outcome, [])
    return outcome


def write_state(path: Path, outcome: dict, rows: list) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = dict(outcome)
    payload["parsed"] = rows
    path.write_text(json.dumps(payload, ensure_ascii=False))


def missing_tenders(meta, has_rows, by_key, by_title):
    processed_keys = set()
    for index, item in enumerate(meta["proceedings"]):
        if index not in has_rows:
            continue
        processed_keys.add((fold_key(item[0]), fold_key(item[2]), (item[4] or "")[:10]))
    chosen = []
    for tender in search_tenders():
        key = (
            fold_key(tender.get("organizationName")),
            fold_key(tender.get("title")),
            (tender.get("initiationDate") or "")[:10],
        )
        if key in processed_keys:
            continue
        index = find_index(tender, meta["proceedings"], has_rows, by_key, by_title)
        chosen.append((tender, index))
    return chosen


def baseline(meta):
    hours = 0.0
    count = 0
    proceedings = set()
    for name in meta["parts"]:
        for row in json.loads((WEB / name).read_text()):
            count += 1
            proceedings.add(row[0])
            if row[2] is not None:
                hours += row[2]
    return {"rows": count, "proceedings": len(proceedings), "hours": round(hours, 2), "parts": list(meta["parts"]), "codes": len(meta["codes"])}


def merge(meta):
    if not BASE.exists():
        BASE.write_text(json.dumps({
            "parts": meta["parts"],
            "code_count": len(meta["codes"]),
        }))
    base = json.loads(BASE.read_text())
    meta["parts"] = list(base["parts"])
    meta["codes"] = meta["codes"][:base["code_count"]]
    for path in WEB.glob("snapshot-rows-*.json"):
        if path.name not in meta["parts"]:
            path.unlink()
    code_index = {code: index for index, code in enumerate(meta["codes"])}
    parsed_rows = []
    for path in sorted(STATE.glob("*.json")):
        payload = json.loads(path.read_text())
        proceeding = payload.get("proceeding_index")
        if proceeding is None:
            continue
        for code, hours in payload.get("parsed") or []:
            if code not in code_index:
                code_index[code] = len(meta["codes"])
                meta["codes"].append(code)
            parsed_rows.append([proceeding, code_index[code], hours])
    chunk = 20000
    new_parts = []
    for offset in range(0, len(parsed_rows), chunk):
        number = 13 + len(new_parts)
        name = f"snapshot-rows-{number:02d}.json"
        (WEB / name).write_text(json.dumps(parsed_rows[offset:offset + chunk], ensure_ascii=False))
        new_parts.append(name)
    meta["parts"] = list(base["parts"]) + new_parts
    (WEB / "snapshot-meta.json").write_text(json.dumps(meta, ensure_ascii=False))
    return len(parsed_rows), new_parts


def dictionary(values):
    lookup = {"": 0}
    items = [""]
    for value in values:
        text = value or ""
        if text not in lookup:
            lookup[text] = len(items)
            items.append(text)
    return items, lookup


def merge_locations(meta):
    old_rows = []
    old_hours = {}
    for name in list(meta["parts"]):
        for row in json.loads((WEB / name).read_text()):
            old_rows.append(row)
            old_hours[row[0]] = old_hours.get(row[0], 0.0) + (row[2] or 0)
    located = {}
    for path in sorted(STATE_LOC.glob("*.json")):
        payload = json.loads(path.read_text())
        if not payload.get("located"):
            continue
        index = payload.get("proceeding_index")
        parsed = payload.get("parsed") or []
        if index is None or not parsed:
            continue
        current = located.get(index)
        if current is None or len(parsed) > len(current):
            located[index] = parsed
    kept = [row for row in old_rows if row[0] not in located]
    code_index = {code: index for index, code in enumerate(meta["codes"])}
    forestries, forest_index = dictionary(item[2] for rows in located.values() for item in rows)
    addresses, address_index = dictionary(item[3] for rows in located.values() for item in rows)
    packages, package_index = dictionary(item[4] for rows in located.values() for item in rows)
    added = []
    for index, parsed in sorted(located.items()):
        for item in parsed:
            code = item[0] or ""
            if code not in code_index:
                code_index[code] = len(meta["codes"])
                meta["codes"].append(code)
            added.append([
                index,
                code_index[code],
                item[1],
                forest_index.get(item[2] or "", 0),
                address_index.get(item[3] or "", 0),
                package_index.get(item[4] or "", 0),
            ])
    combined = kept + added
    kept_hours = {}
    for row in kept:
        kept_hours[row[0]] = kept_hours.get(row[0], 0.0) + (row[2] or 0)
    drifted = [
        index for index, hours in old_hours.items()
        if index not in located and abs(kept_hours.get(index, 0.0) - hours) > 0.01
    ]
    if drifted:
        raise SystemExit(f"hour sum changed for {len(drifted)} untouched proceedings")
    names = []
    for offset in range(0, len(combined), 20000):
        name = f"snapshot-rows-{len(names):02d}.json"
        (WEB / name).write_text(json.dumps(combined[offset:offset + 20000], ensure_ascii=False))
        names.append(name)
    for path in WEB.glob("snapshot-rows-*.json"):
        if path.name not in names:
            path.unlink()
    meta["parts"] = names
    meta["forestries"] = forestries
    meta["addresses"] = addresses
    meta["packages"] = packages
    (WEB / "snapshot-meta.json").write_text(json.dumps(meta, ensure_ascii=False))
    return {
        "replaced": len(located),
        "added_rows": len(added),
        "kept_rows": len(kept),
        "parts": names,
    }


def write_audit(outcomes):
    AUDIT.parent.mkdir(parents=True, exist_ok=True)
    with AUDIT.open("w") as handle:
        for outcome in outcomes:
            public = {key: value for key, value in outcome.items() if key != "parsed"}
            handle.write(json.dumps(public, ensure_ascii=False) + "\n")


def parse_local_directory(directory: Path):
    hour_rows = []
    unit_rows = []
    seen_sheets = set()
    if not directory.is_dir():
        return None
    for path in sorted(directory.iterdir(), key=lambda item: item.name):
        if not path.is_file():
            continue
        suffix = path.suffix.lower()
        try:
            if suffix in ARCHIVE_EXT:
                extract_dir = path.with_suffix("")
                if not extract_dir.exists():
                    extract_archives(path, extract_dir)
                if not extract_dir.exists():
                    continue
                parsed, _count = sheets_in_tree(extract_dir, seen_sheets)
            elif suffix in SHEET_EXT:
                parsed, _count = sheets_in_file(path, seen_sheets)
            else:
                continue
            for rows, mode in parsed:
                (hour_rows if mode == "hours" else unit_rows).extend(rows)
        except Exception:
            continue
    return hour_rows or unit_rows


def row_identity(item):
    code = item[0] if len(item) else ""
    forest = item[2] if len(item) > 2 else ""
    address = item[3] if len(item) > 3 else ""
    package = item[4] if len(item) > 4 else ""
    return (code or "", forest or "", address or "", package or "")


def same_hours(left, right) -> bool:
    if left is None or right is None:
        return left is right
    return abs(float(left) - float(right)) <= 0.001


def decoded_identity(meta, row):
    code = meta["codes"][row[1]] if row[1] < len(meta["codes"]) else ""
    if len(row) < 6:
        return (code or "", "", "", "")
    forestries = meta.get("forestries") or [""]
    addresses = meta.get("addresses") or [""]
    packages = meta.get("packages") or [""]
    forest = forestries[row[3]] if row[3] < len(forestries) else ""
    address = addresses[row[4]] if row[4] < len(addresses) else ""
    package = packages[row[5]] if row[5] < len(packages) else ""
    return (code or "", forest or "", address or "", package or "")


def _parse_state_file(path_str):
    path = Path(path_str)
    payload = json.loads(path.read_text())
    tender_id = payload.get("tender_id") or ""
    directory = RAW / tender_id
    if not directory.is_dir():
        return path_str, None
    fresh = parse_local_directory(directory)
    return path_str, [list(item) for item in fresh] if fresh else []


def reparse_local():
    meta = json.loads((WEB / "snapshot-meta.json").read_text())
    parts = []
    for name in meta["parts"]:
        parts.append(json.loads((WEB / name).read_text()))
    by_proceeding = defaultdict(list)
    for part_index, rows in enumerate(parts):
        for row_index, row in enumerate(rows):
            by_proceeding[row[0]].append((part_index, row_index, row))
    changed_rows = 0
    updated_proceedings = 0
    skipped = 0
    missing_raw = 0
    state_files = sorted(STATE_LOC.glob("*.json"))
    total = len(state_files)
    with ThreadPoolExecutor(max_workers=4) as pool:
        futures = {pool.submit(_parse_state_file, str(path)): path for path in state_files}
        finished = 0
        for future in as_completed(futures):
            finished += 1
            path_str, fresh = future.result()
            number = finished
            path = Path(path_str)
            payload = json.loads(path.read_text())
            tender_id = payload.get("tender_id") or ""
            if fresh is None:
                missing_raw += 1
                continue
            old = payload.get("parsed") or []
            if not fresh or len(fresh) != len(old):
                skipped += 1
                print(f"{number}/{total} skip {tender_id[:18]} old={len(old)} new={0 if not fresh else len(fresh)}", flush=True)
                continue
            if any(row_identity(left) != row_identity(right) for left, right in zip(old, fresh)):
                skipped += 1
                print(f"{number}/{total} unaligned {tender_id[:18]}", flush=True)
                continue
            hour_changes = [
                (index, item[1])
                for index, (left, item) in enumerate(zip(old, fresh))
                if not same_hours(left[1], item[1])
            ]
            if not hour_changes:
                if number % 25 == 0:
                    print(f"{number}/{total} unchanged", flush=True)
                continue
            index = payload.get("proceeding_index")
            current = by_proceeding.get(index) or []
            if index is None or len(current) != len(fresh):
                skipped += 1
                print(f"{number}/{total} snapshot mismatch {tender_id[:18]}", flush=True)
                continue
            if any(decoded_identity(meta, row) != row_identity(item) for (_part, _at, row), item in zip(current, fresh)):
                skipped += 1
                print(f"{number}/{total} snapshot identity {tender_id[:18]}", flush=True)
                continue
            for change_at, hours in hour_changes:
                part_index, row_index, row = current[change_at]
                row[2] = hours
                parts[part_index][row_index] = row
            payload["parsed"] = [list(item) for item in fresh]
            path.write_text(json.dumps(payload, ensure_ascii=False))
            changed_rows += len(hour_changes)
            updated_proceedings += 1
            print(f"{number}/{total} changed {len(hour_changes)} {payload.get('organization','')[:40]}", flush=True)
    if changed_rows:
        for name, rows in zip(meta["parts"], parts):
            (WEB / name).write_text(json.dumps(rows, ensure_ascii=False))
    return {
        "changed_rows": changed_rows,
        "updated_proceedings": updated_proceedings,
        "skipped": skipped,
        "missing_raw": missing_raw,
        "state_files": total,
    }


def write_audit_from_state():
    outcomes = []
    for path in sorted(STATE.glob("*.json")):
        outcomes.append(json.loads(path.read_text()))
    write_audit(outcomes)
    return outcomes


def main():
    global ACTIVE_STATE
    parser = argparse.ArgumentParser()
    parser.add_argument("--max", type=int, default=0)
    parser.add_argument("--merge", action="store_true")
    parser.add_argument("--locations", action="store_true")
    parser.add_argument("--reparse-local", action="store_true")
    args = parser.parse_args()
    if args.reparse_local:
        print("reparsed", reparse_local(), flush=True)
        return
    STATE.mkdir(parents=True, exist_ok=True)
    meta, has_rows, by_key, by_title = load_catalog()
    before = baseline(meta)
    print("baseline", before, flush=True)
    if args.locations:
        ACTIVE_STATE = STATE_LOC
        STATE_LOC.mkdir(parents=True, exist_ok=True)
        gap = all_tenders(meta, by_key, by_title)
    else:
        gap = missing_tenders(meta, has_rows, by_key, by_title)
    print("gap", len(gap), flush=True)
    if args.max:
        gap = gap[:args.max]
    outcomes = []
    for number, (tender, index) in enumerate(gap, start=1):
        outcome = process_tender(tender, index)
        outcomes.append(outcome)
        print(
            f"{number}/{len(gap)} rows={outcome['rows']} located={outcome.get('located')} "
            f"reason={outcome['reason']} {outcome['organization'][:40]}",
            flush=True,
        )
    if args.locations:
        located = sum(1 for item in outcomes if item.get("located"))
        print("visited", len(outcomes), "located", located, flush=True)
        if args.merge and args.max == 0:
            print("merged", merge_locations(meta), flush=True)
        return
    outcomes = write_audit_from_state()
    done = [item for item in outcomes if item.get("rows") or item.get("reason")]
    print("audited", len(done), "with_rows", sum(1 for item in outcomes if item["rows"]), flush=True)
    if args.merge and (args.max == 0):
        added, parts = merge(meta)
        print("merged_rows", added, "parts", parts, flush=True)


if __name__ == "__main__":
    main()
