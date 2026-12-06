"""Budowa pliku espi/umowy_espi.xlsx z rekordów agenta ESPI UMOWY.

Arkusze:
  Umowy          – wszystkie komunikaty o umowach (filtr, link do komunikatu, fragment z kwotą)
  Spółka×kwartał – suma i liczba umów handlowych każdej spółki w każdym kwartale
  Spółki         – sumy na spółkę wg kategorii (formuły SUMIFS – po poprawce wartości w „Umowy” sumy się przeliczą)
  Miesiące       – liczba i suma umów w miesiącach
  Tygodnie       – ostatnie 26 tygodni
  Spółka×miesiąc – sumy umów handlowych na spółkę w ostatnich 12 miesiącach
  Info           – opis kategorii i korekt
"""
from collections import defaultdict
from datetime import datetime

from openpyxl import Workbook
from openpyxl.styles import Alignment, Font, PatternFill, Border, Side
from openpyxl.utils import get_column_letter

CATS = ["handlowa", "wybór oferty", "aneks", "finansowanie", "M&A-aktywa", "wstępna", "zakończenie"]
CAT_FILL = {
    "handlowa": "C6EFCE", "aneks": "FFF2CC", "finansowanie": "DDEBF7",
    "M&A-aktywa": "E4DFEC", "wstępna": "FCE4D6", "zakończenie": "F2F2F2", "wybór oferty": "FFE699",
}
HDR_FILL = PatternFill("solid", fgColor="1F4E78")
HDR_FONT = Font(bold=True, color="FFFFFF")
SUM_FILL = PatternFill("solid", fgColor="D9E1F2")
THIN = Border(bottom=Side(style="thin", color="BFBFBF"))
PLN_FMT = '#,##0" zł";-#,##0" zł";"–"'
NUM_FMT = '#,##0.00'

COLS = [  # (nagłówek, szerokość)
    ("Data", 11), ("Godz.", 7), ("Spółka", 14), ("Emitent", 24), ("Nr raportu", 10), ("Typ", 6),
    ("Kategoria", 13), ("Temat", 60), ("Wartość", 16), ("Waluta", 7), ("Netto/brutto", 11),
    ("Kurs NBP", 9), ("Wartość PLN", 16), ("Kwartał", 9), ("Miesiąc", 9), ("Tydzień", 9), ("Fragment z kwotą", 70),
    ("Link", 10), ("ID", 26), ("Korekta", 22),
]
C = {name: get_column_letter(i + 1) for i, (name, _) in enumerate(COLS)}


def _header(ws, headers, widths=None, row=1):
    for i, h in enumerate(headers, 1):
        c = ws.cell(row=row, column=i, value=h)
        c.fill, c.font = HDR_FILL, HDR_FONT
        c.alignment = Alignment(horizontal="center", vertical="center", wrap_text=True)
        if widths:
            ws.column_dimensions[get_column_letter(i)].width = widths[i - 1]
    ws.row_dimensions[row].height = 30
    ws.freeze_panes = ws.cell(row=row + 1, column=1)


def apply_korekty(records, korekty):
    out = []
    for r in records:
        r = dict(r)
        k = korekty.get(r["id"])
        r["korekta"] = ""
        if k:
            if (k.get("kategoria") or "").strip():
                r["category"] = k["kategoria"].strip()
            w = (k.get("wartosc") or "").strip().replace(" ", "").replace(",", ".")
            if w:
                cur = (k.get("waluta") or "PLN").strip().upper() or "PLN"
                val = float(w)
                fx = 1.0 if cur == "PLN" else (r["fx"] if cur == r.get("cur") else None)
                r.update(value=val, cur=cur, fx=fx, value_pln=round(val * fx, 2) if fx else None)
            r["korekta"] = (k.get("uwaga") or "korekta ręczna").strip()
        out.append(r)
    return out


def dedupe(records):
    """Korekta raportu ma ten sam numer co oryginał – zostaje najnowsza wersja."""
    latest = {}
    for r in records:
        key = (r["company"], r.get("nr") or r["id"])
        if key not in latest or r["dt"] > latest[key]["dt"]:
            latest[key] = r
    keep = {id(r) for r in latest.values()}
    return [r for r in records if id(r) in keep]


def build(records, korekty, path):
    recs = apply_korekty(dedupe(records), korekty)
    for r in recs:
        dt = datetime.fromisoformat(r["dt"])
        r["_dt"] = dt
        r["_m"] = dt.strftime("%Y-%m")
        r["_q"] = f"{dt.year}-Q{(dt.month - 1) // 3 + 1}"
        iso = dt.isocalendar()
        r["_w"] = f"{iso[0]}-T{iso[1]:02d}"

    wb = Workbook()
    # ---------------------------------------------------------- Umowy
    ws = wb.active
    ws.title = "Umowy"
    _header(ws, [h for h, _ in COLS], [w for _, w in COLS])
    for i, r in enumerate(recs, 2):
        vals = [r["_dt"].date(), r["_dt"].strftime("%H:%M"), r["company"], r["emitent"], r["nr"], r["type"],
                r["category"], r["title"], r["value"], r["cur"], r["nb"], r["fx"], r["value_pln"],
                r["_q"], r["_m"], r["_w"], r["fragment"], "otwórz", r["id"], r["korekta"]]
        for j, v in enumerate(vals, 1):
            c = ws.cell(row=i, column=j, value=v)
            c.border = THIN
        ws[f"{C['Data']}{i}"].number_format = "yyyy-mm-dd"
        ws[f"{C['Wartość']}{i}"].number_format = NUM_FMT
        ws[f"{C['Kurs NBP']}{i}"].number_format = "0.0000"
        ws[f"{C['Wartość PLN']}{i}"].number_format = PLN_FMT
        link = ws[f"{C['Link']}{i}"]
        link.hyperlink = r["url"]
        link.font = Font(color="0563C1", underline="single")
        ws[f"{C['Kategoria']}{i}"].fill = PatternFill("solid", fgColor=CAT_FILL.get(r["category"], "FFFFFF"))
        if r["value_pln"] is None:
            ws[f"{C['Wartość PLN']}{i}"].fill = PatternFill("solid", fgColor="F2F2F2")
    last = max(len(recs) + 1, 2)
    ws.auto_filter.ref = f"A1:{get_column_letter(len(COLS))}{last}"

    rng = lambda col: f"Umowy!${C[col]}$2:${C[col]}${last}"
    VAL, CAT, SP, MON, WK, QR = (rng("Wartość PLN"), rng("Kategoria"), rng("Spółka"), rng("Miesiąc"),
                            rng("Tydzień"), rng("Kwartał"))

    # ---------------------------------------------------------- Spółki
    ws = wb.create_sheet("Spółki")
    hdr = ["Spółka", "Liczba umów handlowych", "Suma umów handlowych (PLN)", "Wybór oferty (PLN)", "Aneksy (PLN)",
           "Finansowanie (PLN)", "M&A-aktywa (PLN)", "Wstępne (PLN)", "Wszystkie komunikaty", "Ostatni komunikat"]
    _header(ws, hdr, [16, 12, 20, 18, 16, 16, 16, 16, 12, 14])
    agg = defaultdict(lambda: {"h": 0.0, "n": 0, "last": None})
    for r in recs:
        a = agg[r["company"]]
        if r["category"] == "handlowa":
            a["h"] += r["value_pln"] or 0
        a["n"] += 1
        a["last"] = max(a["last"], r["_dt"].date()) if a["last"] else r["_dt"].date()
    comps = sorted(agg, key=lambda k: (-agg[k]["h"], -agg[k]["n"], k))
    for i, comp in enumerate(comps, 2):
        ws.cell(row=i, column=1, value=comp).font = Font(bold=True)
        ws.cell(row=i, column=2, value=f'=COUNTIFS({SP},$A{i},{CAT},"handlowa")')
        for col, cat in zip(range(3, 9), ["handlowa", "wybór oferty", "aneks", "finansowanie", "M&A-aktywa", "wstępna"]):
            c = ws.cell(row=i, column=col, value=f'=SUMIFS({VAL},{SP},$A{i},{CAT},"{cat}")')
            c.number_format = PLN_FMT
        ws.cell(row=i, column=9, value=f"=COUNTIF({SP},$A{i})")
        ws.cell(row=i, column=10, value=agg[comp]["last"]).number_format = "yyyy-mm-dd"
    n = len(comps) + 1
    t = n + 1
    ws.cell(row=t, column=1, value="RAZEM").font = Font(bold=True)
    for col in range(2, 10):
        L = get_column_letter(col)
        c = ws.cell(row=t, column=col, value=f"=SUM({L}2:{L}{n})")
        c.font, c.fill = Font(bold=True), SUM_FILL
        if 3 <= col <= 8:
            c.number_format = PLN_FMT
    ws.auto_filter.ref = f"A1:J{n}"

    # ---------------------------------------------------------- Spółka × kwartał
    ws = wb.create_sheet("Spółka×kwartał")
    quarters = sorted({r["_q"] for r in recs})
    blocks = [("umowy", "handlowa"), ("wybór oferty", "wybór oferty")]
    hdr, widths, spec = ["Spółka"], [16], []          # spec: (kwartał|None, kategoria, 'sum'|'cnt')
    for qq in quarters + [None]:
        lab = qq or "Razem"
        for name, cat in blocks:
            hdr += [f"{lab} {name} (PLN)", f"{lab} {name} – liczba"]
            widths += [17, 9]
            spec += [(qq, cat, "sum"), (qq, cat, "cnt")]
    _header(ws, hdr, widths)
    ws.row_dimensions[1].height = 45
    qcomps = [c for c in comps if any(r["company"] == c and r["category"] in ("handlowa", "wybór oferty") for r in recs)]
    for i, comp in enumerate(qcomps, 2):
        ws.cell(row=i, column=1, value=comp).font = Font(bold=True)
        for j, (qq, cat, kind) in enumerate(spec, 2):
            qf = f',{QR},"{qq}"' if qq else ""
            f = (f'=SUMIFS({VAL},{SP},$A{i}{qf},{CAT},"{cat}")' if kind == "sum"
                 else f'=COUNTIFS({SP},$A{i}{qf},{CAT},"{cat}")')
            c = ws.cell(row=i, column=j, value=f)
            if kind == "sum":
                c.number_format = PLN_FMT
            if cat == "wybór oferty":
                c.fill = PatternFill("solid", fgColor="FFF8E1")
            if qq is None:
                c.font, c.fill = Font(bold=True), SUM_FILL
    n = len(qcomps) + 1
    ws.cell(row=n + 1, column=1, value="RAZEM").font = Font(bold=True)
    for j, (qq, cat, kind) in enumerate(spec, 2):
        L = get_column_letter(j)
        c = ws.cell(row=n + 1, column=j, value=f"=SUM({L}2:{L}{n})")
        c.font, c.fill = Font(bold=True), SUM_FILL
        if kind == "sum":
            c.number_format = PLN_FMT
    ws.auto_filter.ref = f"A1:{get_column_letter(len(spec) + 1)}{max(n, 2)}"
    ws.freeze_panes = "B2"

    # ---------------------------------------------------------- Miesiące / Tygodnie
    def period_sheet(name, key, rngp, label, limit=None):
        ws = wb.create_sheet(name)
        hdr = [label, "Liczba umów handlowych", "Suma umów handlowych (PLN)", "Średnia umowa handlowa (PLN)"] + \
              [f"{c} (PLN)" for c in CATS[1:]]
        _header(ws, hdr, [11, 12, 20, 18] + [15] * (len(CATS) - 1))
        periods = sorted({r[key] for r in recs}, reverse=True)
        if limit:
            periods = periods[:limit]
        for i, p in enumerate(periods, 2):
            ws.cell(row=i, column=1, value=p).font = Font(bold=True)
            ws.cell(row=i, column=2, value=f'=COUNTIFS({rngp},$A{i},{CAT},"handlowa")')
            ws.cell(row=i, column=3, value=f'=SUMIFS({VAL},{rngp},$A{i},{CAT},"handlowa")').number_format = PLN_FMT
            ws.cell(row=i, column=4, value=f'=IFERROR(C{i}/COUNTIFS({rngp},$A{i},{CAT},"handlowa",{VAL},">0"),0)'
                    ).number_format = PLN_FMT
            for j, cat in enumerate(CATS[1:], 5):
                ws.cell(row=i, column=j, value=f'=SUMIFS({VAL},{rngp},$A{i},{CAT},"{cat}")').number_format = PLN_FMT

    period_sheet("Kwartały", "_q", QR, "Kwartał")
    period_sheet("Miesiące", "_m", MON, "Miesiąc")
    period_sheet("Tygodnie", "_w", WK, "Tydzień", limit=26)

    # ---------------------------------------------------------- Spółka × miesiąc
    ws = wb.create_sheet("Spółka×miesiąc")
    months = sorted({r["_m"] for r in recs}, reverse=True)[:12][::-1]
    _header(ws, ["Spółka"] + months + ["Razem"], [16] + [14] * len(months) + [16])
    hcomps = [c for c in comps if agg[c]["h"] > 0]
    for i, comp in enumerate(hcomps, 2):
        ws.cell(row=i, column=1, value=comp).font = Font(bold=True)
        for j, m in enumerate(months, 2):
            ws.cell(row=i, column=j, value=f'=SUMIFS({VAL},{SP},$A{i},{MON},"{m}",{CAT},"handlowa")'
                    ).number_format = PLN_FMT
        L = get_column_letter(len(months) + 1)
        c = ws.cell(row=i, column=len(months) + 2, value=f"=SUM(B{i}:{L}{i})")
        c.number_format, c.font = PLN_FMT, Font(bold=True)

    # ---------------------------------------------------------- Info
    ws = wb.create_sheet("Info")
    ws.column_dimensions["A"].width = 18
    ws.column_dimensions["B"].width = 110
    info = [
        ("Aktualizacja", datetime.now().strftime("%Y-%m-%d %H:%M")),
        ("Źródło", "stockwatch.pl – komunikaty ESPI/EBI (kategoria „Znacząca umowa” + tytuły o zawarciu umów)"),
        ("Komunikatów", len(recs)),
        ("", ""),
        ("Kategorie", "Sumy w arkuszach dotyczą przede wszystkim kategorii „handlowa”; „wybór oferty” ma osobne kolumny."),
        ("handlowa", "nowa umowa sprzedaży / dostawy / wykonawcza / ramowa / licencyjna – liczona do sum"),
        ("aneks", "zmiana istniejącej umowy (wartość bywa łączna po aneksie, a nie przyrostem)"),
        ("finansowanie", "kredyty, pożyczki, gwarancje, obligacje, objęcie akcji"),
        ("M&A-aktywa", "kupno/sprzedaż udziałów, akcji, nieruchomości, ZCP, portfeli wierzytelności"),
        ("wybór oferty", "oferta spółki wybrana w przetargu – umowa jeszcze niepodpisana; zwykle później pojawia się "
                         "osobny komunikat o podpisaniu, dlatego oferty sumowane są osobno (bez dublowania z umowami)"),
        ("wstępna", "list intencyjny, umowa przedwstępna, zgoda zarządu – umowa jeszcze niepodpisana"),
        ("zakończenie", "rozwiązanie, wypowiedzenie, odstąpienie od umowy"),
        ("", ""),
        ("Wartość", "Kwota wyciągnięta automatycznie z treści raportu (kolumna „Fragment z kwotą” pokazuje źródło). "
                    "Gdy raport podaje kilka umów bez sumy łącznej, agent bierze największą. Brak kwoty = raport jej nie podał."),
        ("Waluty", "EUR/USD/GBP/CHF… przeliczone kursem średnim NBP (tabela A) z dnia raportu."),
        ("Korekty", "Plik espi/korekty.csv w repozytorium: id;wartosc;waluta;kategoria;uwaga – "
                    "nadpisuje wartość lub kategorię przy kolejnym przebiegu agenta (ID z ostatniej kolumny arkusza Umowy)."),
        ("Uwaga", "Plik jest przebudowywany przy każdym przebiegu – ręczne zmiany w Excelu zostaną nadpisane; "
                  "trwałe poprawki wpisuj do korekty.csv."),
    ]
    for i, (a, b) in enumerate(info, 1):
        ws.cell(row=i, column=1, value=a).font = Font(bold=True)
        c = ws.cell(row=i, column=2, value=b)
        c.alignment = Alignment(wrap_text=True, vertical="top")
        if a in CAT_FILL:
            ws.cell(row=i, column=1).fill = PatternFill("solid", fgColor=CAT_FILL[a])

    for sh in wb.worksheets:      # Arial w całym pliku (zachowuje pogrubienia i kolory)
        for row in sh.iter_rows():
            for c in row:
                f = c.font
                c.font = Font(name="Arial", size=10, bold=f.bold, color=f.color, underline=f.underline)
    wb.move_sheet("Spółka×kwartał", offset=-2)   # kwartały jako pierwszy arkusz po otwarciu
    wb.move_sheet("Spółki", offset=-1)
    wb.active = 0
    path.parent.mkdir(parents=True, exist_ok=True)
    try:
        wb.save(path)
    except PermissionError:          # plik otwarty w Excelu – zapis obok, żeby nie stracić przebiegu
        alt = path.with_name(path.stem + "_nowy" + path.suffix)
        wb.save(alt)
        print(f"{path.name} jest otwarty – zapisano {alt.name}")
