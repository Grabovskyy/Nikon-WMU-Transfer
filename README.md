# Nikon WMU Transfer

[English version](README.en.md)

Aplikacja desktopowa na Windows do pobierania zdjęć (JPG, NEF) i filmów (MOV) z aparatów
**Nikon przez Wi-Fi**, które korzystają z protokołu **PTP/IP** — tego samego, co oficjalna
aplikacja **Wireless Mobile Utility (WMU)**. Implementacja PTP/IP jest własna (bez libgphoto2).
Aplikacja **wyłącznie czyta** dane z aparatu — niczego nie usuwa ani nie zmienia na karcie pamięci.

Przetestowana na **Nikon D5300**. Inne modele z listy WMU powinny działać analogicznie
(patrz [Kompatybilność](#kompatybilność-aparatów)).

## Funkcje

- Automatyczne łączenie z aparatem i ponawianie po zerwaniu połączenia, czytelny wskaźnik stanu.
- Siatka miniatur ładowanych leniwie (najpierw te widoczne na ekranie), z cache na dysku.
  Lista plików pojawia się stopniowo podczas wczytywania.
- Filtry: JPG / NEF / MOV, zakres dat, „Tylko niepobrane”. Sortowanie po dacie wykonania.
- Zaznaczanie wielu plików, „Pobierz zaznaczone”, „Pobierz wszystkie nowe”.
- Pobieranie przez `GetPartialObject` w porcjach po 1 MB do pliku `.part`, wznawianie od ostatniego
  bajtu, zmiana nazwy po pobraniu całości. Istniejące pliki nigdy nie są nadpisywane
  (kolejny plik o tej samej nazwie dostaje sufiks ` (1)`, ` (2)` …).
- Data modyfikacji pobranego pliku jest ustawiana na datę wykonania zdjęcia.
- Historia pobrań w SQLite, oznaczenie pobranych plików zielonym znacznikiem na miniaturach.
- Kolejka z pauzą i anulowaniem (również pojedynczych plików), postęp pliku i całości,
  prędkość, pozostały czas.
- Wybór folderu docelowego, opcjonalne podfoldery `RRRR-MM-DD`.
- Tryb na żywo: co kilka sekund wykrywa nowe zdjęcia (oraz reaguje na zdarzenie ObjectAdded)
  i automatycznie je pobiera.
- Ciemny i jasny motyw (lub systemowy), obsługa HiDPI, skróty klawiszowe, zapamiętywanie ustawień
  i położenia okna.
- Ekran startowy z instrukcją krok po kroku, zrozumiałe komunikaty błędów — w tym o konflikcie
  adresu 192.168.1.1 z routerem.
- Log do pliku z rotacją, tryb debug (nagłówki pakietów PTP/IP w hex), przycisk „Kopiuj log”.

## Kompatybilność aparatów

Aplikacja łączy się przez **PTP/IP** tak jak **Wireless Mobile Utility**:
włączasz Wi-Fi w aparacie, łączysz PC z hotspotem (`Nikon_…`), potem pobierasz pliki.
Modele wyłącznie pod **SnapBridge** (bez WMU) **nie są obsługiwane**.

### Przetestowane

- Nikon **D5300** (wbudowane Wi-Fi)

### Powinny działać (ten sam stos Wi-Fi / WMU)

**DSLR z wbudowanym Wi-Fi:** D5500, D7200, D750

**DSLR + adapter WU-1a:** D3200, D3300, D5200, D7100, Df

**DSLR + adapter WU-1b:** D600, D610

### Możliwe (WMU, inne linie — nie testowane)

- **Nikon 1:** J3, J4, J5, S1, S2, V2, V3, AW1
- Wybrane **COOLPIX** z listy WMU (m.in. A, P330 / P520 / P530 / P600 / P610 / P7800 / P900,
  serie S / AW / L z oficjalnej listy WMU)

Filtry w UI są pod JPG / NEF / MOV (oraz NRW). Inne rozszerzenia mogą pojawić się jako „INNE”,
ale nadal da się je pobrać.

### Nieobsługiwane

Aparaty tylko pod SnapBridge, m.in. D3400, D3500, D5600, D7500, D500, D780, D850,
seria **Z** oraz nowsze modele bez WMU.

Listy oparte na dokumentacji Nikona (WMU vs SnapBridge). Handshake PTP/IP został
dopieszczony pod D5300 — na innym modelu mogą zdarzyć się drobne różnice.
Jeśli Twój model działa lub nie — zgłoś issue.

## Wymagania

- Windows 10 lub 11
- Python 3.12 (do uruchamiania ze źródeł i budowania)
- PySide6 (instalowany automatycznie z `requirements.txt`)

## Uruchomienie

Najprościej: kliknij dwukrotnie **`run.bat`**. Przy pierwszym uruchomieniu skrypt utworzy
środowisko wirtualne `.venv` i zainstaluje zależności.

Ręcznie:

```bat
py -3.12 -m venv .venv
.venv\Scripts\python -m pip install -r requirements.txt
.venv\Scripts\python main.py
```

## Budowanie pliku .exe

Uruchom **`build.bat`**. Skrypt zainstaluje PyInstaller i zbuduje pojedynczy plik
`dist\NikonWMUTransfer.exe`, który można uruchamiać bez instalowania Pythona.

## Jak połączyć aparat

1. W aparacie: **MENU → Menu ustawień → Wi-Fi → Połączenie sieciowe → Włącz**
   (lub włóż / włącz adapter **WU-1a** / **WU-1b**, jeśli aparat go wymaga).
   Aparat utworzy sieć Wi-Fi o nazwie w stylu `Nikon_WU2_…` / `Nikon_…`.
2. W Windows połącz się z tą siecią (hasło, jeśli ustawione, znajdziesz w **MENU → Wi-Fi → Ustawienia sieci**).
   Komunikat „Brak internetu” jest normalny.
3. Jeśli komputer jest jednocześnie podłączony kablem do routera o adresie 192.168.1.1, odłącz kabel
   lub wyłącz tę kartę sieciową — wiele aparatów z tej ery używa adresu **192.168.1.1**.
4. Wydłuż czas autowyłączania w aparacie i używaj naładowanego akumulatora. Nie łącz w tym czasie
   telefonu z aplikacją Wireless Mobile Utility.
5. Kliknij **Połącz** (Ctrl+K) albo poczekaj — przy włączonym automatycznym łączeniu aplikacja sama
   wykryje aparat.

## Skróty klawiszowe

| Skrót | Działanie |
|---|---|
| Ctrl+K | Połącz / rozłącz |
| F5 | Odśwież listę plików |
| Ctrl+D | Pobierz zaznaczone |
| Ctrl+Shift+D | Pobierz wszystkie nowe |
| Ctrl+P | Wstrzymaj / wznów pobieranie |
| Ctrl+Shift+X | Anuluj pobieranie |
| Ctrl+L | Tryb na żywo |
| Ctrl+A / Esc | Zaznacz wszystko / odznacz |
| Ctrl+O | Otwórz folder docelowy |
| Ctrl++ / Ctrl+- / Ctrl+kółko | Rozmiar miniatur |
| Ctrl+, | Ustawienia |
| Ctrl+H | Historia pobrań |
| Ctrl+T | Przełącz motyw |
| F12 | Diagnostyka i log |
| F1 | Lista skrótów |

## Rozwiązywanie problemów

- **„Połączenie odrzucone”** pod adresem 192.168.1.1 — prawie zawsze oznacza, że odpowiada router,
  a nie aparat. Odłącz kabel Ethernet / drugą kartę Wi-Fi i połącz się z siecią aparatu.
- **„Aparat nie odpowiada”** — sprawdź, czy komputer jest połączony z siecią `Nikon_…`
  i czy aparat nie przeszedł w stan uśpienia.
- **„Aparat odrzucił połączenie”** — aparat jest połączony z innym urządzeniem albo nie zakończył
  poprzedniej sesji. Wyłącz i włącz Wi-Fi w aparacie.
- Okno **Diagnostyka** (F12) pokazuje adresy sieciowe komputera, trasę do aparatu, ostrzeżenie
  o konflikcie podsieci i log. Przycisk **Kopiuj log** kopiuje wszystko do schowka.
- Tryb debug (Ustawienia lub Diagnostyka) zapisuje w logu nagłówki i początek każdego pakietu
  PTP/IP w postaci szesnastkowej.

## Gdzie aplikacja zapisuje dane

Katalog `%LOCALAPPDATA%\NikonWMUTransfer`:

- `settings.json` — ustawienia (w tym losowy GUID komputera, generowany raz),
- `history.sqlite3` — historia pobrań,
- `thumbs\` — cache miniatur,
- `logs\nikon_downloader.log` — log z rotacją (5 × 2 MB).

## Struktura kodu

| Moduł | Zadanie |
|---|---|
| `nikon_downloader/ptpip.py` | Transport PTP/IP: inicjalizacja kanałów, transakcje, fazy danych, Probe, zdarzenia, operacje PTP |
| `nikon_downloader/ptp_data.py` | Parsowanie DeviceInfo, ObjectInfo, stringów i tablic PTP, zdarzeń |
| `nikon_downloader/connection.py` | Wątek roboczy (jedyny właściciel gniazd), kolejka priorytetów, keepalive, ponawianie, tryb na żywo |
| `nikon_downloader/downloader.py` | Pliki `.part`, wznawianie, unikalne nazwy, finalizacja |
| `nikon_downloader/database.py` | Historia pobrań w SQLite |
| `nikon_downloader/settings.py` | Ustawienia w JSON |
| `nikon_downloader/netdiag.py` | Diagnostyka sieci i komunikaty błędów |
| `nikon_downloader/logging_setup.py` | Log z rotacją i trybem debug |
| `nikon_downloader/gui/` | Interfejs PySide6: okno główne, model i delegat miniatur, panel pobierania, dialogi, motywy |

### Priorytety pracy wątku roboczego

Wątek roboczy wykonuje pracę małymi krokami (jedna transakcja PTP na krok), dzięki czemu
między krokami obsługuje polecenia z GUI (pauza, anulowanie). Kolejność:

1. pobieranie plików,
2. miniatury widoczne na ekranie,
3. wczytywanie listy plików,
4. pozostałe miniatury,
5. keepalive (`GetStorageIDs` po 10 s bezczynności).

GUI komunikuje się z wątkiem wyłącznie sygnałami Qt, więc nigdy nie zamarza.

## Licencja i pochodzenie kodu

Implementacja PTP/IP została napisana od podstaw na podstawie publicznej specyfikacji protokołu
(PTP — ISO 15740, PTP/IP — CIPA DC-005). Projekt nie zawiera kodu z airnef ani libgphoto2.
Nie jest powiązany z Nikon Corporation.
