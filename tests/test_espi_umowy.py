"""Testy parsera agenta ESPI UMOWY na fragmentach prawdziwych komunikatów (XII 2026)."""
import sys
from pathlib import Path
sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
import espi_umowy_agent as A

LIST_HTML = """<table><tr>
<td><strong><a href="/komunikaty-spolek/wszystkie.aspx?page=0&amp;type=&amp;t=atende"> ATENDE</a></strong></td>
<td><a href="/komunikaty-spolek/wszystkie.aspx?page=0&amp;type=&amp;c=4&amp;t=Wszystkie">  Znacząca umowa</a></td>
<td>ESPI</td><td class="c">2026-12-04 14:00</td>
<td><a href="/komunikaty-spolek/atende,zawarcie-istotnych-umow-z-klientem-z-sektora-2026-12-04,espi,20261204_140013_0000364158">Zawarcie istotnych umów z klientem z sektora publicznego</a></td>
</tr></table>"""

DETAIL_HTML = """<article class="ItemA" id="ctl00_Body_msgDetails1_eventReport"><div class="text">
<table class="content_espi"><tbody>
<tr><td>KOMISJA NADZORU FINANSOWEGO</td></tr>
<tr><td>Raport bieżący nr</td><td>48</td><td>/</td><td>2026</td></tr>
<tr><td>Data sporządzenia:</td><td>2026-12-02</td></tr>
<tr><td>Skrócona nazwa emitenta</td></tr><tr><td>ERBUD S.A.</td></tr>
<tr><td>Temat</td></tr><tr><td>Zawarcie znaczącej umowy o wartości 108 mln PLN na budowę budynku</td></tr>
<tr><td>Podstawa prawna</td></tr><tr><td>Art. 17 ust. 1 MAR</td></tr>
<tr><td colspan="2">Treść raportu:</td></tr>
<tr><td>Zarząd Erbud S.A. informuje, że w dniu 01.12.2026 r. podpisał znaczącą umowę. 1. Data zawarcia 01.12.2026 r.
3. Wartość kontraktu netto\t107.967.000,00 PLN 4. Kary umowne do 10% wartości.</td></tr>
<tr><td>Ramy prawne</td><td>Rodzaj informacji</td></tr>
<tr><td>PODPISY OSÓB REPREZENTUJĄCYCH SPÓŁKĘ</td></tr>
</tbody></table></div></article>"""

# (tytuł, treść, oczekiwana wartość PLN lub None, waluta, kategoria)
CASES = [
    ("Zawarcie istotnych umów z klientem z sektora publicznego",
     "Zarząd Atende S.A. informuje o zawarciu w dniu 4 grudnia 2026 r. umów z klientem z sektora publicznego o łącznej wartości 154,9 mln zł netto.",
     154_900_000, "PLN", "handlowa"),
    ("Zawarcie istotnych umów podwykonawczych przez Emitenta",
     "Wynagrodzenie ( Cena Umowna ) za realizację przez Podwykonawcę Umowy dot. Projektu OCGT Gryfino wyniesie maksymalnie 41,1 mln PLN netto, a Umowy dot. Projektu OCGT Rybnik maksymalnie 40,5 mln PLN netto. Podwykonawca będzie zobowiązany do zapłaty kar umownych.",
     41_100_000, "PLN", "handlowa"),
    ("Zawarcie umowy wykonawczej na dostawę elektrycznych zespołów trakcyjnych",
     "Wartość Czwartej Umowy Wykonawczej wynosi 177 832 419,51 zł netto.", 177_832_419.51, "PLN", "handlowa"),
    ("Zawarcie umowy ramowej o współpracy handlowej o szacunkowej wartości 3,6 mln zł brutto",
     "Strony oszacowały łączną wartość współpracy handlowej w okresie 36 miesięcy (3 lat) na poziomie 3,6 mln zł brutto.",
     3_600_000, "PLN", "handlowa"),
    ("Zawarcie umowy dystrybucyjnej w zakresie żurawi budowlanych.",
     "Umowa przewiduje minimalny cel sprzedażowy dla pierwszego okresu obowiązywania Umowy, o łącznej wartości co najmniej 2 mln USD.",
     2_000_000, "USD", "handlowa"),
    ("Zawarcie aneksu zwiększającego wartość Umowy Podwykonawczej.",
     "Wartość umowy wynosiła 59.060.000,00 zł brutto. Na podstawie niniejszego Aneksu wartość Umowy podwykonawczej ulega zwiększeniu o kwotę 13.800.000,00 zł brutto, tj. do łącznej wartości około 72.860.000,00 zł brutto.",
     72_860_000, "PLN", "aneks"),
    ("Zawarcie umowy na dostawę zrobotyzowanych mobilnych celów Robotic Target 2WD",
     "Wynagrodzenie Emitenta wynosi 95.940,00 zł brutto i obejmuje koszty dostawy.", 95_940, "PLN", "handlowa"),
    ("Zawarcie umowy pożyczki", "została zawarta umowa pożyczki na kwotę 100.000,00 zł [słownie: sto tysięcy złotych].",
     100_000, "PLN", "finansowanie"),
    ("Zawarcie umowy objęcia akcji serii X",
     "VALUE objął wszystkie Akcje Serii X po cenie emisyjnej 2,25 zł za akcję za łączną kwotę 20.250.000,00 zł.",
     20_250_000, "PLN", "finansowanie"),
    ("Zawarcie umowy współpracy z FORUM TFI",
     "Spółka zobowiązała się do subskrypcji 200 certyfikatów inwestycyjnych po cenie emisyjnej 1 000,00 zł za sztukę, tj. o łącznej wartości 200 000,00 zł.",
     200_000, "PLN", "finansowanie"),
    ("Wybór oferty spółki zależnej Emitenta na rozbudowę drogi krajowej nr 73",
     "Wartość oferty: 213 456 101,42 złotych brutto.", 213_456_101.42, "PLN", "wybór oferty"),
    ("Zawarcie umowy sprzedaży nieruchomości.",
     "Cena sprzedaży nieruchomości wyniosła 750.000,00 zł brutto [słownie: siedemset pięćdziesiąt tysięcy złotych].",
     750_000, "PLN", "M&A-aktywa"),
    ("Zawarcie znaczącej umowy przez spółkę zależną Pekabex S.A.",
     "Wartość Umowy: 3% przychodów grupy Pekabex wg ostatniego opublikowanego rocznego sprawozdania. Zabezpieczenie dobrego wykonania: 10% wartości Umowy netto",
     None, "", "handlowa"),
    ("Zawarcie umowy o istotnej wartości w zakresie zagospodarowania komunalnych osadów ściekowych",
     "Wartość wynagrodzenia z tytułu realizacji umowy oszacowana została na kwotę 568 296,00 zł (słownie: pięćset sześćdziesiąt osiem tysięcy dwieście dziewięćdziesiąt sześć złotych) netto.",
     568_296, "PLN", "handlowa"),
    ("Zawarcie istotnych umów", "Spółka udzieliła Partnerowi pożyczki odnawialnej do maksymalnej kwoty limitu 1 mln zł (jeden milion złotych). W ciągu 20 miesięcy Partner przekroczył 100 mln zł skumulowanych przychodów.",
     1_000_000, "PLN", "finansowanie"),
    ("Zawarcie znaczących umów przez spółkę zależną Emitenta",
     "Zarząd informuje o zawarciu umowy sprzedaży prawa wieczystego użytkowania gruntu. Łączna wartość przywołanych wyżej umów wynosi ponad 160.000.000 (sto sześćdziesiąt milionów) złotych.",
     160_000_000, "PLN", "M&A-aktywa"),
    ("Zawarcie aneksu do umowy kredytowej z Erste Bank Polska (przewalutowanie)",
     "kwota kredytu wynosi 1.692.007,24 EUR, a podstawa naliczania oprocentowania", 1_692_007.24, "EUR", "aneks"),
]


def test_list():
    rows = A.parse_list(LIST_HTML)
    assert len(rows) == 1
    r = rows[0]
    assert r["company"] == "ATENDE" and r["sw_category"] == "Znacząca umowa" and r["type"] == "ESPI"
    assert r["id"] == "20261204_140013_0000364158" and r["dt"].hour == 14
    assert r["title"].startswith("Zawarcie istotnych umów")


def test_detail():
    d = A.parse_detail(DETAIL_HTML)
    assert d["emitent"] == "ERBUD S.A." and d["nr"] == "48/2026"
    assert d["temat"].startswith("Zawarcie znaczącej umowy o wartości 108 mln PLN")
    assert "107.967.000,00 PLN" in d["tresc"] and "PODPISY" not in d["tresc"]
    v = A.extract_value(d["temat"], d["tresc"])
    assert v["value"] == 107_967_000 and v["nb"] == "netto"


def test_values_and_categories():
    bad = []
    for title, body, exp, cur, cat in CASES:
        v = A.extract_value(title, body)
        got = (round(v["value"], 2), v["cur"]) if v else (None, "")
        c = A.categorize(title, body)
        if got != ((round(exp, 2) if exp else None), cur) or c != cat:
            bad.append(f"{title[:50]!r}: wartość {got} (oczek. {exp} {cur}), kategoria {c} (oczek. {cat})")
    assert not bad, "\n".join(bad)


def test_title_filter():
    f = A.TITLE_UMOWA_RE.search
    assert f("Zawarcie istotnych umów podwykonawczych przez Emitenta")
    assert f("Podpisanie umowy z PKP Intercity")
    assert f("Istotna umowa")
    assert f("Podpisanie umowy na budowę Komendy Miejskiej Policji w Elblągu")
    assert f("Wybór oferty spółki zależnej Emitenta na budowę drogi krajowej S11")
    assert not f("Powiadomienie o transakcji na akcjach Emitenta")
    assert not f("Rejestracja przez sąd zmiany statutu Emitenta")


if __name__ == "__main__":
    failed = 0
    for name, fn in list(globals().items()):
        if name.startswith("test_"):
            try:
                fn(); print("OK  ", name)
            except AssertionError as e:
                print("FAIL", name, "\n", e); failed += 1
    sys.exit(1 if failed else 0)
