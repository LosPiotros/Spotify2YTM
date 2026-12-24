# Spotify → YouTube Music

Darmowe narzędzie do przenoszenia biblioteki Spotify (playlisty, **Liked Songs**, albumy,
wykonawcy) do YouTube Music. Działa lokalnie na Windows 11, w Pythonie, bez płatnych usług
i bez pośredników. To Twoja własna alternatywa dla TuneMyMusic.

- Prosty kreator w 4 krokach: połącz konta, wybierz muzykę, przenieś, sprawdź niepewne utwory.
- Języki: polski, English, Deutsch, Español, Français, Українська (wybór w lewym dolnym rogu).
- YouTube Music łączysz jednym kliknięciem przez Firefox. W innych przeglądarkach wystarczy jednorazowe skopiowanie nagłówków.


🇬🇧 [English version](../README.md)

| 1. Połącz konta | 2. Wybierz muzykę |
|---|---|
| ![Połącz konta](screenshots/pl-1-connect.png) | ![Wybierz muzykę](screenshots/pl-2-choose.png) |
| **3. Transfer na żywo** | **4. Sprawdź niepewne** |
| ![Transfer](screenshots/pl-3-transfer.png) | ![Weryfikacja](screenshots/pl-5-review.png) |

<sub>Zrzuty z trybu demonstracyjnego (`tools/demo_screenshots.py`): przykładowa biblioteka, bez prawdziwych kont.</sub>

---

## 1. Analiza techniczna (stan na grudzień 2026)

### Spotify Web API (oficjalne, darmowe)
| Funkcja | Endpoint | Uwagi |
|---|---|---|
| Playlisty | `GET /me/playlists` (50/strona) | ✔ |
| Zawartość playlisty | `GET /playlists/{id}/items` (100/strona) | stary `/tracks` usunięty w II 2026; pole `item` (stare `track` wciąż obsługiwane) |
| **Liked Songs** | `GET /me/tracks` (50/strona) | ✔ Pełna biblioteka, bez limitu liczby |
| Zapisane albumy | `GET /me/albums` | ✔ |
| Obserwowani wykonawcy | `GET /me/following?type=artist` | ✔ |

**Ograniczenia Spotify (tryb Personal / dawniej Development Mode):**
- Właściciel aplikacji developerskiej musi mieć **Spotify Premium** (reguła z lutego 2026).
  Maksymalnie 5 użytkowników na Client ID, ale do własnego użytku wystarczy 1.
- **Playlisty redakcyjne i algorytmiczne Spotify** (np. „Today's Top Hits”, Discover Weekly,
  Daily Mix) zwracają `404`. Obejście: w aplikacji Spotify zaznacz wszystkie utwory (Ctrl+A),
  wybierz „Dodaj do playlisty” → „Nowa playlista” i przenieś tę kopię.
- Pliki lokalne (local files) nie mają ID Spotify. Program i tak próbuje je znaleźć po tytule.
- Limity zapytań: program respektuje `429 Retry-After` i automatycznie ponawia.

### YouTube Music: brak oficjalnego API
Google nie udostępnia publicznego API YouTube Music. Są dwie legalne drogi i program obsługuje obie:

| | **Backend `ytmusic`** (domyślny) | **Backend `dataapi`** |
|---|---|---|
| Technologia | [ytmusicapi](https://github.com/sigma67/ytmusicapi), nieoficjalna biblioteka open source | YouTube Data API v3, oficjalne |
| Logowanie | nagłówki z **Twojej** zalogowanej przeglądarki | Google OAuth (oficjalne okno logowania) |
| Limit | brak sztywnego limitu (program sam zwalnia tempo) | **10 000 jednostek/dzień ≈ 195 dodanych utworów/dzień** |
| Playlisty | ✔ | ✔ (widoczne też w YT Music) |
| Liked Songs → „Polubione” | ✔ | ✔ (polubienie filmu) |
| Zapisywanie albumów | ✔ | ✗ (API tego nie umożliwia) |
| Subskrypcja wykonawców | ✔ | ✔ |
| Zgodność z regulaminem | szara strefa: automatyzacja Twojej własnej sesji (nic nie jest łamane ani obchodzone) | w 100% zgodne |

**Wyszukiwanie** w obu trybach używa publicznej wyszukiwarki YouTube Music, bez logowania
i bez zużywania limitu. W Data API jedno wyszukiwanie kosztuje 100 jednostek, czyli
najwyżej ok. 100 wyszukiwań dziennie, co do tego celu się nie nadaje.

**Rekomendacja:** backend `ytmusic`, bo przeniesie całą bibliotekę w jeden wieczór.
Jeśli wolisz trzymać się ściśle oficjalnych metod, wybierz `dataapi`: program przenosi wtedy
ok. 195 utworów dziennie i sam wznawia pracę następnego dnia.

### Bezpieczeństwo
- Spotify: **OAuth Authorization Code + PKCE**. Logujesz się na stronie Spotify, a program nie zna
  Twojego hasła i nie potrzebuje „client secret”.
- Google: oficjalny OAuth z przekierowaniem na `127.0.0.1`.
- Tokeny i nagłówki sesji są szyfrowane **Windows DPAPI**, przypisane do Twojego konta Windows
  (`%APPDATA%\Spotify2YTM\secrets\*.bin`). Program nigdzie nie zapisuje haseł.
- Program nie łączy się z żadnym serwerem poza Spotify i Google/YouTube.

---

## 2. Architektura

```
main.py                 punkt startowy (GUI albo CLI)
start.bat               1-klik: tworzy .venv, instaluje zależności, uruchamia GUI
s2y/
  config.py             ścieżki (%APPDATA%\Spotify2YTM) i ustawienia
  secure_store.py       szyfrowanie sekretów (Windows DPAPI)
  oauth.py              OAuth PKCE + lokalny serwer callback 127.0.0.1
  spotify_client.py     odczyt biblioteki Spotify (paginacja, refresh tokenów, 429)
  matcher.py            ★ inteligentne dopasowywanie utworów (scoring 0-100)
  db.py                 SQLite: cache dopasowań, postęp, co już zapisano
  transfer.py           silnik: pobierz → dopasuj → zapisz; pauza/wznowienie/stop
  library_tools.py      eksport JSON/CSV, porównanie bibliotek, statystyki
  youtube/
    ytm_backend.py      YouTube Music (ytmusicapi)
    data_api_backend.py YouTube Data API v3 (z licznikiem quota)
  wizard.py             główny interfejs: kreator krok po kroku (CustomTkinter)
  gui.py                widok zaawansowany (zakładki, Tkinter)
  i18n.py, locales.py   tłumaczenia (6 języków)
  scheduler.py          codzienna synchronizacja (Harmonogram zadań Windows)
  youtube/browser_session.py  logowanie jednym kliknięciem z Firefoksa
  cli.py                tryb wiersza poleceń (automatyzacja)
tests/                  testy offline (dopasowywanie, przepływ transferu, kompletność tłumaczeń)
```

**Przepływ:** Spotify → (cache SQLite) → Matcher → status `auto` / `review` / `notfound`
→ zapis na YouTube tylko zaakceptowanych utworów, w oryginalnej kolejności.
Wszystko, co trafiło już na YouTube, jest zapisywane w bazie. Dzięki temu przerwanie, awaria
czy wyczerpany limit nie powodują duplikatów, a ponowne uruchomienie zaczyna od miejsca, w którym praca stanęła.

### Jak działa dopasowywanie (`matcher.py`)
Dla każdego utworu program wykonuje do 5 zapytań (utwory, potem filmy, różne warianty
tytułu i wykonawcy) i ocenia każdego kandydata:

| Kryterium | Punkty |
|---|---|
| Podobieństwo tytułu (bez „feat.”, „(Official Video)”, „- Remastered 2011”) | do 40 |
| Zgodność wykonawcy, również kanałów „Artist - Topic” i „ArtistVEVO” | do 25 |
| Czas trwania (±2 s = 20 pkt, ponad 45 s różnicy = −15) | do 20 |
| Zgodność albumu | 5 |
| **Oficjalne audio** (ATV) +10 · **oficjalny teledysk** (OMV) +7 · upload użytkownika 0 | do 10 |
| Cover / karaoke / „made popular by” / sped up / slowed / reverb / nightcore / 8D | **−45** |
| Inna wersja: remix, live, acoustic, instrumental, demo, extended (w obie strony) | −22 |
| Remaster, radio edit, mono (miękka różnica) | −3 |
| Film z tekstem (lyrics) / visualizer | −6 |

Kolejność preferencji: oficjalny utwór > oficjalny teledysk > audio > inne.
Wersja live trafia do wersji live, a remix do remiksu.
- **≥ 80**: dodawany automatycznie
- **55–80**: **do ręcznej weryfikacji**. Utwór nie zostanie dodany, dopóki go nie zatwierdzisz.
- **< 55**: „nie znaleziono” (kandydaci są zachowani, a wyszukiwanie ponawia się automatycznie do 3 razy)

Progi zmienisz w Ustawieniach.

---

## 3. Instalacja (jednorazowo, ok. 10 min)

### 3.1 Pobranie programu
Pobierz **`Spotify2YTM.exe`** z [najnowszego wydania](https://github.com/LosPiotros/Spotify2YTM/releases/latest).
To jeden plik, niczego nie trzeba instalować. Plik nie jest podpisany cyfrowo, więc przy pierwszym uruchomieniu
Windows może pokazać „System Windows ochronił ten komputer”: kliknij **Więcej informacji → Uruchom mimo to**.

*Wolisz uruchamiać z kodu źródłowego?* Zainstaluj Pythona 3.14 z [python.org](https://www.python.org/downloads/)
(zaznacz „Add python.exe to PATH”), pobierz repozytorium (**Code → Download ZIP**), rozpakuj i kliknij dwukrotnie
`start.bat`. Za pierwszym razem zainstaluje zależności.

### 3.2 Aplikacja Spotify (darmowa, potrzebny Premium)
1. Wejdź na https://developer.spotify.com/dashboard i zaloguj się swoim kontem Spotify.
2. Kliknij **Create app**:
   - App name: `Spotify2YTM` (dowolna), Description: `personal transfer`
   - **Redirect URI:** `http://127.0.0.1:8888/callback` (dokładnie tak, potem kliknij **Add**)
   - Zaznacz **Web API**, zaakceptuj warunki i kliknij **Save**.
3. Otwórz aplikację, wejdź w **Settings** i skopiuj **Client ID**. Client Secret nie jest potrzebny.

### 3.3 Uruchomienie
Uruchom **`Spotify2YTM.exe`** (albo `start.bat`, jeśli używasz kodu źródłowego).
1. **Połącz konta**: wklej Spotify Client ID i kliknij **Połącz Spotify**. Otworzy się przeglądarka,
   w której klikasz „Zgadzam się”.
2. **YouTube Music**:
   - **Firefox** (oraz LibreWolf, Waterfox, Zen, Floorp): kliknij **Połącz przez Firefox**. Program
     odczyta z Twojego profilu Firefoksa wyłącznie ciasteczka `youtube.com` i od razu je zaszyfruje.
   - **Chrome, Edge, Brave, Opera**: kliknij „Używasz Chrome, Edge lub innej przeglądarki?” i wykonaj
     5 kroków z okienka (F12, Network, `browse`, Copy request headers, wklej).

   *Dlaczego Chrome nie ma przycisku „jednym kliknięciem”?* Od 2024 roku przeglądarki oparte na Chromium
   szyfrują ciasteczka mechanizmem App-Bound Encryption, który chroni przed programami kradnącymi sesje.
   Obejście go byłoby łamaniem zabezpieczenia, więc program tego nie robi. Ręczna metoda działa wszędzie.
3. **Wybierz muzykę**: zaznacz polubione utwory, playlisty, albumy lub wykonawców i kliknij **Przenieś**.
4. **Do sprawdzenia**: przy każdym niepewnym utworze wybierz właściwą wersję (możesz ją odsłuchać),
   pomiń utwór albo wklej własny link. Potem kliknij **Dopisz zatwierdzone utwory**.

Sesja YouTube działa, dopóki nie wylogujesz się z YouTube w przeglądarce. Gdy wygaśnie, program
poprosi o ponowne połączenie.

### 3.4 (Opcjonalnie) backend oficjalny `dataapi`
1. Wejdź na https://console.cloud.google.com, kliknij **New Project** i nadaj mu dowolną nazwę.
2. **APIs & Services → Library**: wyszukaj **YouTube Data API v3** i kliknij **Enable**.
3. **OAuth consent screen**: wybierz External, wpisz nazwę aplikacji i swój e-mail. W sekcji
   **Test users** dodaj swój adres Gmail.
4. **Credentials → Create credentials → OAuth client ID** i jako typ wybierz **Desktop app**.
   Skopiuj Client ID i Client Secret.
5. W programie: **Ustawienia**, ustaw Backend = `dataapi`, wklej oba klucze, kliknij Zapisz,
   a potem **Connect YouTube**.

Wszystko w Google Cloud jest darmowe, podpięcie karty nie jest wymagane.

---

## 4. Użytkowanie

Kreator prowadzi krok po kroku (opis powyżej). Pozostałe funkcje są w menu **Więcej**
(lewy dolny róg): kopia zapasowa (CSV / JSON), **kopia bazy programu** (zapis i przywracanie),
porównanie bibliotek, statystyki, codzienna synchronizacja, ustawienia i **widok zaawansowany**. Widok zaawansowany to stary interfejs z zakładkami, opisany
w tabeli poniżej (`python main.py --classic`).

| Akcja (widok zaawansowany) | Gdzie |
|---|---|
| Zaznaczanie playlist | kliknij ☐ w pierwszej kolumnie (lub Spacja) |
| Przeniesienie zaznaczonych | **▶ Przenieś zaznaczone** |
| Cała biblioteka (playlisty, Liked Songs, albumy, wykonawcy) | **⏩ Transfer All** |
| Tylko polubione | **❤ Tylko Liked Songs** |
| Podgląd dopasowań bez zapisu | **🔍 Tylko dopasuj** |
| Pauza / wznowienie / zatrzymanie | **⏸ / ⏹** (postęp jest zawsze zapisywany) |
| Weryfikacja niepewnych | zakładka **Weryfikacja dopasowań**: akceptuj kandydata, odsłuchaj, wyszukaj własnym zapytaniem, wklej link, pomiń |
| Ponowne wyszukanie niedopasowanych | **Ponów wyszukiwanie wszystkich niedopasowanych** |
| Kopia zapasowa | **💾 Pobierz i zrób kopię**, potem **⬇ Eksport JSON + CSV** (`%APPDATA%\Spotify2YTM\exports`) |
| Porównanie bibliotek | zakładka **Statystyki i porównanie** |
| Auto-synchronizacja | **⏰ Codzienna synchronizacja**: zadanie w Harmonogramie zadań Windows |

**Zalecany przebieg dla dużej biblioteki:**
1. Kliknij **Transfer All**. Pewne dopasowania przejdą od razu.
2. W zakładce **Weryfikacja** przejrzyj niepewne utwory (najszybciej: „Akceptuj hurtem ≥ 70”,
   a resztę ręcznie).
3. Kliknij ponownie **Transfer All**. Zatwierdzone utwory zostaną dopisane **na właściwe miejsca**
   w playlistach (program przywraca kolejność ze Spotify), a istniejące nie zostaną zdublowane.

**Kopia bazy programu** (menu Więcej) zapisuje stan programu: pobraną bibliotekę, Twoje decyzje z weryfikacji
i to, co już przeniesiono (bez haseł i tokenów), w `%APPDATA%\Spotify2YTM\backups`. Przed przywróceniem
program sprawdza, czy kopia jest cała, i sam zapisuje kopię obecnego stanu, więc przywrócenie można cofnąć.

Liked Songs trafiają domyślnie do „Polubionych” w YT Music, dodawane od najstarszego, żeby kolejność
„ostatnio polubione” się zgadzała. W Ustawieniach możesz zamiast tego wybrać osobną playlistę.

### CLI (automatyzacja)
Z pliku .exe te same polecenia działają jako `Spotify2YTM.exe sync-liked`, `Spotify2YTM.exe transfer --all` itd.
```bat
.venv\Scripts\python main.py sync-liked              :: nowe Liked Songs i zmienione, już przeniesione playlisty
.venv\Scripts\python main.py transfer --all
.venv\Scripts\python main.py transfer -p "Moja playlista" -p "Druga"
.venv\Scripts\python main.py match --all --rematch   :: tylko dopasowanie, bez zapisu
.venv\Scripts\python main.py export | compare | status
```

---

## 5. Co jest darmowe?
Wszystko. Python, biblioteki (`requests`, `ytmusicapi`, MIT), Spotify Web API, YouTube Data API
w ramach darmowego limitu i Google Cloud bez karty kosztują 0 zł. Jedyny wymóg spoza programu
to **Spotify Premium** dla właściciela aplikacji developerskiej (zasada Spotify od lutego 2026).

## 6. Funkcje dodatkowe (zaimplementowane)
- **Cache dopasowań**: utwór obecny na 10 playlistach jest wyszukiwany tylko raz.
- **Synchronizacja przyrostowa**: niezmienione playlisty (ten sam `snapshot_id`) nie są pobierane ponownie.
- **Wykrywanie utworów, które już są na YT Music**: nic nie jest dublowane, istniejące playlisty
  o tej samej nazwie są wykorzystywane ponownie.
- **Przywracanie kolejności** po późniejszym dodaniu zweryfikowanych utworów.
- **Automatyczne ponawianie** wyszukiwań i zapytań sieciowych (backoff wykładniczy).
- **Statystyki**: skuteczność, źródła dopasowań (oficjalne audio, teledysk, upload) i historia uruchomień.
- **Eksport JSON/CSV** z linkami do YouTube, który działa też jako kopia zapasowa biblioteki Spotify.
- **Licznik quota** dla Data API: automatyczna pauza i wznowienie następnego dnia.

## 7. Ograniczenia i czego się nie da
- **Synchronizacja w drugą stronę (YT → Spotify)** nie jest zaimplementowana. Technicznie
  Spotify pozwala na zapis (`POST /playlists/{id}/items`), więc to możliwe rozszerzenie.
- **Foldery playlist Spotify** nie są dostępne w Web API, więc playlisty przenoszą się płasko.
  Możesz użyć prefiksu nazw (np. `[Rock] `).
- Playlisty redakcyjne i algorytmiczne Spotify: patrz sekcja 1 (obejście przez kopię).
- Utwory niedostępne w YouTube Music w Twoim regionie pojawią się jako „nie znaleziono”.
- Pozycje, których już nie ma w Spotify (utwór usunięty z serwisu, „martwy” wpis bez tytułu), są pomijane,
  a log podaje ich liczbę. Dlatego liczba utworów może być o kilka mniejsza niż w aplikacji Spotify.
- Upload zwykłego użytkownika (nie wykonawcy) nigdy nie jest przyjmowany automatycznie: trafia do weryfikacji.
- Konta Google z kilkoma profilami: import z Firefoksa używa pierwszego konta.

### Stan weryfikacji (24.12.2026)
| | |
|---|---|
| Sprawdzone na prawdziwym koncie | logowanie Spotify, pobranie całej biblioteki i Liked Songs, sesja YouTube Music z Firefoksa, dopasowania (2008 utworów: 95,5% automatycznie), transfer małej playlisty i polubienie 20 utworów (kolejność, nazwa, brak duplikatów, ponowne uruchomienie) |
| Tylko testy offline | pauza i wznowienie, awaria w każdym momencie zapisu (proces, sieć, sesja, błąd SQLite) i wznowienie bez duplikatów, przesuwanie kolejności w istniejącej playliście, kopia i przywracanie bazy |
| Nietestowane | backend `dataapi`, harmonogram Windows, albumy i wykonawcy |

## 8. Rozwiązywanie problemów
| Problem | Rozwiązanie |
|---|---|
| `INVALID_CLIENT: Invalid redirect URI` | w Spotify Dashboard musi być dokładnie `http://127.0.0.1:8888/callback` |
| `403` / „user not registered” przy Spotify | Dashboard → aplikacja → **User Management**: dodaj swój e-mail Spotify |
| „Port 8888 zajęty” | zmień port w Ustawieniach i w Dashboard |
| „Sesja YouTube Music wygasła” | ponownie **Connect YouTube** i wklej świeże nagłówki |
| Data API: „access_denied” | dodaj swój Gmail jako **Test user** na ekranie zgody OAuth |
| Inne | log: `%APPDATA%\Spotify2YTM\app.log` |

## 9. Prywatność i GitHub
Projekt można bezpiecznie opublikować na GitHubie, bo w folderze projektu nie ma żadnych danych osobistych.
Wszystko, co dotyczy Ciebie, program trzyma poza nim, w `%APPDATA%\Spotify2YTM\`:

| Plik | Zawartość |
|---|---|
| `settings.json` | ustawienia i Spotify Client ID |
| `secrets\*.bin` | tokeny i sesja YouTube, szyfrowane DPAPI |
| `library.sqlite3` | cache biblioteki i dopasowań |
| `backups\` | kopie bazy programu (menu Więcej → Kopia bazy programu) |
| `exports\` | eksport CSV / JSON |
| `app.log` | log programu (najwyżej 4 pliki po 1 MB; tokeny, cookies i nagłówki są w nim zawsze maskowane) |

Dodatkowo `.gitignore` blokuje przypadkowe dodanie takich plików (`*.sqlite3`, `settings.json`,
`secrets/`, `*.log`, `.env`, `headers*.txt`...). Każda osoba, która pobierze projekt z GitHuba,
tworzy własną aplikację w Spotify Dashboard i wpisuje własny Client ID.

## 10. Języki
Język zmienisz w lewym dolnym rogu okna. Przy pierwszym uruchomieniu program wybiera język systemu Windows.
Tłumaczenia są w `s2y/locales.py`. Żeby dodać nowy język, dopisz kolejny element do każdej krotki.
Test `tests/test_i18n.py` sprawdza, czy niczego nie brakuje.

## 11. Testy i kontrola jakości
Szczegóły dla programistów (środowisko, wszystkie narzędzia, CI, raporty): **[DEVELOPMENT.md](../DEVELOPMENT.md)**.
```bat
.venv\Scripts\python -m pip install -r requirements-dev.txt
check.bat            :: pełna kontrola; check.bat --fast pomija kroki wolne i wymagające internetu
```
Testy działają offline, na fałszywym Spotify i YouTube, w folderach tymczasowych: nie dotykają Twojego konta
ani danych w `%APPDATA%`.

## 12. Licencja
MIT – zobacz [LICENSE](../LICENSE). Projekt nie jest powiązany ze Spotify ani z YouTube/Google.
