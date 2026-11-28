"""Build the small catalog the hosted MCP API serves."""

from __future__ import annotations

import json
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
from server import SNAPSHOT, proceeding_view

ROOT = Path(__file__).resolve().parents[1]
DEST = ROOT / "web" / "data" / "api-index.json"


def main() -> None:
    SNAPSHOT.load()
    proceedings = [
        proceeding_view(index, SNAPSHOT.by_proc.get(index, []))
        for index in range(len(SNAPSHOT.proceedings))
    ]
    payload = {
        "fraza": SNAPSHOT.phrase,
        "stempel": SNAPSHOT.stamp,
        "postepowania": len(proceedings),
        "postepowania_z_wierszami": sum(1 for item in proceedings if item["wiersze"]),
        "postepowania_bez_wierszy": sum(1 for item in proceedings if not item["wiersze"]),
        "wiersze": len(SNAPSHOT.rows),
        "puste_godziny": SNAPSHOT.null_hours,
        "katalog": proceedings,
    }
    DEST.write_text(json.dumps(payload, ensure_ascii=False))
    print("wrote", DEST, "proceedings", len(proceedings))


if __name__ == "__main__":
    main()
