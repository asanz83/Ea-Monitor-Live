#!/usr/bin/env python
"""Quita la fecha de vinculacion (linked_since) de unos EAs en una cuenta, para que la app vuelva a usar la fecha
real de su PRIMERA OPERACION como antiguedad.

Por que existe: al vincular un EA a una cuenta se guarda la fecha de hoy salvo que la app ya tenga cargado su
historial en esa cuenta. Si se vincula justo despues de mover el historial (reasignar_historial_ea.py), puede
guardarse "hoy" y el EA pasa a salir con 0 meses en demo. Sin esa fecha, la app usa la de su primera operacion
(prioridad: fecha manual > primera operacion real > fecha del archivo), que es la correcta.

Uso (PowerShell, en tu PC):
    py quitar_fecha_vinculacion.py --fase1           # SIMULACION: muestra que quitaria, no escribe
    py quitar_fecha_vinculacion.py --fase1 --aplicar # escribe (guarda antes un respaldo de la config en .json)
Otros casos: --cuenta 12110942 --ea "15.5.19 - Improved 1.7.19" (repetible)   [--cuenta = id de la cuenta en la app]
Pide la clave service_role (no se guarda ni se muestra).
"""
import argparse
import datetime
import getpass
import json
import os
import sys

DEFAULT_URL = "https://muvioeiwhiwlcvbqiljn.supabase.co"
FASE1 = {"cuenta": "12110942", "eas": ["18.9.27 - Improved 4.1.20", "15.5.19 - Improved 1.7.19", "44.1.21 - Improved 5.7.26"]}


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("SUPABASE_URL", DEFAULT_URL))
    ap.add_argument("--fase1", action="store_true", help="los 3 EAs trasladados a Incubacion 001 (id de cuenta 12110942)")
    ap.add_argument("--cuenta", help="id de la cuenta en la app (no el login de MT5)")
    ap.add_argument("--ea", action="append", default=[], help='"15.5.19 - Improved 1.7.19" (repetible)')
    ap.add_argument("--aplicar", action="store_true")
    a = ap.parse_args()
    if a.fase1:
        a.cuenta, a.ea = FASE1["cuenta"], FASE1["eas"]
    if not (a.cuenta and a.ea):
        ap.error("indica --fase1 o bien --cuenta y al menos un --ea")

    import requests
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or getpass.getpass("Clave service_role de Supabase (no se muestra): ").strip()
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    r = requests.get(f"{a.url}/rest/v1/app_config", params={"id": "eq.1", "select": "data"}, headers=h, timeout=30)
    r.raise_for_status()
    cfg = r.json()[0]["data"]
    ls = cfg.get("linked_since") or {}

    quitar = []
    for nombre in a.ea:
        for k in list(ls):
            if k.endswith(f"_{a.cuenta}") and k[: -len(a.cuenta) - 1].endswith(nombre):
                quitar.append(k)
    print(f"linked_since: {len(ls)} entradas en total. A quitar ({len(quitar)}):")
    for k in quitar:
        print(f"  {k} = {ls[k]}")
    if not quitar:
        sys.exit("Nada que quitar (puede que ya este hecho).")
    if not a.aplicar:
        print("\nSIMULACION: no se ha escrito nada. Para aplicar: --aplicar")
        return

    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    resp = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"respaldo_config_{ts}.json")
    json.dump(cfg, open(resp, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"\nRespaldo de la config completa: {resp}")
    for k in quitar:
        del ls[k]
    cfg["linked_since"] = ls
    r = requests.patch(f"{a.url}/rest/v1/app_config", params={"id": "eq.1"},
                       headers={**h, "Prefer": "return=minimal"}, data=json.dumps({"data": cfg}), timeout=60)
    if r.status_code >= 300:
        sys.exit(f"Error {r.status_code}: {r.text[:300]}")
    print("Hecho.")


if __name__ == "__main__":
    main()
