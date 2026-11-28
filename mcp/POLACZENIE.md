# Podłączenie serwera do Claude

Serwer nazywa się `roboczogodziny`. Czyta zrzut z katalogu `web/data` i rozmawia ze Claude przez standardowe wejście i wyjście. Nie otwiera portu.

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
