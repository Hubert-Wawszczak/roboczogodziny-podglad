"""Lokalny serwer MCP nad zrzutem roboczogodzin. Transport: stdio."""

from __future__ import annotations

import json
import unicodedata
from contextlib import asynccontextmanager
from pathlib import Path

from mcp.server.mcpserver import MCPServer

ROOT = Path(__file__).resolve().parents[1]
DATA = ROOT / "web" / "data"
SEARCH_LIMIT = 50
ROW_LIMIT = 100


def fold(value) -> str:
    text = unicodedata.normalize("NFKD", "" if value is None else str(value))
    text = "".join(ch for ch in text if not unicodedata.combining(ch))
    text = text.casefold().replace("ł", "l")
    for mark in ("_", "-", "."):
        text = text.replace(mark, " ")
    return " ".join(text.replace("\u00a0", " ").split())


class Snapshot:
    def __init__(self) -> None:
        self.ready = False
        self.phrase = ""
        self.stamp = ""
        self.proceedings: list = []
        self.codes: list = []
        self.forestries: list = [""]
        self.addresses: list = [""]
        self.packages: list = [""]
        self.rows: list = []
        self.by_proc: dict[int, list] = {}
        self.null_hours = 0

    def load(self) -> None:
        if self.ready:
            return
        meta = json.loads((DATA / "snapshot-meta.json").read_text())
        self.phrase = meta.get("phrase") or ""
        self.stamp = meta.get("stamp") or ""
        self.proceedings = meta["proceedings"]
        self.codes = meta["codes"]
        self.forestries = meta.get("forestries") or [""]
        self.addresses = meta.get("addresses") or [""]
        self.packages = meta.get("packages") or [""]
        rows: list = []
        for name in meta["parts"]:
            rows.extend(json.loads((DATA / name).read_text()))
        by_proc: dict[int, list] = {}
        null_hours = 0
        for row in rows:
            by_proc.setdefault(row[0], []).append(row)
            if row[2] is None:
                null_hours += 1
        self.rows = rows
        self.by_proc = by_proc
        self.null_hours = null_hours
        self.folded_codes = [fold(item) for item in self.codes]
        self.folded_forestries = [fold(item) for item in self.forestries]
        self.folded_addresses = [fold(item) for item in self.addresses]
        self.folded_packages = [fold(item) for item in self.packages]
        self.ready = True


SNAPSHOT = Snapshot()


def ensure() -> Snapshot:
    SNAPSHOT.load()
    return SNAPSHOT


def label(items: list, index) -> str:
    if index is None or not isinstance(index, int) or index < 0 or index >= len(items):
        return ""
    return items[index] or ""


def proceeding_view(index: int, rows: list) -> dict:
    item = SNAPSHOT.proceedings[index]
    hours = 0.0
    empty = 0
    for row in rows:
        if row[2] is None:
            empty += 1
        else:
            hours += row[2]
    return {
        "indeks": index,
        "organizacja": item[0],
        "miasto": item[1],
        "tytul": item[2],
        "rok": item[3],
        "publikacja": item[4] or "",
        "skladanie": item[5] or "",
        "wojewodztwo": item[6] if len(item) > 6 else "",
        "wiersze": len(rows),
        "suma_godzin": round(hours, 2),
        "puste_godziny": empty,
    }


TYPES = (
    "organizacja",
    "miejscowosc",
    "tytul",
    "wojewodztwo",
    "rok",
    "kod",
    "lesnictwo",
    "adres",
    "pakiet",
)
ROW_TYPES = frozenset({"kod", "lesnictwo", "adres", "pakiet"})
CODE_LIMIT = 30


def text_indexes(tekst: str) -> list[int]:
    needle = fold(tekst)
    found = []
    for index, item in enumerate(SNAPSHOT.proceedings):
        haystack = fold(" ".join(str(item[i] or "") for i in (0, 1, 2)))
        if needle in haystack:
            found.append(index)
    return found


def _values(raw) -> list:
    if raw is None or raw == "":
        return []
    if isinstance(raw, list):
        return raw
    return [raw]


def parse_query(tekst="", data_od="", data_do="", skladanie_od="", skladanie_do="", godziny_od=None, godziny_do=None, tylko_puste=False, filtry=None, **fields):
    collected = []
    if filtry:
        if not isinstance(filtry, list):
            return {"blad": "filtry muszą być listą."}
        for item in filtry:
            if not isinstance(item, dict) or "typ" not in item:
                return {"blad": "Każdy filtr ma typ i wartosc."}
            collected.append((item.get("typ"), item.get("wartosc")))
    for typ in TYPES:
        for value in _values(fields.get(typ)):
            collected.append((typ, value))
    if len(collected) > 20:
        return {"blad": "Najwyżej 20 filtrów."}
    pola = {typ: [] for typ in TYPES}
    for typ, value in collected:
        if typ not in pola:
            return {"blad": "Nie ma takiego typu.", "typy": list(TYPES)}
        text = "" if value is None else str(value)
        if len(text) > 200:
            return {"blad": "Wartość jest za długa."}
        needle = fold(text)
        if needle:
            pola[typ].append(needle)
    bounds = {}
    for name, raw in (("godziny_od", godziny_od), ("godziny_do", godziny_do)):
        if raw is None or raw == "":
            bounds[name] = None
            continue
        try:
            bounds[name] = float(raw)
        except (TypeError, ValueError):
            return {"blad": "Zakres godzin musi być liczbą."}
    query = {
        "tekst": fold(tekst),
        "data_od": str(data_od or ""),
        "data_do": str(data_do or ""),
        "skladanie_od": str(skladanie_od or ""),
        "skladanie_do": str(skladanie_do or ""),
        "godziny_od": bounds["godziny_od"],
        "godziny_do": bounds["godziny_do"],
        "tylko_puste": bool(tylko_puste),
        "pola": pola,
    }
    row_level = query["tylko_puste"] or query["godziny_od"] is not None or query["godziny_do"] is not None
    row_level = row_level or any(pola[typ] for typ in ROW_TYPES)
    if len(query["tekst"]) > 200:
        return {"blad": "Tekst jest za długi."}
    has_criteria = bool(query["tekst"] or query["data_od"] or query["data_do"] or query["skladanie_od"] or query["skladanie_do"] or row_level)
    has_criteria = has_criteria or any(pola[typ] for typ in TYPES)
    if not has_criteria:
        return {"blad": "Podaj tekst, filtr albo zakres dat (RRRR-MM-DD)."}
    query["wiersze"] = row_level
    return query


def _date_ok(value: str, start: str, end: str) -> bool:
    if (start or end) and not value:
        return False
    if start and value < start:
        return False
    if end and value > end:
        return False
    return True


def _any_needle(text: str, needles: list[str]) -> bool:
    return any(needle in text for needle in needles)


def proceeding_ok(item: list, query: dict) -> bool:
    if not _date_ok(item[4] or "", query["data_od"], query["data_do"]):
        return False
    if not _date_ok(item[5] or "", query["skladanie_od"], query["skladanie_do"]):
        return False
    if query["tekst"]:
        haystack = fold(" ".join(str(item[i] or "") for i in (0, 1, 2)))
        if query["tekst"] not in haystack:
            return False
    fields = {
        "organizacja": item[0],
        "miejscowosc": item[1],
        "tytul": item[2],
        "rok": item[3],
        "wojewodztwo": item[6] if len(item) > 6 else "",
    }
    for typ, needles in query["pola"].items():
        if typ in ROW_TYPES or not needles:
            continue
        if not _any_needle(fold(fields[typ]), needles):
            return False
    return True


def row_ok(row: list, query: dict) -> bool:
    indexes = {
        "kod": row[1],
        "lesnictwo": row[3] if len(row) > 3 else 0,
        "adres": row[4] if len(row) > 4 else 0,
        "pakiet": row[5] if len(row) > 5 else 0,
    }
    lists = {
        "kod": SNAPSHOT.folded_codes,
        "lesnictwo": SNAPSHOT.folded_forestries,
        "adres": SNAPSHOT.folded_addresses,
        "pakiet": SNAPSHOT.folded_packages,
    }
    for typ, needles in query["pola"].items():
        if typ not in lists or not needles:
            continue
        index = indexes[typ]
        text = lists[typ][index] if isinstance(index, int) and 0 <= index < len(lists[typ]) else ""
        if not _any_needle(text, needles):
            return False
    hours = row[2]
    if query["tylko_puste"] and hours is not None:
        return False
    if query["godziny_od"] is not None or query["godziny_do"] is not None:
        if hours is None:
            return False
        if query["godziny_od"] is not None and hours < query["godziny_od"]:
            return False
        if query["godziny_do"] is not None and hours > query["godziny_do"]:
            return False
    return True


def code_summary(counts: dict) -> dict:
    ranked = sorted(counts.items(), key=lambda item: (-item[1][1], -item[1][0], item[0]))
    codes = []
    for index, (rows, hours, empty) in ranked[:CODE_LIMIT]:
        name = SNAPSHOT.codes[index] if isinstance(index, int) and 0 <= index < len(SNAPSHOT.codes) else ""
        codes.append({
            "kod": name,
            "wiersze": rows,
            "suma_godzin": round(hours, 2),
            "puste_godziny": empty,
        })
    return {"liczba_kodow": len(counts), "kody": codes}


def _add_code(counts: dict, index: int, hours) -> None:
    slot = counts.setdefault(index, [0, 0.0, 0])
    slot[0] += 1
    if hours is None:
        slot[2] += 1
    else:
        slot[1] += hours


def search_proceedings(query: dict) -> tuple[list[dict], dict]:
    found = []
    total_rows = 0
    total_hours = 0.0
    total_empty = 0
    global_codes: dict = {}
    for index, item in enumerate(SNAPSHOT.proceedings):
        if not proceeding_ok(item, query):
            continue
        rows = SNAPSHOT.by_proc.get(index, [])
        counts: dict = {}
        matched_rows = 0
        hours = 0.0
        empty = 0
        for row in rows:
            if query["wiersze"] and not row_ok(row, query):
                continue
            matched_rows += 1
            _add_code(counts, row[1], row[2])
            _add_code(global_codes, row[1], row[2])
            if row[2] is None:
                empty += 1
            else:
                hours += row[2]
        if query["wiersze"] and matched_rows == 0:
            continue
        view = proceeding_view(index, [] if query["wiersze"] else rows)
        if query["wiersze"]:
            view["wiersze"] = matched_rows
            view["suma_godzin"] = round(hours, 2)
            view["puste_godziny"] = empty
        view.update(code_summary(counts))
        found.append(view)
        total_rows += view["wiersze"]
        total_hours += view["suma_godzin"]
        total_empty += view["puste_godziny"]
    totals = {
        "dopasowane_postepowania": len(found),
        "wiersze": total_rows,
        "suma_godzin": round(total_hours, 2),
        "puste_godziny": total_empty,
    }
    totals.update(code_summary(global_codes))
    return found, totals


def clamp(value: int, upper: int) -> int:
    if value < 1:
        return 1
    if value > upper:
        return upper
    return value


def row_view(row: list) -> dict:
    item = SNAPSHOT.proceedings[row[0]]
    code_index = row[1]
    return {
        "postepowanie": row[0],
        "organizacja": item[0],
        "tytul": item[2],
        "publikacja": item[4] or "",
        "kod": SNAPSHOT.codes[code_index] if 0 <= code_index < len(SNAPSHOT.codes) else "",
        "godziny": row[2],
        "rok": item[3],
        "lesnictwo": label(SNAPSHOT.forestries, row[3] if len(row) > 3 else 0),
        "adres": label(SNAPSHOT.addresses, row[4] if len(row) > 4 else 0),
        "pakiet": label(SNAPSHOT.packages, row[5] if len(row) > 5 else 0),
    }


@asynccontextmanager
async def lifespan(_server):
    ensure()
    yield None


server = MCPServer(
    "roboczogodziny",
    instructions=(
        "Zrzut roboczogodzin gospodarki leśnej z e-Zamówień i Platformy Zakupowej. "
        "Pusta godzina zostaje pusta: ilość wchodzi tylko wtedy, gdy w źródle w roboczogodzinach "
        "jest sama kreska, a jednostka to godzina. Hektary i sztuki nie stają się godzinami."
    ),
    lifespan=lifespan,
)


@server.tool(description="Fraza, stempel zrzutu oraz liczby postępowań, wierszy i pustych godzin.")
def info() -> dict:
    data = ensure()
    return {
        "fraza": data.phrase,
        "stempel": data.stamp,
        "postepowania": len(data.proceedings),
        "postepowania_z_wierszami": len(data.by_proc),
        "postepowania_bez_wierszy": len(data.proceedings) - len(data.by_proc),
        "wiersze": len(data.rows),
        "puste_godziny": data.null_hours,
    }


@server.tool(description="Szuka po kilku typach naraz: organizacja, miejscowosc, tytul, wojewodztwo, rok, kod, lesnictwo, adres, pakiet. Różne typy muszą pasować razem, kilka wartości jednego typu wystarczy jedna. Zwraca kody czynności.")
def szukaj(
    tekst: str = "",
    data_od: str = "",
    data_do: str = "",
    skladanie_od: str = "",
    skladanie_do: str = "",
    godziny_od: float | None = None,
    godziny_do: float | None = None,
    tylko_puste: bool = False,
    organizacja: str | list | None = None,
    miejscowosc: str | list | None = None,
    tytul: str | list | None = None,
    wojewodztwo: str | list | None = None,
    rok: str | list | None = None,
    kod: str | list | None = None,
    lesnictwo: str | list | None = None,
    adres: str | list | None = None,
    pakiet: str | list | None = None,
    filtry: list | None = None,
    limit: int = 20,
) -> dict:
    ensure()
    query = parse_query(
        tekst=tekst, data_od=data_od, data_do=data_do,
        skladanie_od=skladanie_od, skladanie_do=skladanie_do,
        godziny_od=godziny_od, godziny_do=godziny_do, tylko_puste=tylko_puste,
        filtry=filtry, organizacja=organizacja, miejscowosc=miejscowosc, tytul=tytul,
        wojewodztwo=wojewodztwo, rok=rok, kod=kod, lesnictwo=lesnictwo, adres=adres, pakiet=pakiet,
    )
    if "blad" in query:
        return query
    found, _totals = search_proceedings(query)
    page = found[: clamp(limit, SEARCH_LIMIT)]
    return {"dopasowane": len(found), "zwrocone": len(page), "postepowania": page}


@server.tool(description="Wiersze jednego postępowania albo filtra. Godzina null zostaje pusta.")
def wiersze(
    postepowanie: int | None = None,
    tekst: str = "",
    kod: str = "",
    lesnictwo: str = "",
    pakiet: str = "",
    limit: int = 50,
    offset: int = 0,
) -> dict:
    ensure()
    if postepowanie is None and not fold(tekst):
        return {"blad": "Podaj indeks postępowania albo tekst wyszukiwania."}
    if postepowanie is not None:
        if postepowanie < 0 or postepowanie >= len(SNAPSHOT.proceedings):
            return {"blad": "Nie ma postępowania o tym indeksie."}
        indexes = [postepowanie]
    else:
        indexes = text_indexes(tekst)
    wanted = set(indexes)
    code_needle = fold(kod)
    forest_needle = fold(lesnictwo)
    package_needle = fold(pakiet)
    chosen = []
    for row in SNAPSHOT.rows:
        if row[0] not in wanted:
            continue
        viewed = row_view(row)
        if code_needle and code_needle not in fold(viewed["kod"]):
            continue
        if forest_needle and forest_needle not in fold(viewed["lesnictwo"]):
            continue
        if package_needle and package_needle not in fold(viewed["pakiet"]):
            continue
        chosen.append(viewed)
    start = max(0, offset)
    size = clamp(limit, ROW_LIMIT)
    return {
        "dopasowane": len(chosen),
        "offset": start,
        "wiersze": chosen[start:start + size],
    }


@server.tool(description="Suma godzin dla tych samych filtrów co szukaj. Puste komórki nie wchodzą do sumy. Wynik zawiera kody czynności.")
def suma(
    tekst: str = "",
    data_od: str = "",
    data_do: str = "",
    skladanie_od: str = "",
    skladanie_do: str = "",
    godziny_od: float | None = None,
    godziny_do: float | None = None,
    tylko_puste: bool = False,
    organizacja: str | list | None = None,
    miejscowosc: str | list | None = None,
    tytul: str | list | None = None,
    wojewodztwo: str | list | None = None,
    rok: str | list | None = None,
    kod: str | list | None = None,
    lesnictwo: str | list | None = None,
    adres: str | list | None = None,
    pakiet: str | list | None = None,
    filtry: list | None = None,
) -> dict:
    ensure()
    query = parse_query(
        tekst=tekst, data_od=data_od, data_do=data_do,
        skladanie_od=skladanie_od, skladanie_do=skladanie_do,
        godziny_od=godziny_od, godziny_do=godziny_do, tylko_puste=tylko_puste,
        filtry=filtry, organizacja=organizacja, miejscowosc=miejscowosc, tytul=tytul,
        wojewodztwo=wojewodztwo, rok=rok, kod=kod, lesnictwo=lesnictwo, adres=adres, pakiet=pakiet,
    )
    if "blad" in query:
        return query
    _found, totals = search_proceedings(query)
    return totals


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
