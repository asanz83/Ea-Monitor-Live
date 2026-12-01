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
    py reimportar_cierre_y_niveles.py                      # SIMULACION: solo cuenta y muestra, no escribe
    py reimportar_cierre_y_niveles.py --aplicar            # escribe en Supabase
    (--html CARPETA para usar otra carpeta de informes, p. ej. la de los HTML completos nuevos)
Pide la clave service_role (no se guarda). Solo rellena close_price, sl, tp y close_reason de las filas que
aun no tienen motivo de cierre y, en las del reportero que vinieron SIN precio de apertura, tambien
open_price y open_time. Las del reportero se emparejan por ticket y solo si volumen y resultado cuadran.
Es seguro repetirlo: las ya hechas se saltan.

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
    """Filas de la tabla «Posiciones» de un ReportHistory-*.html: apertura, cierre, volumen, resultado,
    precio de cierre, SL y TP. Las celdas vacias se CONSERVAN (una posicion sin TP trae la celda de T/P en
    blanco y, si se descartara, las columnas se desalinean y la fila se pierde)."""
    raw = open(path, "rb").read()
    try:
        content = raw.decode("utf-16")
    except Exception:
        content = raw.decode("utf-8", errors="ignore")
    a = content.find("Posiciones")
    b = content.find("rdenes", a if a >= 0 else 0)          # «Órdenes»: siguiente seccion
    sec = content[a:b] if a >= 0 and b > a else content
    out = []
    for row in re.findall(r"<tr[^>]*>(.*?)</tr>", sec, re.S | re.I):
        c = [re.sub(r"<[^>]+>", "", x).strip().replace("&nbsp;", " ").replace(" ", " ")
             for x in re.findall(r"<td[^>]*>(.*?)</td>", row, re.S | re.I)]
        if len(c) != 14 or c[3].lower() not in ("buy", "sell"):
            continue
        try:
            num = lambda x: float(x.replace(",", ".").replace(" ", "")) if x.strip() else 0.0
            out.append({
                "ticket": c[1], "open": c[0].replace(".", "-", 2).replace(" ", "T")[:19], "type": c[3].lower(),
                "symbol": c[2], "volume": num(c[5]), "open_price": num(c[6]), "sl": num(c[7]), "tp": num(c[8]),
                "close": c[9].replace(".", "-", 2).replace(" ", "T")[:19], "close_price": num(c[10]),
                "profit": num(c[13]),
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


def planificar(rows, html_por_cuenta):
    """Empareja filas de la base con filas del HTML y devuelve tres lotes (cada lote lleva siempre las mismas
    claves, para no pisar con NULL columnas que no se quieren tocar):
      - bf  : importadas antiguas (ticket bf_...), emparejadas por cuenta+apertura+cierre+volumen+resultado.
              Rellena close_price, sl, tp y close_reason.
      - rep : filas del reportero con precio de apertura correcto, emparejadas por ticket (= id de posicion).
              Rellena close_price, sl, tp y close_reason.
      - rep0: filas del reportero SIN precio/hora de apertura: ademas rellena open_price y open_time.
    Solo se escribe si volumen y resultado coinciden (si no, se cuenta como 'dudosa' y se deja como esta)."""
    lotes = {"bf": [], "rep": [], "rep0": []}
    sin_pareja, dudosas = collections.Counter(), collections.Counter()
    idx_feat, idx_tick = {}, {}
    for acc, filas in html_por_cuenta.items():
        for h in filas:
            idx_feat.setdefault((acc,) + clave(h["open"], h["close"], h["volume"], h["profit"]), []).append(h)
            idx_tick[(acc, str(h["ticket"]))] = h
    for r in rows:
        acc, tk = r["account_id"], str(r["ticket"])
        if r.get("close_reason"):
            continue   # ya hecha: el script es repetible
        if tk.startswith("bf_"):
            k = (acc,) + clave((r["open_time"] or "").replace("+00:00", "")[:19],
                               (r["close_time"] or "").replace("+00:00", "")[:19], r["volume"] or 0, r["profit"] or 0)
            lst = idx_feat.get(k)
            if not lst:
                sin_pareja[acc] += 1
                continue
            h = lst.pop(0) if len(lst) > 1 else lst[0]
            tipo = "bf"
        else:
            h = idx_tick.get((acc, tk))
            if not h:
                sin_pareja[acc] += 1
                continue
            if abs((r["volume"] or 0) - h["volume"]) > 0.005 or abs((r["profit"] or 0) - h["profit"]) > 0.015:
                dudosas[acc] += 1
                continue
            tipo = "rep0" if not r.get("open_price") or not r.get("open_time") else "rep"
        c = {"account_id": acc, "ticket": r["ticket"], "close_price": h["close_price"], "sl": h["sl"], "tp": h["tp"],
             "close_reason": motivo(h["type"], h["close_price"], h["sl"], h["tp"])}
        if tipo == "rep0":
            c["open_price"] = h["open_price"]
            c["open_time"] = h["open"] + "+00:00"
        lotes[tipo].append(c)
    return lotes, sin_pareja, dudosas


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
    cols = "account_id,ticket,open_time,close_time,volume,profit,open_price,close_price,close_reason"
    if a.backup_json:
        rows = json.load(open(a.backup_json, encoding="utf-8"))
        cuentas = json.load(open(a.cuentas_json, encoding="utf-8"))
    else:
        import requests
        key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or getpass.getpass("Clave service_role de Supabase (no se muestra): ").strip()
        rows = fetch_all(requests, a.url, key, "closed_trades", {"select": cols, "close_reason": "is.null"})
        cuentas = fetch_all(requests, a.url, key, "accounts", {"select": "id,mt5_login"})
    login_a_id = {str(c["mt5_login"]): c["id"] for c in cuentas}
    pend = [r for r in rows if not r.get("close_reason")]

    html = {}
    for f in sorted(glob.glob(os.path.join(a.html, "ReportHistory-*.html"))):
        login = re.search(r"ReportHistory-(\d+)\.html", os.path.basename(f)).group(1)
        if login in login_a_id:
            html[login_a_id[login]] = parse_html(f)
    print(f"Filas pendientes (sin motivo de cierre) en la base: {len(pend)} | cuentas con HTML: {len(html)} | filas HTML: {sum(len(v) for v in html.values())}")

    lotes, sin_pareja, dudosas = planificar(pend, html)
    n = sum(len(v) for v in lotes.values())
    print(f"A rellenar: {n} de {len(pend)}  (importadas {len(lotes['bf'])} | reportero {len(lotes['rep'])} | reportero sin apertura {len(lotes['rep0'])})")
    if sin_pareja:
        print("Sin pareja en el HTML, por cuenta:", dict(sorted(sin_pareja.items())))
    if dudosas:
        print("Dudosas (volumen o resultado no coinciden, NO se tocan), por cuenta:", dict(sorted(dudosas.items())))
    todos = [c for v in lotes.values() for c in v]
    cnt = collections.Counter((c["account_id"], c["close_reason"]) for c in todos)
    for acc in sorted({c["account_id"] for c in todos}):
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
    for nombre, cambios in lotes.items():
        for i in range(0, len(cambios), 200):
            lote = cambios[i:i + 200]
            r = requests.post(f"{a.url}/rest/v1/closed_trades", params={"on_conflict": "account_id,ticket"},
                              headers=h, data=json.dumps(lote), timeout=120)
            if r.status_code >= 300:
                sys.exit(f"Error {r.status_code} ({nombre}, lote {i}): {r.text[:300]}\n(¿ejecutaste la migracion 0008?)")
            hechas += len(lote)
            print(f"  escritas {hechas}/{n}")
    print("Hecho.")


if __name__ == "__main__":
    main()
