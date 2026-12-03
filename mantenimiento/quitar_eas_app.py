#!/usr/bin/env python
"""Elimina varios EAs de la app de una vez (equivale a pulsar «Eliminar» en Estrategias para cada uno).

Hace lo mismo que /api/ea/delete de la app, pero en lote y CON RESPALDO previo:
  - borra sus filas de ea_backtest_stats y ea_backtest_daily,
  - borra su .sqx/.html del bucket ea-files,
  - quita su rastro de la config (ea_estados, mappings, mc95, ea_notes, risks, mt5_files, linked_since).
NO toca closed_trades: el historial de operaciones sigue en la base (cuentas y ZIP).
NO toca MetaTrader: haz ANTES lo de MT5 (gráfico cerrado, sin posiciones ni pendientes), si no el EA
seguiria operando sin que la app lo reconozca.

Respaldo (en la carpeta del script): respaldo_config_<ts>.json, respaldo_eas_<ts>.json (filas) y
respaldo_storage_<ts>\\ (archivos .sqx/.html), para poder reponerlos si fuera preciso.

Uso (PowerShell):
    py quitar_eas_app.py --ea 3.1.16 --ea 1.8.24 --ea "6.3.15(2)"            # SIMULACION
    py quitar_eas_app.py --ea 3.1.16 --ea 1.8.24 --ea "6.3.15(2)" --aplicar  # escribe
Cada --ea es el numero tal como sale en la app (sin «Strategy» ni «- Improved ...»). Si un numero encaja con
mas de un EA, o con ninguno, se aborta sin tocar nada. Pide la clave service_role (no se guarda ni se muestra).
"""
import argparse
import datetime
import getpass
import json
import os
import sys
import urllib.parse

DEFAULT_URL = "https://muvioeiwhiwlcvbqiljn.supabase.co"
BUCKET = "ea-files"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("SUPABASE_URL", DEFAULT_URL))
    ap.add_argument("--ea", action="append", required=True, help='numero del EA, p. ej. 3.1.16 o "6.3.15(2)" (repetible)')
    ap.add_argument("--aplicar", action="store_true")
    a = ap.parse_args()

    import requests
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or getpass.getpass("Clave service_role de Supabase (no se muestra): ").strip()
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}

    def get(tabla, params):
        out, off = [], 0
        while True:
            r = requests.get(f"{a.url}/rest/v1/{tabla}", params={**params, "limit": 1000, "offset": off}, headers=h, timeout=60)
            r.raise_for_status()
            rows = r.json()
            out += rows
            if len(rows) < 1000:
                return out
            off += 1000

    r = requests.get(f"{a.url}/rest/v1/app_config", params={"id": "eq.1", "select": "data"}, headers=h, timeout=30)
    r.raise_for_status()
    cfg = r.json()[0]["data"]
    stats = get("ea_backtest_stats", {"select": "ea_name"})
    nombres = set(s["ea_name"] for s in stats)
    for sec in ("ea_estados", "mappings", "mc95", "ea_notes"):
        nombres |= {k for k in (cfg.get(sec) or {}) if not k.startswith("__desc__")}

    # --- resolver cada numero a UN nombre completo ---
    claves = []
    for n in a.ea:
        pref = f"Strategy {n.strip()} "
        enc = sorted(k for k in nombres if k.startswith(pref))
        if len(enc) != 1:
            sys.exit(f"«{n}» encaja con {len(enc)} EAs ({enc or 'ninguno'}). No toco nada.")
        claves.append(enc[0])
    if len(set(claves)) != len(claves):
        sys.exit("Hay EAs repetidos en la lista. No toco nada.")

    print("EAs que se eliminarian de la app:")
    for k in claves:
        mp = (cfg.get("mappings") or {}).get(k)
        print(f"  - {k}   cuentas vinculadas (ids Myfxbook): {mp}  estado: {(cfg.get('ea_estados') or {}).get(k)}")

    if not a.aplicar:
        print("\nSIMULACION: no se ha escrito nada. Para aplicar: --aplicar")
        return

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    aqui = os.path.dirname(os.path.abspath(__file__))
    # --- respaldo: config, filas y archivos ---
    json.dump(cfg, open(os.path.join(aqui, f"respaldo_config_{ts}.json"), "w", encoding="utf-8"), ensure_ascii=False)
    filas = {}
    for k in claves:
        q = urllib.parse.quote(k, safe="")
        filas[k] = {
            "ea_backtest_stats": get("ea_backtest_stats", {"select": "*", "ea_name": f"eq.{k}"}),
            "ea_backtest_daily": get("ea_backtest_daily", {"select": "*", "ea_name": f"eq.{k}"}),
        }
    json.dump(filas, open(os.path.join(aqui, f"respaldo_eas_{ts}.json"), "w", encoding="utf-8"), ensure_ascii=False)
    carpeta = os.path.join(aqui, f"respaldo_storage_{ts}")
    os.makedirs(carpeta, exist_ok=True)
    for k in claves:
        for ext in (".sqx", ".html"):
            rr = requests.get(f"{a.url}/storage/v1/object/{BUCKET}/{urllib.parse.quote(k + ext)}", headers=h, timeout=120)
            if rr.status_code == 200:
                open(os.path.join(carpeta, k + ext), "wb").write(rr.content)
    print(f"Respaldo guardado en {aqui} (respaldo_config_{ts}.json, respaldo_eas_{ts}.json, respaldo_storage_{ts}\\)")

    # --- borrar en la base y el storage ---
    for k in claves:
        for tabla in ("ea_backtest_daily", "ea_backtest_stats"):
            rr = requests.delete(f"{a.url}/rest/v1/{tabla}", params={"ea_name": f"eq.{k}"}, headers=h, timeout=60)
            rr.raise_for_status()
    requests.delete(f"{a.url}/storage/v1/object/{BUCKET}", headers=h, timeout=60,
                    json={"prefixes": [k + ext for k in claves for ext in (".sqx", ".html")]})

    # --- limpiar la config (igual que /api/ea/delete + linked_since) ---
    for k in claves:
        for sec in ("ea_estados", "mappings", "mc95"):
            (cfg.get(sec) or {}).pop(k, None)
        notas = cfg.get("ea_notes") or {}
        notas.pop(k, None)
        notas.pop(f"__desc__{k}", None)
        for sec, pref in (("risks", f"risk_{k}_"), ("mt5_files", f"{k}_"), ("linked_since", f"{k}_")):
            d = cfg.get(sec) or {}
            for kk in [x for x in d if x.startswith(pref)]:
                d.pop(kk, None)
    rr = requests.patch(f"{a.url}/rest/v1/app_config", params={"id": "eq.1"},
                        headers={**h, "Prefer": "return=minimal"}, data=json.dumps({"data": cfg}), timeout=60)
    if rr.status_code >= 300:
        sys.exit(f"Error {rr.status_code} al escribir la config: {rr.text[:300]}")
    print(f"Hecho: {len(claves)} EAs eliminados de la app.")


if __name__ == "__main__":
    main()
