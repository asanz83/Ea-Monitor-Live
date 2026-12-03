#!/usr/bin/env python
"""Pasa el HISTORIAL de operaciones de uno o varios EAs de una cuenta a otra (cuando se mueve el EA de terminal).

Por que existe: la app mide cada EA con las operaciones de UNA sola cuenta (la primera que tenga vinculada).
Si un EA se traslada de terminal y solo se "añade" la cuenta nueva, la app seguiria mirando la vieja y no veria
las operaciones nuevas; si se cambia a la nueva, perderia el historial. Solucion: mover tambien sus filas de
`closed_trades` a la cuenta nueva y vincular el EA solo a la nueva. Asi conserva su antigüedad y su muestra.

Que filas mueve (de la cuenta de ORIGEN): las que tienen el magic del EA, o cuyo comentario es de ese EA
("Strategy 15.5.19 - Improved 1." o "Strategy_15_5_19_Improved_1_7_..."; los comentarios van truncados por MT5,
asi que se compara el principio de los numeros). Las operaciones de OTROS EAs no se tocan.

Uso (en tu PC, PowerShell):
    py reasignar_historial_ea.py --fase1                  # SIMULACION: cuenta y muestra, no escribe
    py reasignar_historial_ea.py --fase1 --aplicar        # escribe (guarda antes un respaldo .json)
Para otros traslados:  --origen 3000094171 --destino 3000104688 --ea "15.5.19 - Improved 1.7.19=44415519" (repetible)
Pide la clave service_role (no se guarda ni se muestra). Es seguro repetirlo: lo ya movido no vuelve a salir.
Prueba sin Supabase: --backup-json ...closed_trades.json --cuentas-json ...accounts.json  (solo simula)
"""
import argparse
import collections
import datetime
import getpass
import json
import os
import re
import sys

DEFAULT_URL = "https://muvioeiwhiwlcvbqiljn.supabase.co"
PAGE = 1000

# Traslado del 2026-12-03: XAUUSD Incubacion (3000094171) -> Incubacion 001 (3000104688)
FASE1 = {
    "origen": "3000094171",
    "destino": "3000104688",
    "eas": [
        "18.9.27 - Improved 4.1.20=44418927",
        "15.5.19 - Improved 1.7.19=44415519",
        "44.1.21 - Improved 5.7.26=44444121",
    ],
}


def nums(s):
    return tuple(re.findall(r"\d+", s or ""))


def parse_ea(spec):
    nombre, magic = spec.rsplit("=", 1)
    return {"nombre": nombre.strip(), "magic": magic.strip(), "nums": nums(nombre)}


def pertenece(fila, ea):
    """True si la fila es del EA: por magic o por comentario (principio de los numeros)."""
    if str(fila.get("magic") or "").strip() == ea["magic"]:
        return True
    n = nums(fila.get("comment"))
    # el comentario de MT5 va truncado: sus numeros deben ser el PRINCIPIO de los del EA (al menos 4:
    # los tres de la estrategia + el primero del "Improved"), y el comentario no debe ser un [sl]/[tp]
    return len(n) >= 4 and len(n) <= len(ea["nums"]) and ea["nums"][:len(n)] == n and "[" not in (fila.get("comment") or "")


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
    ap.add_argument("--fase1", action="store_true", help="traslado de 18.9.27, 15.5.19 y 44.1.21 (XAUUSD Incubacion -> Incubacion 001)")
    ap.add_argument("--origen", help="login MT5 de la cuenta de origen")
    ap.add_argument("--destino", help="login MT5 de la cuenta de destino")
    ap.add_argument("--ea", action="append", default=[], help='"15.5.19 - Improved 1.7.19=44415519" (repetible)')
    ap.add_argument("--aplicar", action="store_true", help="escribe en Supabase (sin esto solo simula)")
    ap.add_argument("--backup-json", help="prueba offline: closed_trades.json de una copia de seguridad")
    ap.add_argument("--cuentas-json", help="prueba offline: accounts.json de la copia de seguridad")
    a = ap.parse_args()

    if a.fase1:
        a.origen, a.destino, a.ea = FASE1["origen"], FASE1["destino"], FASE1["eas"]
    if not (a.origen and a.destino and a.ea):
        ap.error("indica --fase1 o bien --origen, --destino y al menos un --ea")
    eas = [parse_ea(s) for s in a.ea]

    requests = key = None
    if a.backup_json:
        cuentas = json.load(open(a.cuentas_json, encoding="utf-8"))
    else:
        import requests
        key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or getpass.getpass("Clave service_role de Supabase (no se muestra): ").strip()
        cuentas = fetch_all(requests, a.url, key, "accounts", {"select": "id,mt5_login"})
    login_a_id = {str(c["mt5_login"]): c["id"] for c in cuentas}
    for lg in (a.origen, a.destino):
        if lg not in login_a_id:
            sys.exit(f"No encuentro la cuenta {lg} en la tabla accounts")
    id_o, id_d = login_a_id[a.origen], login_a_id[a.destino]

    if a.backup_json:
        todas = json.load(open(a.backup_json, encoding="utf-8"))
        rows_o = [r for r in todas if r["account_id"] == id_o]
        rows_d = [r for r in todas if r["account_id"] == id_d]
    else:
        rows_o = fetch_all(requests, a.url, key, "closed_trades", {"select": "*", "account_id": f"eq.{id_o}"})
        rows_d = fetch_all(requests, a.url, key, "closed_trades", {"select": "account_id,ticket", "account_id": f"eq.{id_d}"})
    print(f"Origen {a.origen} (id {id_o}): {len(rows_o)} operaciones | destino {a.destino} (id {id_d}): {len(rows_d)} operaciones")

    por_ea = collections.defaultdict(list)
    asignadas = set()
    ambiguas = 0
    for r in rows_o:
        duenos = [e for e in eas if pertenece(r, e)]
        if len(duenos) > 1:
            ambiguas += 1
            continue
        if duenos:
            por_ea[duenos[0]["nombre"]].append(r)
            asignadas.add(str(r["ticket"]))
    tickets_d = {str(r["ticket"]) for r in rows_d}
    choque = [t for t in asignadas if t in tickets_d]

    print("\nFilas que se moverian:")
    total = 0
    for e in eas:
        filas = por_ea.get(e["nombre"], [])
        pm = sum(1 for r in filas if str(r.get("magic") or "") == e["magic"])
        fechas = sorted((r.get("close_time") or "")[:10] for r in filas)
        print(f"  {e['nombre']:<34} {len(filas):>4} operaciones (con magic {pm}, por comentario {len(filas) - pm})  "
              f"{fechas[0] if fechas else '-'} .. {fechas[-1] if fechas else '-'}   P&L {sum((r.get('profit') or 0) for r in filas):+.2f}")
        total += len(filas)
    print(f"  TOTAL {total}")
    if ambiguas:
        print(f"  (!) {ambiguas} filas encajan con mas de un EA de la lista y se dejan SIN mover")
    if choque:
        sys.exit(f"ABORTO: {len(choque)} tickets ya existen en la cuenta destino, p. ej. {choque[:3]}")

    if not a.aplicar:
        print("\nSIMULACION: no se ha escrito nada. Para aplicar: --aplicar")
        return
    if requests is None:
        sys.exit("--aplicar necesita conexion a Supabase")
    if not total:
        sys.exit("Nada que mover.")
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    resp = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"respaldo_reasignar_{ts}.json")
    json.dump([r for v in por_ea.values() for r in v], open(resp, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"\nRespaldo de las filas a mover: {resp}")
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json", "Prefer": "return=minimal"}
    hechas = 0
    tks = [str(r["ticket"]) for v in por_ea.values() for r in v]
    for i in range(0, len(tks), 100):
        lote = tks[i:i + 100]
        lista = ",".join('"' + t.replace('"', "") + '"' for t in lote)
        r = requests.patch(f"{a.url}/rest/v1/closed_trades", params={"account_id": f"eq.{id_o}", "ticket": f"in.({lista})"},
                           headers=h, data=json.dumps({"account_id": id_d}), timeout=120)
        if r.status_code >= 300:
            sys.exit(f"Error {r.status_code} (lote {i}): {r.text[:300]}\nLas filas ya movidas estan en el respaldo {resp}")
        hechas += len(lote)
        print(f"  movidas {hechas}/{len(tks)}")
    print("Hecho.")


if __name__ == "__main__":
    main()
