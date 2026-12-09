# VRF – Wolumenowa Formacja Odwrócenia

Agent wykrywa kulminacje wolumenu na akcjach WIG20 i dużych spółkach z USA. Alerty trafiają do `alerts/alerts.jsonl`, skąd odczytuje je zadanie zaplanowane w Claude i wysyła powiadomienie. Telegram jest wyłączony (`TELEGRAM_ENABLED` w `config.py`).

## Reguły (świeca dzienna, zamknięta)
**LONG (kulminacja sprzedaży)**
- trend spadkowy: EMA9 < EMA26 i co najmniej 6 z ostatnich 10 zamknięć pod EMA26
- świeca robi najniższy dołek z 10 sesji
- zamknięcie w górnych 40% zakresu świecy
- wolumen ≥ 2× średnia z 20 sesji (`VOL_MODE`: `prev` – 20 poprzednich, `incl` – 20 ostatnich łącznie z dniem sygnału)

**SHORT (kulminacja kupna)**: to samo w lustrzanym odbiciu.

Dopisek **KEY REVERSAL** pojawia się, gdy świeca ma niższy dołek i zamyka się powyżej poprzedniego zamknięcia (dla SHORT odwrotnie).

## Alerty
| Alert | Kiedy |
|---|---|
| 🟢/🔴 `VRF LONG/SHORT` | ok. 25 min po zamknięciu sesji (GPW i USA osobno) |
| ✅ `VRF POTW` | w trakcie jednej z 3 kolejnych sesji cena wybija max (LONG) / min (SHORT) świecy sygnałowej. Alert podaje wejście, SL i cele 1R/2R/3R |
| ⏳ `VRF wczesny` | w trakcie sesji: wolumen od otwarcia ≥ 2× średnia z 20 poprzednich sesji i pozostałe warunki spełnione na bieżącej świecy (`INTRADAY_ALERTS`) |
| ⚪ `VRF anulowany` | cena przebiła świecę sygnałową w złą stronę, zanim przyszło potwierdzenie |

Wszystkie parametry są w `config.py`.

## Agent TRADERS (skaner Minervini + O'Neil)
`traders_agent.py` sprawdza na żywo dwie strategie z backtestu `traders/`: **Minervini SEPA** i **O'Neil CAN SLIM** (tylko LONG, reguły jak w `traders/tradersbt/strategies.py`).
Rynki: WIG20 i S&P 100 (z filtrem rynku: koszyk nad SMA200) oraz surowce, indeksy i FX (bez filtra; przy braku wolumenu warunek wolumenu jest pomijany).

| Alert | Kiedy |
|---|---|
| 🟢 `TRADER KUP` | sygnał na zamkniętej świecy dziennej: kupno na otwarciu następnej sesji, SL i cel |
| 🔴/✅ `TRADER WYJŚCIE` | SL, cel +25% (O'Neil) albo zamknięcie pod SMA50 (sprzedaż na następnym otwarciu), z wynikiem % |
| ⚪ `TRADER ANULOWANY` | otwarcie następnej sesji na lub pod poziomem SL – brak wejścia |

Alerty trafiają do `alerts/traders.jsonl`, stan wirtualnych pozycji do `state/traders_state.json`.
Agent przetwarza wszystkie zamknięte sesje od ostatniego skanu (do 5 wstecz), więc opóźnione lub pominięte uruchomienia GitHub Actions nie gubią sygnałów. Workflow: **TRADERS agent** (kilka razy po zamknięciu USA i rano; można też uruchomić ręcznie).

## Instalacja
1. Utwórz prywatne repo, np. `toma23p-afk/VRF`, i wrzuć do niego zawartość paczki.
2. W **Settings → Secrets and variables → Actions** dodaj `TELEGRAM_TOKEN` i `TELEGRAM_CHAT_ID`. Możesz użyć tego samego bota co agent EMA albo założyć nowego w @BotFather.
3. Zakładka **Actions**: włącz workflowy.
   - **VRF backtest** → *Run workflow*, market = `GPW` (albo `USA`, `ALL`). Podsumowanie przyjdzie na Telegram, a pełne CSV z transakcjami będzie w artefakcie `vrf-backtest`.
   - **VRF agent** startuje sam co 15 min w dni robocze.

## Backtest – co liczy
- **POTW**: wejście po potwierdzeniu (wybicie świecy w ciągu 3 sesji). **NEXT**: wejście na otwarciu następnej sesji, bez potwierdzenia.
- SL zawsze za ekstremum świecy sygnałowej. Wynik liczony w R.
- Wyjścia: cel 1R, 2R, 3R albo wyjście czasowe po 10 sesjach. Gdy SL i cel wypadają w tej samej świecy, liczony jest SL (wersja konserwatywna). Bez prowizji.
- Osobny wiersz porównuje świece KEY z resztą.
- Porównanie średniej wolumenu `prev` vs `incl` (10 lat) oraz wejścia **SESJA** – w trakcie dnia sygnału, na świecach 1h (Yahoo: ok. 2 lata).
- Pobieranie danych po kolei z ponowieniem prób (wcześniej równoległe pobieranie gubiło spółki).

Uwaga: backtest używa obecnego składu WIG20 (survivorship bias), więc wyniki mogą wyjść trochę zawyżone.

---

# ESPI UMOWY – umowy spółek z GPW w Excelu

`espi_umowy_agent.py` co godzinę sprawdza nowe komunikaty ESPI/EBI o zawartych umowach (stockwatch.pl: kategoria „Znacząca umowa” + tytuły typu „Zawarcie umowy…”), wyciąga wartość umowy, przelicza waluty kursem NBP i przebudowuje **`espi/umowy_espi.xlsx`**.

| Arkusz | Zawartość |
|---|---|
| Spółka×kwartał | suma i liczba umów handlowych każdej spółki w każdym kwartale (od 1.01.2026) |
| Spółki | sumy na spółkę: handlowe, aneksy, finansowanie, M&A, wstępne |
| Umowy | każdy komunikat: data, spółka, kategoria, temat, kwota, waluta, netto/brutto, PLN, fragment z kwotą, link |
| Kwartały / Miesiące / Tygodnie / Spółka×miesiąc | przekroje czasowe |

- Do sum liczy się kategoria **handlowa** (nowe umowy sprzedaży, dostaw, wykonawcze, ramowe). Aneksy, kredyty/pożyczki, M&A, wybór oferty i rozwiązania umów są w osobnych kolumnach.
- Pierwszy przebieg uzupełnia historię od `BACKFILL_FROM` (2026-01-01); potem przyrostowo. Ręcznie: *Actions → ESPI UMOWY agent → Run workflow* z datą `od`.
- Błędnie odczytaną kwotę lub kategorię popraw w `espi/korekty.csv` (`id;wartosc;waluta;kategoria;uwaga`) – Excel jest przebudowywany przy każdym przebiegu.
- Alerty o nowych umowach handlowych: `alerts/espi_umowy.jsonl`.

---

# INSIDE BAR – wybicie inside bara na indeksach

`inside_agent.py` – zwycięzca backtestu formacji świecowych (`candles/run.py`, workflow **Backtest formacji świecowych**): inside bar long z wejściem na wybicie był lepszy od bazy na wszystkich 18 indeksach w latach 2005–2018 i 2019–2026.

**Reguły (świeca dzienna, zamknięta):** świeca w całości w zakresie poprzedniej (świecy-matki) → zlecenie stop kupna na High matki, ważne 2 sesje; SL na Low matki; cel 2R albo wyjście na zamknięciu 10. sesji. Zlecenie przepada przy wybiciu Low matki. Pomijane sygnały ze stopem < 0,2×ATR(14). Jedna pozycja na indeks.

| Alert | Kiedy |
|---|---|
| 🟢 `INSIDE ZLECENIE` | nowy inside bar: poziom kupna, SL, cel (także w %) |
| ✅ `INSIDE WEJŚCIE` | zlecenie wykonane |
| ⚪ `INSIDE ANULOWANY / WYGASŁ` | wybicie dołem albo brak wybicia przez 2 sesje |
| 🔴/✅/⚪ `INSIDE WYJŚCIE` | SL, cel 2R albo limit 10 sesji, wynik w R i % |

Indeksy: lista `INDICES` w `inside_agent.py`. WIG20: Yahoo nie ma już notowań indeksu, więc agent używa ETF Beta WIG20TR (alert podaje wtedy odległości w %). Workflow **INSIDE agent** rusza po zamknięciu Azji, Europy i Ameryk; alerty w `alerts/inside.jsonl`, stan w `state/inside_state.json`.
