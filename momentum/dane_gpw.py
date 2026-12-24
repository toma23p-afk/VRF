"""Pobiera listę akcji GPW (ticker + nazwa z biznesradar) i dzienne kursy (Yahoo .WA) od 2018-06.
Zapisuje momentum/dane/gpw_close.csv.gz, gpw_volume.csv.gz, gpw_nazwy.json."""
import json, re, time, requests, pandas as pd, yfinance as yf
from pathlib import Path
OUT = Path(__file__).resolve().parent / "dane"; OUT.mkdir(exist_ok=True)
UA = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64)"}
pairs = {}
for page in range(1, 8):
    url = "https://www.biznesradar.pl/gielda/akcje_gpw" + (f",{page}" if page > 1 else "")
    try:
        html = requests.get(url, headers=UA, timeout=30).text
    except Exception as e:
        print("błąd", e); continue
    new = dict(re.findall(r">([A-Z0-9]{2,5}) \(([^)<]{2,40})\)<", html))
    if page > 1 and not set(new) - set(pairs): break
    pairs.update(new)
for t in ["ETFBW20TR", "ETFBM40TR", "ETFBS80TR"] + "PGE PZU JSW XTB GPW DOM ERG MFO TIM APS ATG ATM ART BRG BNP B24 BCS BML CLN CIE CNT DIA DPL EHG ELZ EMC ENT ESS FMF GEA FMG GOP GNB GCN HLD IDA IMS INC KCI KGL KSW MPH MCP MOJ MSW MSZ MSP OEX OTS PMP PGN PHN POZ PJP R22 SWG SEN SES SUW ULG VGO VRG WOJ PUE ZUE ALI AML KRK MCI SHO SVRS BSC BOS LTS LCC DIG PLX PSW".split():
    pairs.setdefault(t, t)
print("tickery:", len(pairs))
json.dump(pairs, open(OUT / "gpw_nazwy.json", "w"), ensure_ascii=False, indent=0)
ticks = sorted(pairs)
C, V = {}, {}
for i in range(0, len(ticks), 100):
    part = [t + ".WA" for t in ticks[i:i + 100]]
    df = None
    for a in range(3):
        try:
            df = yf.download(part, start="2018-06-01", interval="1d", auto_adjust=True,
                             group_by="ticker", threads=True, progress=False); break
        except Exception as e:
            print("retry", e); time.sleep(5)
    if df is None: continue
    for t in part:
        try:
            s = df[t]["Close"].dropna()
            if len(s) > 20:
                C[t[:-3]] = s; V[t[:-3]] = df[t]["Volume"].reindex(s.index)
        except Exception:
            pass
    print(f"{min(i+100, len(ticks))}/{len(ticks)} z danymi {len(C)}")
pd.DataFrame(C).round(4).to_csv(OUT / "gpw_close.csv.gz")
pd.DataFrame(V).to_csv(OUT / "gpw_volume.csv.gz")
print("zapisano", len(C))
