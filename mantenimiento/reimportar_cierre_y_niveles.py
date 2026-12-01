#!/usr/bin/env python
"""Reimportacion PUNTUAL: recupera de los informes HTML de MT5 el precio de cierre, el SL y el TP de las
operaciones antiguas (ticket "bf_...") y deduce el motivo real del cierre.

Por que existe: al importar el historico desde los ReportHistory-*.html solo se guardaron la apertura, el
cierre (hora), el volumen, el resultado y el nombre del EA. El HTML trae ademas, en TODAS las filas, el
precio de cierre y los niveles S/L y T/P. Con ellos se sabe como cerro cada operacion:
    compra:  cierre <= SL -> SL ;  cierre >= TP -> TP
    venta :  cierre >= SL -> SL ;  cierre <= TP -> TP
    en otro caso -> 'EA' (la cerro la logica del propio EA: tiempo, senal, trailing sin tocar el SL...)
(Las compras se cierran al BID y las ventas al ASK, y eso es justo lo que dispara un SL/TP, asi que la
comparacion es directa; un cierre con deslizamiento queda del lado "peor" del nivel y sigue contando.)

Requisitos: ejecutar ANTES la migracion 0008_closed_trades_motivo_sl_tp.sql en Supabase.

Uso (en tu PC):
    python reimportar_cierre_y_niveles.py                 # SIMULACION: solo cuenta y muestra, no escribe
    python reimportar_cierre_y_niveles.py --aplicar       # escribe en Supabase
Pide la clave service_role (no se guarda). Solo toca las filas bf_... y solo rellena close_price, sl, tp
y close_reason; no modifica nada mas. Es seguro repetirlo: da el mismo resultado.

Para probar sin Supabase: --backup-json ruta\\closed_trades.json --cuentas-json ruta\\accounts.json
"""
import argparse
import collections
import datetime
import getpass
import glob
import json
import os
import re
import sys

DEFAULT_URL = "https://muvioeiwhiwlcvbqiljn.supabase.co"
DEFAULT_HTML = r"C:\Users\antonio\Documents\Monitorizacion EAs\historial_mt5"
PAGE = 1000


def parse_html(path):
    """Filas de un ReportHistory-*.html: dicts con apertura, cierre, volumen, resultado, precio de cierre, SL y TP."""
    raw = open(path, "rb").read()
    try:
        content = raw.decode("utf-16")
    except Exception:
        content = raw.decode("utf-8", errors="ignore")
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", content, re.S | re.I):
        cells = [re.sub(r"<[^>]+>", "", c).strip().replace("&nbsp;", " ").replace("\xa0", " ")
                 for c in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)]
        cells = [c for c in cells if c]
        if len(cells) < 14 or cells[3].lower() not in ("buy", "sell"):
            continue
        if cells[4].lower() in ("in", "out", "in/out"):
            continue   # tabla de deals (entrada/salida), no la de posiciones
        try:
            num = lambda s: float(s.replace(",", ".").replace(" ", ""))
            out.append({
                "open": cells[0].replace(".", "-", 2).replace(" ", "T")[:19], "type": cells[3].lower(),
                "symbol": cells[2], "volume": num(cells[5]), "open_price": num(cells[6]),
                "sl": num(cells[7]), "tp": num(cells[8]),
                "close": cells[9].replace(".", "-", 2).replace(" ", "T")[:19], "close_price": num(cells[10]),
                "profit": num(cells[13]),
            })
        except ValueError:
            continue
    return out


def motivo(tipo, close_price, sl, tp):
    if tipo == "buy":
        if sl and close_price <= sl:
            return "SL"
        if tp and close_price >= tp:
            return "TP"
    else:
        if sl and close_price >= sl:
            return "SL"
        if tp and close_price <= tp:
            return "TP"
    return "EA"


def clave(open_t, close_t, volume, profit):
    return (open_t[:19], close_t[:19], round(volume, 2), round(profit, 2))


def planificar(bf_rows, html_por_cuenta):
    """Empareja cada fila bf_ con su fila del HTML (misma cuenta, apertura, cierre, volumen y resultado)."""
    cambios, sin_pareja = [], collections.Counter()
    idx = {}
    for acc, filas in html_por_cuenta.items():
        for h in filas:
            idx.setdefault((acc,) + clave(h["open"], h["close"], h["volume"], h["profit"]), []).append(h)
    for r in bf_rows:
        k = (r["account_id"],) + clave((r["open_time"] or "").replace("+00:00", "")[:19],
                                       (r["close_time"] or "").replace("+00:00", "")[:19], r["volume"] or 0, r["profit"] or 0)
        lst = idx.get(k)
        if not lst:
            sin_pareja[r["account_id"]] += 1
            continue
        h = lst.pop(0) if len(lst) > 1 else lst[0]
        cambios.append({"account_id": r["account_id"], "ticket": r["ticket"], "close_price": h["close_price"],
                        "sl": h["sl"], "tp": h["tp"], "close_reason": motivo(h["type"], h["close_price"], h["sl"], h["tp"])})
    return cambios, sin_pareja


def fetch_all(requests, url, key, table, params):
    out, offset = [], 0
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Range-Unit": "items"}
    while True:
        r = requests.get(f"{url}/rest/v1/{table}", params=params, headers={**h, "Range": f"{offset}-{offset + PAGE - 1}"}, timeout=60)
        r.raise_for_status()
        page = r.json()
        out += page
        if len(page) < PAGE:
            return out
        offset += PAGE


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("SUPABASE_URL", DEFAULT_URL))
    ap.add_argument("--html", default=DEFAULT_HTML, help="carpeta con los ReportHistory-*.html")
    ap.add_argument("--aplicar", action="store_true", help="escribe en Supabase (sin esto solo simula)")
    ap.add_argument("--backup-json", help="prueba offline: closed_trades.json de una copia de seguridad")
    ap.add_argument("--cuentas-json", help="prueba offline: accounts.json de la copia de seguridad")
    a = ap.parse_args()

    requests = key = None
    if a.backup_json:
        rows = json.load(open(a.backup_json, encoding="utf-8"))
        cuentas = json.load(open(a.cuentas_json, encoding="utf-8"))
    else:
        import requests
        key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or getpass.getpass("Clave service_role de Supabase (no se muestra): ").strip()
        rows = fetch_all(requests, a.url, key, "closed_trades",
                         {"select": "account_id,ticket,open_time,close_time,volume,profit,close_price", "ticket": "like.bf\\_%"})
        cuentas = fetch_all(requests, a.url, key, "accounts", {"select": "id,mt5_login"})
    login_a_id = {str(c["mt5_login"]): c["id"] for c in cuentas}
    bf = [r for r in rows if str(r["ticket"]).startswith("bf_")]

    html = {}
    for f in sorted(glob.glob(os.path.join(a.html, "ReportHistory-*.html"))):
        login = re.search(r"ReportHistory-(\d+)\.html", os.path.basename(f)).group(1)
        if login in login_a_id:
            html[login_a_id[login]] = parse_html(f)
    print(f"Filas bf_ en la base: {len(bf)} | cuentas con HTML: {len(html)} | filas HTML: {sum(len(v) for v in html.values())}")

    cambios, sin_pareja = planificar(bf, html)
    print(f"Emparejadas: {len(cambios)} de {len(bf)} ({len(cambios) / max(1, len(bf)) * 100:.1f} %)")
    if sin_pareja:
        print("Sin pareja en el HTML, por cuenta:", dict(sin_pareja))
    cnt = collections.Counter((c["account_id"], c["close_reason"]) for c in cambios)
    for acc in sorted({c["account_id"] for c in cambios}):
        tot = sum(v for (a_, _), v in cnt.items() if a_ == acc)
        print(f"  cuenta {acc}: {tot} filas -> " + ", ".join(f"{m} {cnt[(acc, m)]}" for m in ("SL", "TP", "EA")))

    if not a.aplicar:
        print("\nSIMULACION: no se ha escrito nada. Para aplicar: --aplicar")
        return
    if requests is None:
        sys.exit("--aplicar necesita conexion a Supabase (no se puede con --backup-json)")
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json",
         "Prefer": "resolution=merge-duplicates,return=minimal"}
    hechas = 0
    for i in range(0, len(cambios), 200):
        lote = cambios[i:i + 200]
        r = requests.post(f"{a.url}/rest/v1/closed_trades", params={"on_conflict": "account_id,ticket"},
                          headers=h, data=json.dumps(lote), timeout=120)
        if r.status_code >= 300:
            sys.exit(f"Error {r.status_code} en el lote {i}: {r.text[:300]}\n(¿ejecutaste la migracion 0008?)")
        hechas += len(lote)
        print(f"  escritas {hechas}/{len(cambios)}")
    print("Hecho.")


if __name__ == "__main__":
    main()
