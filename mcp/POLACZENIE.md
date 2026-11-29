# Podłączenie serwera do Claude

Serwer nazywa się `roboczogodziny`. Czyta zrzut z katalogu `web/data`. Pusta godzina zostaje pusta.

## Konektor HTTP

Adres konektora na żywej stronie:

```text
https://roboczogodziny.apps.grok.bot/api/mcp
```

W Claude: Dostosuj, Konektory, Dodaj konektor niestandardowy, nazwa `roboczogodziny`, uwierzytelnianie bez logowania. W Cursorze ten sam adres w `mcpServers` jako `url`. W Claude Code:

```bash
claude mcp add --transport http roboczogodziny https://roboczogodziny.apps.grok.bot/api/mcp
```

To Streamable HTTP. `POST` przyjmuje jeden komunikat JSON-RPC (`initialize`, `tools/list`, `tools/call`). `GET` zwraca 405. Narzędzia to `info`, `szukaj` i `suma`.

`szukaj` i `suma` biorą `tekst` albo listę `filtry` z polami `typ` i `wartosc`. Typy: `organizacja`, `miejscowosc`, `tytul`, `wojewodztwo`, `rok`, `kod`, `lesnictwo`, `adres`, `pakiet`. Do tego `data_od`, `data_do`, `skladanie_od`, `skladanie_do`, `godziny_od`, `godziny_do` i `tylko_puste`. Różne typy muszą pasować razem. Kilka wartości jednego typu, albo lista w polu o tej nazwie, wystarczy że pasuje jedna. Każde postępowanie w wyniku ma `kody` i `liczba_kodow`.

```json
{
  "filtry": [
    {"typ": "miejscowosc", "wartosc": "Bircza"},
    {"typ": "kod", "wartosc": "ŁR-KOSZR"},
    {"typ": "kod", "wartosc": "GODZ"}
  ]
}
```

Lokalnie ten sam adres stawia `node web/serve.mjs` na `http://127.0.0.1:8766/api/mcp`.

Katalog do API powstaje poleceniem `python3 mcp/build_index.py`. Ląduje w `web/data/api-index.json` i jest wklejany do `web/api/mcp.js`, bo funkcja hosta nie może pobrać tego pliku osobnym żądaniem.

## Proces lokalny

Lokalny proces rozmawia przez standardowe wejście i wyjście i dodatkowo ma narzędzie `wiersze`. Nie otwiera portu.

Najpierw, w katalogu repozytorium:

```bash
python3 -m pip install -r mcp/requirements.txt
```

Potrzebny jest Python 3.10 albo nowszy oraz pakiet `mcp` w wersji 2.

## Claude Code w tym repozytorium

Plik `.mcp.json` w katalogu głównym już wskazuje `mcp/server.py`. Po otwarciu projektu Claude Code pyta, czy włączyć serwer. Potem w czacie są narzędzia `info`, `szukaj`, `wiersze` i `suma`.

Poza tym katalogiem:

```bash
claude mcp add roboczogodziny -- python3 /PELNA/SCIEZKA/mcp/server.py
```

`/PELNA/SCIEZKA` zamień na katalog tego repozytorium.

## Claude Desktop

Dopisz serwer do `claude_desktop_config.json`, a potem całkowicie zamknij Claude Desktop i otwórz go ponownie.

- macOS: `~/Library/Application Support/Claude/claude_desktop_config.json`
- Windows: `%APPDATA%\Claude\claude_desktop_config.json`
- Linux: `~/.config/Claude/claude_desktop_config.json`

```json
{
  "mcpServers": {
    "roboczogodziny": {
      "command": "python3",
      "args": ["/PELNA/SCIEZKA/mcp/server.py"]
    }
  }
}
```

Jeśli w pliku są już inne serwery, dołóż tylko blok `roboczogodziny` wewnątrz `mcpServers`. `python3` musi być tym interpreterem, w którym zainstalowano pakiet `mcp`. Na Windowsie często jest to pełna ścieżka do `python.exe`.

## Sprawdzenie

W Claude zapytaj: „wywołaj info, a potem szukaj dla Bircza”. `info` podaje stempel zrzutu i liczby. `szukaj` zwraca postępowania z sumą godzin.

Pusta godzina zostaje pusta. Serwer jej nie uzupełnia.
