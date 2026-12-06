"""Agent ESPI UMOWY – zbiera nowe umowy zawierane przez spółki z GPW (raporty ESPI/EBI) i sumuje je w Excelu.

Źródło: stockwatch.pl (pełne treści komunikatów ESPI/EBI)
  1. lista kategorii „Znacząca umowa”  (wszystkie.aspx?c=4)
  2. lista wszystkich ESPI – dodatkowo łapie komunikaty o umowach, których stockwatch nie oznaczył kategorią

Dla każdego nowego komunikatu agent:
  - pobiera treść raportu, wyciąga wartość umowy (kwota + waluta + netto/brutto),
  - przelicza walutę na PLN po kursie średnim NBP z dnia raportu,
  - nadaje kategorię: handlowa / aneks / finansowanie / M&A-aktywa / wstępna / zakończenie,
  - zapisuje rekord w state/espi_umowy.json i przebudowuje plik espi/umowy_espi.xlsx,
  - dla nowych umów handlowych dopisuje alert do alerts/espi_umowy.jsonl.

Korekty ręczne: espi/korekty.csv (id;wartosc;waluta;kategoria;uwaga) – nadpisują to, co wyciągnął agent.

Użycie:
  python espi_umowy_agent.py            # przyrostowo (od ostatniego przebiegu)
  python espi_umowy_agent.py --od 2026-01-01   # uzupełnienie historii od daty (domyślnie przy 1. uruchomieniu)
"""
import argparse
import csv
import json
import re
import sys
import time
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
from bs4 import BeautifulSoup

ROOT = Path(__file__).parent
STATE_FILE = ROOT / "state" / "espi_umowy.json"
XLSX_FILE = ROOT / "espi" / "umowy_espi.xlsx"
KOREKTY_FILE = ROOT / "espi" / "korekty.csv"
ALERTS_FILE = ROOT / "alerts" / "espi_umowy.jsonl"
ALERTS_KEEP = 300

BASE = "https://www.stockwatch.pl"
LIST_UMOWY = BASE + "/komunikaty-spolek/wszystkie.aspx?page={page}&type=&c=4&t=Wszystkie"
LIST_ALL = BASE + "/komunikaty-spolek/wszystkie.aspx?page={page}&type=&t="
HEADERS = {
    "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) "
                  "Chrome/131.0 Safari/537.36",
    "Accept-Language": "pl-PL,pl;q=0.9",
}
TZ = ZoneInfo("Europe/Warsaw")

BACKFILL_FROM = "2026-01-01"     # pierwsze uruchomienie: lista „Znacząca umowa” od tej daty
ALL_LIST_BACKFILL_DAYS = 3      # lista wszystkich ESPI przy pierwszym uruchomieniu (dużo stron)
OVERLAP_HOURS = 6               # zakładka przy przebiegu przyrostowym
MAX_PAGES_UMOWY = 120
MAX_PAGES_ALL = 40
SLEEP = 1.0                     # przerwa między zapytaniami (grzecznie dla serwera)
ALERT_MIN_PLN = 0               # alert tylko dla umów handlowych od tej wartości (0 = wszystkie)

HREF_RE = re.compile(r"/komunikaty-spolek/([^,/]+),[^,]*,(espi|ebi),(\d{8})_(\d{6})_(\d+)$")

# tytuły z listy wszystkich ESPI, które traktujemy jak komunikat o umowie
TITLE_UMOWA_RE = re.compile(
    r"(zawar\w*|podpisa\w*|zawiera\w*).{0,60}(um[oó]w|kontrakt|aneks|porozumieni)|"
    r"(znacząc|istotn)\w* (um[oó]w|kontrakt)|um[oó]w\w* znacząc|"
    r"(otrzymani|pozyskani)\w* (zamówieni|zlecen|kontrakt)|wyb[oó]r\w* ofert|ofert\w* najkorzystniejsz",
    re.I)


# ---------------------------------------------------------------- pobieranie
_session = requests.Session()
_session.headers.update(HEADERS)


def get(url, tries=4):
    for i in range(tries):
        try:
            r = _session.get(url, timeout=40)
            if r.status_code == 200:
                r.encoding = r.apparent_encoding if not r.encoding or r.encoding.lower() == "iso-8859-1" else r.encoding
                return r.text
            print(f"HTTP {r.status_code} {url}")
        except requests.RequestException as e:
            print(f"błąd {e} {url}")
        time.sleep(5 * (i + 1))
    raise RuntimeError(f"Nie udało się pobrać {url}")


def parse_list(html):
    """Wiersze listy: spółka | kategoria | typ | data | tytuł (link)."""
    soup = BeautifulSoup(html, "html.parser")
    out = []
    for a in soup.find_all("a", href=True):
        m = HREF_RE.search(a["href"])
        if not m:
            continue
        slug, typ, d, t, rid = m.groups()
        tr = a.find_parent("tr")
        cells = [c.get_text(" ", strip=True) for c in tr.find_all("td")] if tr else []
        company = cells[0] if len(cells) >= 5 else slug.upper()
        category = cells[1] if len(cells) >= 5 else ""
        out.append({
            "id": f"{d}_{t}_{rid}",
            "url": BASE + m.group(0),
            "company": company.strip(),
            "sw_category": category.strip(),
            "type": typ.upper(),
            "dt": datetime.strptime(d + t, "%Y%m%d%H%M%S").replace(tzinfo=TZ),
            "title": a.get_text(" ", strip=True),
        })
    return out


LABELS_END = ("Ramy prawne", "PODPISY", "RegulatoryData", "Załączniki", "Plik Opis")


def parse_detail(html):
    """Zwraca dict: nr, emitent, temat, tresc."""
    soup = BeautifulSoup(html, "html.parser")
    art = soup.select_one("#ctl00_Body_msgDetails1_eventReport") or soup
    res = {"nr": "", "emitent": "", "temat": "", "tresc": ""}
    tb = art.select_one("table.content_espi")
    if tb is not None:
        rows = []
        for tr in tb.find_all("tr"):
            cells = [c.get_text("\n", strip=True) for c in tr.find_all(["td", "th"], recursive=False)]
            cells = [c for c in cells if c]
            if cells:
                rows.append(cells)
        for i, r in enumerate(rows):
            head = r[0]
            nxt = rows[i + 1][0] if i + 1 < len(rows) else ""
            if head.startswith("Raport bieżący nr") and not res["nr"]:
                res["nr"] = "".join(r[1:]).replace(" ", "")
            elif head == "Skrócona nazwa emitenta" and not res["emitent"]:
                res["emitent"] = r[1] if len(r) > 1 else nxt
            elif head == "Temat" and not res["temat"]:
                res["temat"] = r[1] if len(r) > 1 else nxt
            elif head.startswith("Treść raportu") and not res["tresc"]:
                parts = r[1:]
                for r2 in rows[i + 1:]:
                    if r2[0].startswith(LABELS_END):
                        break
                    parts.extend(r2)
                res["tresc"] = "\n".join(parts)
    if not res["tresc"]:  # EBI / nietypowy układ – tekst całego artykułu
        txt = art.get_text("\n", strip=True)
        m = re.search(r"Treść raportu:?\s*(.*?)(?:\n(?:PODPISY|Podpisy osób|Ramy prawne)|$)", txt, re.S)
        res["tresc"] = (m.group(1) if m else txt)[:20000]
        if not res["temat"]:
            m = re.search(r"Temat:?\s*\n(.+)", txt)
            res["temat"] = m.group(1).strip() if m else ""
    res["tresc"] = re.sub(r"[ \t ]+", " ", res["tresc"]).strip()
    return res


# ---------------------------------------------------------------- wartość umowy
CUR_MAP = [
    (r"zł\b|złotych|złote|złoty|PLN", "PLN"),
    (r"EUR\b|euro\b|€", "EUR"),
    (r"USD\b|dolar\w*(?: amerykańsk\w*)?|US\$|\$", "USD"),
    (r"EGP\b|funt\w* egipsk\w*", "EGP"),
    (r"GBP\b|funt\w*(?: szterling\w*| brytyjsk\w*)?", "GBP"),
    (r"CHF\b|frank\w*", "CHF"),
    (r"CZK\b|koron\w* czesk\w*", "CZK"),
    (r"NOK\b", "NOK"),
    (r"SEK\b", "SEK"),
    (r"DKK\b", "DKK"),
]
CUR_RE = "|".join(f"(?:{p})" for p, _ in CUR_MAP)
MULT = {"tys": 1e3, "tyś": 1e3, "tysi": 1e3, "mln": 1e6, "milio": 1e6, "mld": 1e9, "miliar": 1e9}
AMOUNT_RE = re.compile(
    r"(?<![\d,.])(\d{1,3}(?:[  .]\d{3})+|\d+)(?:,(\d+))?(?![\d])"          # liczba
    r"\s*(tys\.?|tyś\.?|tysi\w*|mln\.?|milion\w*|mld\.?|miliard\w*)?"         # mnożnik
    r"(?:\s*\((?:słownie|[a-ząćęłńóśźż ]+)[^)]{0,100}\))?"                     # (słownie: …) przed walutą
    r"\s*(" + CUR_RE + r")",                                                    # waluta
    re.I)

POS_KW = re.compile(r"warto|wynagrodzeni|cen[aęy]|kwot|kontrakt|szacun|oszacow|opiew|wynosi|limit|przychod\w* z um[oó]w", re.I)
TOTAL_KW = re.compile(r"łączn|całkowit|ogółem|razem|sum[aęy]", re.I)
NEG_KW = re.compile(r"kar\w* um[oó]wn|kapita\w* zakładow|kapitał\w* własn|zabezpiecz|weksl|gwarancj\w* należyt|"
                    r"przychod\w* (grupy|spółki|emitenta)|skumulowan|r/r|kapitalizac|rynk|rynek|budżet|dysponuj|prognoz|potencjał|zebrał|rund\w* finansow|wycen\w* spółki|"
                    r"kapitał\w* docelow|programu|funduszu", re.I)
MARKET_KW = re.compile(r"\brynk\w*|\brynek\b|prognoz|CAGR|skal\w* działalno", re.I)
EQUIV_KW = re.compile(r"równowartoś|łącznie stanowi|co stanowi", re.I)
UNIT_AFTER = re.compile(r"^\s*(za|/)\s*(1\s+)?(akcj|sztuk|szt\.|certyfikat|MWh|tonę|tona|m2|m²|jednost|udzia)", re.I)


def _cur_code(s):
    for p, code in CUR_MAP:
        if re.fullmatch(p, s, re.I):
            return code
    return "PLN"


def find_amounts(text):
    out = []
    for m in AMOUNT_RE.finditer(text):
        ip, dec, mult, cur = m.groups()
        groups = re.split(r"[ \u00a0.]", ip)
        if len(groups) >= 6 and len(groups) % 2 == 0 and not dec:
            groups = groups[:len(groups) // 2]   # „130 000 000 180 000 000” = przedział bez myślnika → dolna granica
        try:
            val = float("".join(groups) + ("." + dec if dec else ""))
        except ValueError:
            continue
        if mult and val >= 100_000 and mult.lower()[:2] in ("ml", "mi", "md"):
            mult = None                          # „4 100 205 mln PLN” – literówka w raporcie, mnożnik pomijamy
        if mult:
            ml = mult.lower()
            for k, v in MULT.items():
                if ml.startswith(k):
                    val *= v
                    break
        if val < 1000:          # pomijamy groszowe kwoty i ceny jednostkowe
            continue
        after = text[m.end():m.end() + 70]
        if UNIT_AFTER.search(after):
            continue
        before = text[max(0, m.start() - 160):m.start()]
        sent_start = max(before.rfind(". "), before.rfind("\n"))
        near = before[sent_start + 1:] if sent_start >= 0 else before
        score = 0
        if POS_KW.search(near):
            score += 2
        if EQUIV_KW.search(near[-80:]) and _cur_code(cur) == "PLN":
            score += 2   # „co stanowi równowartość X zł” – łączna kwota przeliczona przez spółkę
        if TOTAL_KW.search(near) or TOTAL_KW.search(after[:25]):
            score += 2
        clause_after = re.split(r"[.;\n]|\s\d+\.\s", after, maxsplit=1)[0][:50]
        if NEG_KW.search(near) or NEG_KW.search(clause_after):
            score -= 4
        if MARKET_KW.search(before[-200:]) or re.match(r"\s*(przychod|obrot|zysk|EBITDA)", after, re.I):
            score -= 4   # wartość rynku / prognoza / przychody kontrahenta – nie wartość umowy
        if re.search(r"\b(o|do)\s+(kwot\w*\s+)?$", near) and re.search(r"zwiększ|podwyższ|zmniejsz", near, re.I):
            score -= 1   # „zwiększona o X” – sam przyrost; łączna wartość dostaje wyższy wynik
        nb = ""
        m_after = re.match(r"[\s(]*(netto|brutto)(?!\s*:)", after, re.I)       # najbliższe określenie po kwocie
        m_before = re.findall(r"(netto|brutto)", near[-30:], re.I)       # albo tuż przed nią
        if m_after:
            nb = m_after.group(1).lower()
        elif m_before:
            nb = m_before[-1].lower()
        out.append({"value": val, "cur": _cur_code(cur), "score": score, "nb": nb,
                    "pos": m.start(), "raw": m.group(0).strip()})
    return out


def extract_value(title, body):
    """Najlepsza kwota: najpierw treść raportu, potem tytuł. Zwraca dict albo None."""
    cands = find_amounts(body)
    tcands = find_amounts(title)
    for c in tcands:
        c["score"] += 3          # kwota w tytule to prawie zawsze wartość umowy
    best = None
    bpool = [c for c in cands if c["score"] > -2]
    best_body = max(bpool, key=lambda c: (c["score"], c["nb"] == "netto", c["nb"] != "brutto", c["value"])) if bpool else None
    best_title = max(tcands, key=lambda c: c["value"]) if tcands else None
    if best_body and (best_body["score"] >= 2 or not best_title
                      or 0.85 <= best_body["value"] / best_title["value"] <= 1.15):
        best = best_body          # dokładna kwota z treści raportu
    elif best_title:
        best = best_title         # tytuł („…o wartości 108 mln PLN”), gdy treść nie podaje kwoty wprost
    elif best_body:
        best = best_body
    if best:
        src = body if best in cands else title
        s = max(src.rfind(". ", 0, best["pos"]), src.rfind("\n", 0, best["pos"])) + 1
        e = src.find(". ", best["pos"])
        best["fragment"] = src[s:(e if e > 0 else best["pos"] + 200)].strip()[:300]
    return best


# ---------------------------------------------------------------- kategoria
CATEGORIES = [
    ("zakończenie", r"rozwiązani|wypowiedzeni|odstąpieni|wygaśnięci|wygasł|unieważni|ziszczeni\w* się warunku rozwiązu"),
    ("aneks", r"aneks|zmian\w* (do )?um[oó]w|zwiększ\w* wartości umowy"),
    ("wybór oferty", r"wyb[oó]r\w* ofert|wyboru ofert|najkorzystniejsz|ofert\w* (spółki|emitenta) (została )?wybran"),
    ("wstępna", r"list\w* intencyjn|term sheet|memorandum|przedwstępn|"
                r"negocjac|porozumieni\w* wstępn|zgod\w* (zarządu|rady) na zawarcie|prawdopodobieństw"),
    ("finansowanie", r"kredyt|pożycz|leasing|faktoring|gwarancj|obligacj|finansowani|objęci\w* akcji|subskrypcj|"
                     r"certyfikat\w* inwestycyjn|kaucj|poręczeni|zastaw|hipotek|subemisj|lock-?up|animator"),
    ("M&A-aktywa", r"nabyci|zbyci|przejęci|sprzedaż\w* (prawa|nieruchomo|udział|akcji|zorganizowan)|zakup\w* (nieruchomo|udział|akcji)|"
                   r"um[oó]w\w* inwestycyjn|przeniesieni\w* zorganizowan|udziałów w|akcji spółki|portfel\w* wierzytelno|cesj\w* wierzytelno|połączeni"),
]


def categorize(title, body):
    t = title.lower()
    for name, pat in CATEGORIES:
        if re.search(pat, t, re.I):
            return name
    head = body[:600].lower()   # tytuł nic nie mówi („Zawarcie istotnych umów”) – patrzymy w początek treści
    for name, pat in CATEGORIES:
        if re.search(pat, head, re.I):
            return name
    return "handlowa"


# ---------------------------------------------------------------- kursy NBP
_NBP_OFFLINE = False


def fx_rate(cur, day, cache):
    """Kurs średni NBP z dnia raportu albo ostatniego dnia notowań przed nim."""
    global _NBP_OFFLINE
    if cur == "PLN":
        return 1.0
    for back in range(0, 8):
        d = (day - timedelta(days=back)).strftime("%Y-%m-%d")
        key = f"{cur}_{d}"
        if key in cache:
            if cache[key]:
                return cache[key]
            continue
        if _NBP_OFFLINE:
            continue
        try:
            r = requests.get(f"https://api.nbp.pl/api/exchangerates/rates/a/{cur.lower()}/{d}/?format=json",
                             timeout=20)
            if r.status_code == 200:
                cache[key] = r.json()["rates"][0]["mid"]
                return cache[key]
            cache[key] = None
        except requests.RequestException:
            _NBP_OFFLINE = True
    return None


# ---------------------------------------------------------------- stan
def load_state():
    if STATE_FILE.exists():
        return json.loads(STATE_FILE.read_text())
    return {"last_dt": None, "seen": [], "records": [], "fx": {}}


def save_state(st):
    STATE_FILE.parent.mkdir(exist_ok=True)
    st["seen"] = st["seen"][-8000:]
    st["fx"] = dict(list(st["fx"].items())[-2000:])
    STATE_FILE.write_text(json.dumps(st, indent=1, ensure_ascii=False))


def load_korekty():
    if not KOREKTY_FILE.exists():
        KOREKTY_FILE.parent.mkdir(exist_ok=True)
        KOREKTY_FILE.write_text("id;wartosc;waluta;kategoria;uwaga\n"
                                "# przykład: 20261204_201012_0000364204;81600000;PLN;handlowa;suma dwóch umów (41,1+40,5 mln)\n",
                                encoding="utf-8")
    out = {}
    with KOREKTY_FILE.open(encoding="utf-8") as f:
        for row in csv.DictReader((l for l in f if not l.startswith("#")), delimiter=";"):
            if row.get("id"):
                out[row["id"].strip()] = row
    return out


def alert(msg):
    print(msg, "\n---")
    ALERTS_FILE.parent.mkdir(exist_ok=True)
    lines = ALERTS_FILE.read_text().splitlines() if ALERTS_FILE.exists() else []
    lines.append(json.dumps({"ts": datetime.now(ZoneInfo("UTC")).isoformat(timespec="seconds"),
                             "agent": "ESPI_UMOWY", "kind": "umowa", "text": msg}, ensure_ascii=False))
    ALERTS_FILE.write_text("\n".join(lines[-ALERTS_KEEP:]) + "\n")


# ---------------------------------------------------------------- główna pętla
def collect(list_url, cutoff, max_pages, title_filter=None):
    items = []
    for page in range(max_pages):
        rows = parse_list(get(list_url.format(page=page)))
        if not rows:
            if page == 0:
                raise RuntimeError("Pusta lista komunikatów – zmienił się układ strony stockwatch.pl?")
            break
        for r in rows:
            if r["dt"] >= cutoff and (title_filter is None or title_filter.search(r["title"])):
                items.append(r)
        if min(r["dt"] for r in rows) < cutoff:
            break
        time.sleep(SLEEP)
    return items


def fmt_pln(v):
    if v is None:
        return "brak kwoty"
    if v >= 1e9:
        return f"{v / 1e9:.2f} mld zł".replace(".", ",")
    if v >= 1e6:
        return f"{v / 1e6:.1f} mln zł".replace(".", ",")
    return f"{v / 1e3:.0f} tys. zł"


def build_record(item, st, detail=None):
    d = detail or parse_detail(get(item["url"]))
    title = d["temat"] or item["title"]
    val = extract_value(title, d["tresc"])
    rec = {
        "id": item["id"], "dt": item["dt"].isoformat(), "company": item["company"],
        "emitent": d["emitent"], "nr": d["nr"], "type": item["type"], "title": title,
        "category": categorize(title, d["tresc"]),
        "value": None, "cur": "", "nb": "", "fx": None, "value_pln": None, "fragment": "",
        "url": item["url"], "sw_category": item["sw_category"],
    }
    if val and rec["category"] == "handlowa" and re.match(r"\W*(warto\w*|cen\w*) ofert", val["fragment"], re.I):
        rec["category"] = "wybór oferty"     # komunikat podaje wartość oferty, a nie zawartej umowy
    if val:
        rate = fx_rate(val["cur"], item["dt"].date(), st["fx"])
        rec.update(value=val["value"], cur=val["cur"], nb=val["nb"], fx=rate,
                   value_pln=round(val["value"] * rate, 2) if rate else None, fragment=val["fragment"])
    return rec


def import_pack(path, st):
    """Paczka: {"fx": {"USD_2026-01-02": 3.61, ...}, "items": [{id,url,company,sw,type,title,nr,emitent,temat,tresc}]}"""
    import gzip
    raw = Path(path).read_bytes()
    data = json.loads(gzip.decompress(raw) if raw[:2] == b"\x1f\x8b" else raw)
    st["fx"].update(data.get("fx", {}))
    seen = set(st["seen"])
    n = 0
    for it in data["items"]:
        if it["id"] in seen:
            continue
        d, t, rid = it["id"].split("_")
        item = {"id": it["id"], "url": it["url"], "company": it["company"], "sw_category": it.get("sw", ""),
                "type": it.get("type", "ESPI"), "title": it["title"],
                "dt": datetime.strptime(d + t, "%Y%m%d%H%M%S").replace(tzinfo=TZ)}
        detail = {k: it.get(k, "") for k in ("nr", "emitent", "temat", "tresc")}
        detail["tresc"] = re.sub(r"[ \t\u00a0]+", " ", detail["tresc"]).strip()
        st["records"].append(build_record(item, st, detail))
        st["seen"].append(it["id"])
        n += 1
        newest = item["dt"].isoformat()
        if not st["last_dt"] or newest > st["last_dt"]:
            st["last_dt"] = newest
    st["records"].sort(key=lambda r: r["dt"], reverse=True)
    save_state(st)
    print(f"Zaimportowano {n} komunikatów")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--od", default=None, help="uzupełnij historię od daty RRRR-MM-DD")
    ap.add_argument("--tylko-excel", action="store_true", help="tylko przebuduj Excel ze stanu")
    ap.add_argument("--import", dest="imp", default=None,
                    help="zaimportuj paczkę komunikatów pobraną w przeglądarce (.json lub .json.gz)")
    args = ap.parse_args()

    st = load_state()
    if args.imp:
        import_pack(args.imp, st)
    elif not args.tylko_excel:
        now = datetime.now(TZ)
        if args.od or not st["last_dt"]:
            cut_umowy = datetime.fromisoformat(args.od or BACKFILL_FROM).replace(tzinfo=TZ)
            cut_all = max(cut_umowy, now - timedelta(days=ALL_LIST_BACKFILL_DAYS))
        else:
            cut_umowy = cut_all = datetime.fromisoformat(st["last_dt"]) - timedelta(hours=OVERLAP_HOURS)

        items = {i["id"]: i for i in collect(LIST_UMOWY, cut_umowy, MAX_PAGES_UMOWY)}
        for i in collect(LIST_ALL, cut_all, MAX_PAGES_ALL, TITLE_UMOWA_RE):
            items.setdefault(i["id"], i)
        seen = set(st["seen"])
        new = sorted((i for i in items.values() if i["id"] not in seen), key=lambda i: i["dt"])
        print(f"Komunikaty o umowach: {len(items)}, nowe: {len(new)}")

        first_run = not st["records"]
        for n_done, it in enumerate(new, 1):
            if n_done % 50 == 0:
                print(f"  {n_done}/{len(new)}")
                save_state(st)      # długie uzupełnianie historii – zapis co 50 komunikatów
            try:
                rec = build_record(it, st)
            except Exception as e:   # pojedynczy komunikat nie zatrzymuje całego przebiegu
                print(f"pominięty {it['url']}: {e}")
                continue
            st["records"].append(rec)
            st["seen"].append(it["id"])
            if (not first_run and not args.od and rec["category"] == "handlowa"
                    and (rec["value_pln"] or 0) >= ALERT_MIN_PLN):
                alert(f"📝 UMOWA {rec['company']} – {fmt_pln(rec['value_pln'])}"
                      f"{' ' + rec['nb'] if rec['nb'] else ''}"
                      f"{' (' + format(rec['value'], ',.0f').replace(',', ' ') + ' ' + rec['cur'] + ')' if rec['cur'] not in ('', 'PLN') else ''}\n"
                      f"{rec['title']}\n{rec['url']}")
            time.sleep(SLEEP)
        if items:
            newest = max(i["dt"] for i in items.values())
            if not st["last_dt"] or newest > datetime.fromisoformat(st["last_dt"]):
                st["last_dt"] = newest.isoformat()
        st["records"].sort(key=lambda r: r["dt"], reverse=True)
        save_state(st)

    import espi_excel
    espi_excel.build(st["records"], load_korekty(), XLSX_FILE)
    print(f"Excel: {XLSX_FILE} ({len(st['records'])} komunikatów)")


if __name__ == "__main__":
    sys.exit(main())
