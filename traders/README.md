# Backtest strategii znanych traderów

Portfelowy backtest (dzienne świece) skwantyfikowanych reguł opisanych publicznie przez:

| Strategia | Trader | Reguły w skrócie |
|---|---|---|
| `Minervini_SEPA` | Mark Minervini | Trend Template + wybicie z ciasnej bazy na wolumenie, stop ≤ 8%, wyjście < SMA50 |
| `ONeil_CANSLIM` | William O'Neil | Nowe maksimum 52 tyg. na wolumenie +40%, stop −8%, cel +25% |
| `Clenow_Momentum` | Andreas Clenow | Rotacja: regresja 90 dni × R², top 20%, sizing wg ATR, filtr indeksu |
| `Turtle_Seykota` | Ed Seykota / R. Dennis | Wybicie 55 dni, stop 2×ATR, wyjście na minimum 20 dni |
| `PTJ_200` | Paul Tudor Jones | Long tylko powyżej rosnącej SMA200, wyjście poniżej |
| `Williams_VolBreakout` | Larry Williams | Open + 0,6 × zakres wczoraj, po korekcie %R, bailout na pierwszym zyskownym otwarciu |
| `Raschke_HolyGrail` | Linda Raschke | ADX > 30, korekta do EMA20, stop-buy nad świecą, cel = maks. 20 dni |
| `EMA_9_26_(Tomasz)` | punkt odniesienia | EMA9 > EMA26, wejście na dotknięciu EMA26 |

## Uruchomienie

```bash
cd traders && pip install -r ../requirements.txt
python run.py --universe sp100          # sp100 | wig20 | mwig40 | synthetic
python run.py --universe wig20 --strategies Minervini_SEPA,Turtle_Seykota --risk 0.005
python run.py --tickers moje.txt        # własna lista tickerów Yahoo (np. PKN.WA)
```

Albo GitHub Actions → *Backtest strategii traderów* → *Run workflow*. Wyniki (raport HTML,
metryki, transakcje) trafiają do artefaktu `wyniki-<universe>`.

## Long / short
Dla surowców, indeksów, FX i krypto (`--sides auto`) Turtle, PTJ 200, Williams, Raschke i EMA 9/26
liczone są w trzech wariantach: `_L` (tylko long), `_S` (tylko short), `_LS` (oba kierunki).
Sygnały SHORT to lustrzane odbicie reguł LONG (test symetrii: SHORT na danych = LONG na odbitych cenach).
Tryb CFD: pozycja wg ryzyka, bez ograniczenia gotówką (dźwignia), maks. 100% kapitału nominalnie na pozycję.

## Założenia silnika
- Sygnał na zamknięciu dnia t, realizacja na świecy t+1 (open albo stop-buy). Test obcięcia danych potwierdza brak look-ahead.
- Ryzyko 1% kapitału na transakcję, maks. 10 pozycji, maks. 20% kapitału w pozycji.
- Prowizja 0,1% + poślizg 0,05% za stronę. Luka przez stop = wyjście po otwarciu.
- Stop i cel na tej samej świecy → najpierw stop (konserwatywnie).
- Filtr rynku (Minervini, O'Neil, Clenow): indeks równoważony z uniwersum > SMA200.

## Ograniczenia
- Aktualne składy indeksów → **survivorship bias** (wyniki zawyżone, zwłaszcza dla strategii momentum).
- Yahoo dla GPW bywa dziurawe; składy WIG20/mWIG40 w `tradersbt/data.py` trzeba zweryfikować.
- To uproszczenia publicznych opisów, nie oryginalne systemy tych traderów (Druckenmillera czy Sorosa nie da się sensownie skwantyfikować).
