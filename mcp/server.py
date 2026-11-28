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


def matching(tekst: str, data_od: str, data_do: str) -> list[int]:
    needle = fold(tekst)
    found = []
    for index, item in enumerate(SNAPSHOT.proceedings):
        published = item[4] or ""
        if (data_od or data_do) and not published:
            continue
        if data_od and published < data_od:
            continue
        if data_do and published > data_do:
            continue
        if needle:
            haystack = fold(" ".join(str(item[i] or "") for i in (0, 1, 2)))
            if needle not in haystack:
                continue
        found.append(index)
    return found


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


@server.tool(description="Szuka postępowań po organizacji, mieście albo tytule. Zwraca sumę godzin i liczbę pustych komórek.")
def szukaj(tekst: str = "", data_od: str = "", data_do: str = "", limit: int = 20) -> dict:
    ensure()
    if not fold(tekst) and not data_od and not data_do:
        return {"blad": "Podaj tekst albo zakres dat publikacji (RRRR-MM-DD)."}
    indexes = matching(tekst, data_od, data_do)
    page = indexes[: clamp(limit, SEARCH_LIMIT)]
    return {
        "dopasowane": len(indexes),
        "zwrocone": len(page),
        "postepowania": [proceeding_view(index, SNAPSHOT.by_proc.get(index, [])) for index in page],
    }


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
        indexes = matching(tekst, "", "")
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


@server.tool(description="Suma godzin dla filtra szukaj. Puste komórki nie wchodzą do sumy i są policzone osobno.")
def suma(tekst: str = "", data_od: str = "", data_do: str = "") -> dict:
    ensure()
    if not fold(tekst) and not data_od and not data_do:
        return {"blad": "Podaj tekst albo zakres dat publikacji (RRRR-MM-DD)."}
    indexes = matching(tekst, data_od, data_do)
    hours = 0.0
    rows = 0
    empty = 0
    for index in indexes:
        for row in SNAPSHOT.by_proc.get(index, []):
            rows += 1
            if row[2] is None:
                empty += 1
            else:
                hours += row[2]
    return {
        "dopasowane_postepowania": len(indexes),
        "wiersze": rows,
        "suma_godzin": round(hours, 2),
        "puste_godziny": empty,
    }


def main() -> None:
    server.run(transport="stdio")


if __name__ == "__main__":
    main()
