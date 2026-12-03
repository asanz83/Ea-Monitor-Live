#!/usr/bin/env python
"""Parte de la APP cuando unos EAs se trasladan de un terminal/cuenta a otro. TODO en un paso, sin abrir Vinculacion.

Hace, para cada EA de la lista:
  1. Mueve su historial (tabla closed_trades) de la cuenta de ORIGEN a la de DESTINO. Las filas del EA se reconocen
     por su magic o por su comentario (MT5 lo trunca: se compara el principio de los numeros del nombre).
  2. Cambia su vinculacion en la config: cuenta origen -> cuenta destino (las demas cuentas, p. ej. la real, se
     respetan), archivo MT5 = ReportHistory-<login destino>.html, riesgo copiado del origen y fechas de
     vinculacion (linked_since) QUITADAS, para que la app use la de su primera operacion (su antiguedad real).
Es lo que antes se hacia a mano (reasignar_historial_ea.py + Vinculacion + quitar_fecha_vinculacion.py).

Uso (PowerShell, en tu PC):
    py trasladar_eas_app.py --origen 3000094171 --destino 3000104688 --ea "18.9.27 - Improved 4.1.20" --ea "15.5.19 - Improved 1.7.19"
        (SIMULACION: muestra todo lo que haria y no escribe nada)
    ... el mismo comando con --aplicar   (guarda respaldos .json de las filas y de la config antes de escribir)
Opciones utiles:
    --todos                 en vez de --ea: todos los EAs vinculados a la cuenta origen (salvo los de --excepto)
    --excepto "28.4.21"     texto del nombre de EAs que NO se trasladan (repetible)
    --inspeccion ARCHIVO    perfiles_inspeccion.txt: de ahi se saca el magic de cada EA (mas exacto que el comentario)
Pide la clave service_role (no se guarda ni se muestra). Es seguro repetirlo.
Prueba sin Supabase: --backup-dir <carpeta tablas de una copia de seguridad>  (solo simula)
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


def nums(s):
    return tuple(re.findall(r"\d+", s or ""))


def magics_de_inspeccion(ruta, login):
    """{numeros del nombre del EA -> {magics}} a partir de perfiles_inspeccion.txt, SOLO de los terminales cuya
    cuenta es `login` (un mismo EA puede llevar otro magic en otra cuenta). Si la cuenta tiene perfiles viejos con
    otro magic para el mismo EA, salen todos y se aceptan todos."""
    out = collections.defaultdict(set)
    if not ruta:
        return out
    dentro = False
    for linea in open(ruta, encoding="utf-8-sig"):
        if linea.startswith("TERMINAL "):
            dentro = False
        m = re.match(r"\s*cuenta:\s*(\d+)", linea)
        if m:
            dentro = (m.group(1) == login)
        if not dentro:
            continue
        m = re.search(r"((?:Strategy|EURUSD_M1\S*\s+H1\s+\w+)\s*[\d.()]+\s*-\s*Improved\s*[\d.()]+).*?MagicNumber=(\d+)", linea)
        if m:
            out[nums(m.group(1))].add(m.group(2))
    return out


def pertenece(fila, e):
    if e["magics"] and str(fila.get("magic") or "").strip() in e["magics"]:
        return True
    n = nums(fila.get("comment"))
    # comentario truncado por MT5: sus numeros son el PRINCIPIO de los del EA (al menos 4) y no es un [sl]/[tp]
    return len(n) >= 4 and len(n) <= len(e["nums"]) and e["nums"][:len(n)] == n and "[" not in (fila.get("comment") or "")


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
    ap.add_argument("--origen", required=True, help="login MT5 de la cuenta de origen")
    ap.add_argument("--destino", required=True, help="login MT5 de la cuenta de destino")
    ap.add_argument("--ea", action="append", default=[], help='parte del nombre: "15.5.19 - Improved 1.7.19" (repetible)')
    ap.add_argument("--todos", action="store_true", help="todos los EAs vinculados a la cuenta origen")
    ap.add_argument("--excepto", action="append", default=[], help="con --todos: nombres que NO se trasladan")
    ap.add_argument("--inspeccion", help="perfiles_inspeccion.txt para sacar los magics")
    ap.add_argument("--origen-cfg-id", help="solo si no se deduce: id de la cuenta origen en Vinculacion (p. ej. 11920269)")
    ap.add_argument("--destino-cfg-id", help="solo si no se deduce: id de la cuenta destino en Vinculacion")
    ap.add_argument("--aplicar", action="store_true")
    ap.add_argument("--backup-dir", help="prueba offline: carpeta 'tablas' de una copia de seguridad")
    a = ap.parse_args()
    if not (a.ea or a.todos):
        ap.error("indica --ea (una o varias veces) o --todos")

    requests = key = None
    if a.backup_dir:
        cuentas = json.load(open(os.path.join(a.backup_dir, "accounts.json"), encoding="utf-8"))
        cfg = json.load(open(os.path.join(a.backup_dir, "app_config.json"), encoding="utf-8"))[0]["data"]
        todas = json.load(open(os.path.join(a.backup_dir, "closed_trades.json"), encoding="utf-8"))
    else:
        import requests
        key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or getpass.getpass("Clave service_role de Supabase (no se muestra): ").strip()
        cuentas = fetch_all(requests, a.url, key, "accounts", {"select": "id,mt5_login"})
        r = requests.get(f"{a.url}/rest/v1/app_config", params={"id": "eq.1", "select": "data"},
                         headers={"apikey": key, "Authorization": f"Bearer {key}"}, timeout=30)
        r.raise_for_status()
        cfg = r.json()[0]["data"]
        todas = None
    login_a_id = {str(c["mt5_login"]): str(c["id"]) for c in cuentas}
    for lg in (a.origen, a.destino):
        if lg not in login_a_id:
            sys.exit(f"No encuentro la cuenta {lg} en la tabla accounts")
    id_o, id_d = login_a_id[a.origen], login_a_id[a.destino]      # ids de la tabla de operaciones (closed_trades)
    mapp, mt5f, risks, ls = cfg.get("mappings", {}), cfg.setdefault("mt5_files", {}), cfg.setdefault("risks", {}), cfg.setdefault("linked_since", {})
    if id_o == id_d:
        sys.exit("Origen y destino son la misma cuenta")
    # La CONFIG usa otros ids (los de Myfxbook, p. ej. 11920269). Se deducen de los archivos MT5 vinculados:
    # "<EA>_<id de cuenta>" -> "ReportHistory-<login>.html".
    cont = collections.defaultdict(collections.Counter)
    for mk, v in mt5f.items():
        m = re.search(r"ReportHistory-(\d+)\.html", v or "")
        if m and "_" in mk:
            cont[m.group(1)][mk.rsplit("_", 1)[1]] += 1
    cfg_id = {lg: c.most_common(1)[0][0] for lg, c in cont.items()}
    id_oc = a.origen_cfg_id or cfg_id.get(a.origen)
    id_dc = a.destino_cfg_id or cfg_id.get(a.destino)
    if not id_oc or not id_dc:
        sys.exit(f"No puedo deducir el id de la app de la cuenta {a.origen if not id_oc else a.destino} (ningun EA la tiene "
                 f"vinculada todavia). Indicalo con --origen-cfg-id / --destino-cfg-id (el numero entre parentesis en Vinculacion).")

    # --- 1. EAs a trasladar (claves de la config) ---
    vinc_origen = [k for k, ids in mapp.items() if id_oc in [str(i) for i in (ids if isinstance(ids, list) else [ids])]]
    claves = []
    if a.todos:
        claves = [k for k in vinc_origen if not any(x in k for x in a.excepto)]
    else:
        for texto in a.ea:
            c = [k for k in vinc_origen if texto in k]
            if len(c) != 1:
                sys.exit(f'"{texto}": {"no esta vinculado a la cuenta origen" if not c else "encaja con varios: " + str(c)}')
            claves.append(c[0])
    claves = list(dict.fromkeys(claves))
    if not claves:
        sys.exit("No hay EAs que trasladar (puede que ya este hecho).")
    mg_insp = magics_de_inspeccion(a.inspeccion, a.origen)
    eas = []
    for k in claves:
        m = re.search(r"((?:Strategy|EURUSD_M1\S*\s+H1\s+\w+)\s*[\d.()]+\s*-\s*Improved\s*[\d.()]+)", k)
        n = nums(m.group(1) if m else k)
        eas.append({"key": k, "nums": n, "magics": set(mg_insp.get(n, set()))})
    print(f"Cuenta origen {a.origen} (id {id_o}) -> destino {a.destino} (id {id_d}); {len(eas)} EAs:")
    sin_magic = [e["key"] for e in eas if not e["magics"]]
    if sin_magic and a.inspeccion:
        print(f"  (!) sin magic en el informe (se reconocen solo por comentario): {len(sin_magic)}")

    # --- 2. Historial a mover ---
    if todas is not None:
        rows_o = [r for r in todas if str(r["account_id"]) == id_o]
        tickets_d = {str(r["ticket"]) for r in todas if str(r["account_id"]) == id_d}
    else:
        rows_o = fetch_all(requests, a.url, key, "closed_trades", {"select": "*", "account_id": f"eq.{id_o}"})
        tickets_d = {str(r["ticket"]) for r in fetch_all(requests, a.url, key, "closed_trades", {"select": "ticket", "account_id": f"eq.{id_d}"})}
    por_ea, ambiguas = collections.defaultdict(list), 0
    for r in rows_o:
        duenos = [e for e in eas if pertenece(r, e)]
        if len(duenos) > 1:
            ambiguas += 1
        elif duenos:
            por_ea[duenos[0]["key"]].append(r)
    choque = [str(r["ticket"]) for v in por_ea.values() for r in v if str(r["ticket"]) in tickets_d]
    if choque:
        sys.exit(f"ABORTO: {len(choque)} tickets ya existen en la cuenta destino, p. ej. {choque[:3]}")
    print("\nHISTORIAL que se mueve y VINCULACION que se cambia:")
    total = 0
    for e in eas:
        filas = por_ea.get(e["key"], [])
        fechas = sorted((r.get("close_time") or "")[:10] for r in filas)
        total += len(filas)
        nombre = re.sub(r"^(Strategy|EURUSD_M1_dukas H1 Short) ", "", e["key"])
        print(f"  {nombre:<40} {len(filas):>4} ops {fechas[0] if fechas else '-':>10} .. {fechas[-1] if fechas else '-':<10} "
              f"magic {','.join(sorted(e['magics'])) or '(por comentario)'}")
    print(f"  TOTAL {total} operaciones")
    if ambiguas:
        print(f"  (!) {ambiguas} filas encajan con varios EAs de la lista y se dejan SIN mover")
    sin_filas = [e["key"] for e in eas if not por_ea.get(e["key"])]
    if sin_filas:
        print(f"  (i) sin operaciones en el origen (solo cambia la vinculacion): {len(sin_filas)}")

    # --- 3. Cambios de config ---
    nuevo_file = f"ReportHistory-{a.destino}.html"
    cambios = []
    for e in eas:
        k = e["key"]
        ids = [str(i) for i in (mapp[k] if isinstance(mapp[k], list) else [mapp[k]])]
        nuevos = [id_dc if i == id_oc else i for i in ids]
        nuevos = list(dict.fromkeys(nuevos))
        mapp[k] = nuevos
        mt5f.pop(f"{k}_{id_oc}", None)
        mt5f[f"{k}_{id_dc}"] = nuevo_file
        rk_o, rk_d = f"risk_{k}_{id_oc}", f"risk_{k}_{id_dc}"
        if rk_o in risks:
            risks[rk_d] = risks.pop(rk_o)
        ls.pop(f"{k}_{id_oc}", None)
        ls.pop(f"{k}_{id_dc}", None)
        cambios.append((k, ids, nuevos))
    print(f"\nCONFIG: {len(cambios)} EAs pasan de la cuenta {id_oc} a la {id_dc} (archivo {nuevo_file}); se quitan sus fechas de vinculacion")
    otros = [(k, n) for k, i, n in cambios if len(n) > 1]
    if otros:
        print(f"  ({len(otros)} de ellos siguen vinculados ademas a otras cuentas, p. ej. la real: se respetan)")

    if not a.aplicar:
        print("\nSIMULACION: no se ha escrito nada. Para aplicar: --aplicar")
        return
    if requests is None:
        sys.exit("--aplicar necesita conexion a Supabase")
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    carpeta = os.path.dirname(os.path.abspath(__file__))
    # respaldo ANTES de escribir: filas a mover y config tal como estaba en Supabase
    r = requests.get(f"{a.url}/rest/v1/app_config", params={"id": "eq.1", "select": "data"},
                     headers={"apikey": key, "Authorization": f"Bearer {key}"}, timeout=30)
    r.raise_for_status()
    json.dump(r.json()[0]["data"], open(os.path.join(carpeta, f"respaldo_config_{ts}.json"), "w", encoding="utf-8"), ensure_ascii=False)
    json.dump([x for v in por_ea.values() for x in v], open(os.path.join(carpeta, f"respaldo_filas_{ts}.json"), "w", encoding="utf-8"), ensure_ascii=False)
    print(f"\nRespaldos guardados en {carpeta} (respaldo_config_{ts}.json y respaldo_filas_{ts}.json)")
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json", "Prefer": "return=minimal"}
    tks = [str(x["ticket"]) for v in por_ea.values() for x in v]
    for i in range(0, len(tks), 100):
        lista = ",".join('"' + t.replace('"', "") + '"' for t in tks[i:i + 100])
        r = requests.patch(f"{a.url}/rest/v1/closed_trades", params={"account_id": f"eq.{id_o}", "ticket": f"in.({lista})"},
                           headers=h, data=json.dumps({"account_id": int(id_d) if id_d.isdigit() else id_d}), timeout=120)
        if r.status_code >= 300:
            sys.exit(f"Error {r.status_code} moviendo historial (lote {i}): {r.text[:300]}\nLa config NO se ha tocado. Respaldo de filas en {carpeta}")
        print(f"  historial movido {min(i + 100, len(tks))}/{len(tks)}")
    r = requests.patch(f"{a.url}/rest/v1/app_config", params={"id": "eq.1"}, headers=h, data=json.dumps({"data": cfg}), timeout=60)
    if r.status_code >= 300:
        sys.exit(f"Error {r.status_code} guardando la config: {r.text[:300]}\nEl historial YA se movio; la config original esta en respaldo_config_{ts}.json")
    print("Config guardada. Hecho.")


if __name__ == "__main__":
    main()
