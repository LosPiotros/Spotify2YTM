# Praca nad kodem (dla programistów)

Jak zbudowany jest program, jak go testować i jakich zasad się trzymać.

## Środowisko
- Windows 11, **Python 3.14** (na nim testowane).
- Wszystko w izolowanym `.venv` w folderze projektu, nic globalnie:
  ```bat
  py -3.14 -m venv .venv
  .venv\Scripts\python -m pip install -r requirements-dev.txt
  ```
  `requirements.txt` to tylko zależności programu (instaluje je `start.bat`), a `requirements-dev.txt` dodaje
  narzędzia: Ruff, Coverage, Bandit, pip-audit, Hypothesis. Użytkownik programu ich nie potrzebuje.
- `ytmusicapi` jest przypięte do sprawdzonej wersji (`==1.12.5`), bo zmiany po stronie YouTube często psują
  nowe wersje. Aktualizacja: zmień wersję, uruchom `check.bat`, dry run (tylko dopasowanie), potem mały
  prawdziwy transfer.
- Opcjonalne, osobno (nie w `.venv`):
  - Gitleaks: `winget install Gitleaks.Gitleaks`
  - Desloppify: `uv tool install "desloppify[full]"` (uv sam użyje Pythona 3.13, który Desloppify wspiera)

## Kontrola jakości
| Polecenie | Co robi |
|---|---|
| `check.bat` | wszystko: Ruff (lint + format), testy z pokryciem, Bandit, pip-audit, Gitleaks, Desloppify |
| `check.bat --fast` | bez pip-audit (internet), Gitleaks i Desloppify |
| `.venv\Scripts\python -m unittest discover -s tests` | same testy |
| `.venv\Scripts\python -m unittest tests.test_i18n -v` | kompletność tłumaczeń (6 języków) |
| `.venv\Scripts\ruff format s2y tests tools main.py` | formatowanie (styl cudzysłowów jest zachowany) |
| `set HYPOTHESIS_PROFILE=deep` przed testami | długi przebieg testów losowych (1500–3000 przypadków) |
| `.venv\Scripts\python tools\matcher_report.py --corpus` | jakość dopasowań na publicznym zestawie regresyjnym |
| `.venv\Scripts\python tools\matcher_report.py [--details]` | jakość dopasowań na **Twojej** lokalnej bazie (tylko odczyt, tylko liczby; `--details` wypisuje tytuły na ekran) |
| `.venv\Scripts\python tools\benchmark.py [--gui]` | wydajność na dużej sztucznej bibliotece |
| `.venv\Scripts\python tools\demo_screenshots.py en` | zrzuty ekranu do README z trybu demo (sztuczna biblioteka i konta, osobny pusty folder danych); potem `tools\make_readme_art.py` składa baner i kolaż języków. Wymaga `pip install pillow` (celowo poza requirements-dev: Pillow 13.0.0 ma zgłoszoną podatność bez poprawki; te skrypty nie używają podatnej funkcji) |

Brakujące narzędzie opcjonalne jest zgłaszane, a jego krok pominięty; program działa bez niego.

## Testy
Wszystkie testy działają **offline**: Spotify i YouTube są podrobione, baza i pliki powstają w folderach
tymczasowych. Testy nie czytają ani nie zmieniają danych w `%APPDATA%\Spotify2YTM` i nie łączą się z kontem.

| Plik | Zakres |
|---|---|
| `test_core.py` | ocena dopasowań, regresje z żywych danych, przepływ silnika, DPAPI |
| `test_matcher_regression.py` + `matcher_corpus.py` | zestaw regresyjny: podobne tytuły, wielu wykonawców, cover/remix/live/karaoke/sped up, wersje albumowe i radiowe, błędne metadane, uploady fanów, brak ISRC |
| `test_properties.py` | Hypothesis: reguły matchera dla dowolnych tytułów i wykonawców |
| `test_resilience.py` | awaria w każdym momencie zapisu (proces, sieć, wygasła sesja, SQLite), pauza, stop, wznowienie po zamknięciu, duplikaty, kolejność; Hypothesis: losowe playlisty i losowy moment awarii |
| `test_spotify_client.py` | paginacja (także Hypothesis), 429, 401, odświeżanie tokenu, błędy sieci |
| `test_ytm_backend.py` | bezpieczne ponawianie zapisów, wygaśnięcie sesji |
| `test_browser_session.py` | import sesji z Firefoksa na sztucznym `cookies.sqlite` |
| `test_backup.py` | kopia bazy (WAL), walidacja, przywracanie, ochrona przed nadpisaniem |
| `test_logging.py` | maskowanie sekretów w logu, rotacja |
| `test_i18n.py` | każdy tekst w 6 językach, zgodne `{placeholdery}` |

Zmiana w matcherze: dodaj przypadek do `matcher_corpus.py` albo test do `MatcherScoring`, sprawdź na żywej
wyszukiwarce, podbij `matcher.MATCHER_VERSION`.

## CI (GitHub Actions)
`.github/workflows/ci.yml` uruchamia na Windows: instalację Pythona 3.14 i zależności, Ruff (lint i format),
testy i18n, wszystkie testy z pokryciem, Bandit i pip-audit. Zacznie działać po opublikowaniu repozytorium.
Gitleaks i Desloppify zostają lokalne (`check.bat`).

## GUI
Automatyczne testy GUI (np. pywinauto) nie są dodane: logika jest testowana bez okna, a widok sprawdzany
zrzutami ekranu. Playwright nie dotyczy CustomTkinter.

## Budowa programu

```
main.py                    → s2y.cli.main(): bez argumentów kreator, --classic stary GUI, podkomendy CLI
start.bat                  → tworzy .venv, instaluje requirements, uruchamia pythonw main.py
s2y/
  config.py                ścieżki (%APPDATA%\Spotify2YTM) i dataclass Settings (settings.json)
  secure_store.py          DPAPI save/load/delete_secret
  oauth.py                 PKCE + jednorazowy serwer HTTP na 127.0.0.1 (sprawdza state, timeout 5 min)
  spotify_client.py        odczyt Spotify: paginacja, refresh tokenu, obsługa 429 Retry-After, 5xx backoff
  models.py                Track, Playlist, Album, Artist, Candidate
  matcher.py               ★ dopasowywanie (sekcja 5)
  backup.py                kopia bazy (SQLite Backup API), walidacja, przywracanie z kopią bezpieczeństwa
  redact.py                maskowanie tokenów, cookies, SAPISID i nagłówków w każdej linii logu
  db.py                    SQLite (WAL, RLock): tracks, matches, playlists, playlist_tracks, written, kv, runs
  transfer.py              TransferEngine: fetch → match → write; pause/resume/stop; zdarzenia do GUI
  library_tools.py         eksport JSON/CSV (UTF-8 BOM, ;), porównanie bibliotek, statystyki
  scheduler.py             schtasks /Create|/Delete|/Query "Spotify2YTM sync liked"
  i18n.py, locales.py      tłumaczenia
  wizard.py                główny GUI (CustomTkinter)
  gui.py                   widok zaawansowany (Tkinter/ttk), też parse_video_id()
  cli.py                   argparse + _fix_streams() (pythonw nie ma stdout, konsola cp1252)
  youtube/
    base.py                interfejs YouTubeBackend + wyjątki YouTubeError, QuotaExceeded
    ytm_backend.py         ytmusicapi: connect_with_headers, connect_from_firefox, playlisty, like, albumy, artyści
    data_api_backend.py    YouTube Data API v3 + licznik quota (dzień liczony jako UTC−8)
tools/                     check.py (kontrola jakości), matcher_report.py, benchmark.py, build_exe.py,
                           demo_screenshots.py + make_readme_art.py (obrazki do README)
assets/                    ikona programu
```

### Przepływ silnika (`transfer.py`)
1. **Pobranie z Spotify:** `load_playlist` korzysta z cache, jeśli `snapshot_id` z Spotify jest taki sam jak zapisany
   (`fetched_snapshot`). `load_liked` zapisuje kolejność w `kv["liked_ids"]`.
2. **Dopasowanie:** każdy unikalny utwór jest wyszukiwany raz, wynik ląduje w `matches`. Statusy: `auto`, `manual`
   (zatwierdzone), `review`, `notfound`, `rejected`. Status `notfound` ponawia się automatycznie, dopóki `attempts < search_retries` (3).
3. **Zapis:**
   - `ensure_playlist` używa zapisanego `yt_playlist_id`, potem szuka playlisty o tej samej nazwie na YT, a jeśli jej nie ma, tworzy nową;
   - dodaje tylko brakujące utwory (porównanie liczności przez Counter, więc działa też z duplikatami), w paczkach po 25;
   - każda paczka trafia do `written`, co daje wznowienie po przerwie bez duplikatów;
   - na koniec `fix_order()`: jeśli dopisano utwory do istniejącej playlisty, program przesuwa je na pozycje ze Spotify
     (ytmusicapi `edit_playlist(moveItem=(setVideoId, successorSetVideoId))`, Data API `playlistItems.update position`).
   - Liked Songs w trybie `like` są lajkowane **od najstarszego**, żeby „ostatnio polubione” w YT Music miało tę samą kolejność co w Spotify.
4. Kontrola: `checkpoint()` między operacjami obsługuje pauzę (Event) i stop (wyjątek `Stopped`). `QuotaExceeded` kończy
   przebieg statusem `quota`. Podsumowanie trafia do tabeli `runs`.

Zdarzenia dla GUI: `log`, `progress(phase,current,total,label)`, `stats`, `match`, `state`, `done(summary)`.
GUI odbiera je przez `queue.Queue` sprawdzaną co 100 ms. Wszystkie wywołania sieciowe idą w wątkach (`bg()`).

## Plik .exe (Release)
```bat
.venv\Scripts\python -m pip install pyinstaller
.venv\Scripts\python tools\build_exe.py
```
Wynik: `dist\Spotify2YTM.exe` (jeden plik, bez okna konsoli, z ikoną i numerem wersji z `s2y/__init__.py`).
Ten sam plik obsługuje też polecenia wiersza poleceń (`Spotify2YTM.exe status`, `transfer --all` itd.) i codzienną
synchronizację z Harmonogramu zadań. Plik nie jest podpisany cyfrowo, więc Windows SmartScreen przy pierwszym
uruchomieniu może pokazać ostrzeżenie (*Więcej informacji → Uruchom mimo to*).

## Zasady
- Każdy tekst widoczny dla użytkownika: `_("polski tekst")` albo `tr("tekst {x}", x=...)` i tłumaczenia w
  `s2y/locales.py` dla en, de, es, fr, uk (`tests/test_i18n.py` pilnuje kompletności). Nie nazywaj zmiennej `_` ani `tr`.
- Zmiany w matcherze: test regresyjny w `MatcherScoring`/`tests/matcher_corpus.py`, sprawdzenie na żywym wyszukiwaniu
  i podbicie `matcher.MATCHER_VERSION`, żeby automatyczne decyzje w bazie zostały przeliczone (ręczne nigdy nie są).
- Żadnych danych osobistych w folderze projektu: dane w `config.DATA_DIR` (`%APPDATA%\Spotify2YTM`), sekrety tylko
  przez `secure_store` (DPAPI).
- Nowy backend YouTube implementuje `YouTubeBackend` (`s2y/youtube/base.py`) i trafia do `make_backend()`.
- Zapisy na prawdziwym koncie testuj na małej, nowej playliście; dopasowanie bez zapisu to
  `TransferEngine(..., backend=None)` z `mode="match"`.
