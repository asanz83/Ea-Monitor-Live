#!/usr/bin/env python
"""Retira una cuenta de la vigilancia de la app: sin avisos de Telegram de «cuenta sin reportar» y fuera del panel en vivo.

Para cuando una cuenta demo se borra en el broker o se deja de usar (el reportero deja de enviar datos y, sin esto,
la app avisaria una y otra vez). NO borra nada: el historial de la cuenta sigue en la base para sus EAs y el ZIP.
Se guarda en la config como `retired_logins` (lista de logins MT5).

Uso (PowerShell, en tu PC):
    py retirar_cuenta.py --login 3000094171            # SIMULACION
    py retirar_cuenta.py --login 3000094171 --aplicar  # escribe (respaldo de la config antes)
    py retirar_cuenta.py --login 3000094171 --reactivar --aplicar   # la vuelve a vigilar
Pide la clave service_role (no se guarda ni se muestra).
"""
import argparse
import datetime
import getpass
import json
import os
import sys

DEFAULT_URL = "https://muvioeiwhiwlcvbqiljn.supabase.co"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--url", default=os.environ.get("SUPABASE_URL", DEFAULT_URL))
    ap.add_argument("--login", required=True, help="login MT5 de la cuenta")
    ap.add_argument("--reactivar", action="store_true", help="quitarla de la lista de retiradas")
    ap.add_argument("--aplicar", action="store_true")
    a = ap.parse_args()

    import requests
    key = os.environ.get("SUPABASE_SERVICE_ROLE_KEY") or getpass.getpass("Clave service_role de Supabase (no se muestra): ").strip()
    h = {"apikey": key, "Authorization": f"Bearer {key}", "Content-Type": "application/json"}
    r = requests.get(f"{a.url}/rest/v1/accounts", params={"mt5_login": f"eq.{a.login}", "select": "id,label,last_seen_at"}, headers=h, timeout=30)
    r.raise_for_status()
    if not r.json():
        sys.exit(f"No encuentro la cuenta {a.login} en la tabla accounts")
    cu = r.json()[0]
    r = requests.get(f"{a.url}/rest/v1/app_config", params={"id": "eq.1", "select": "data"}, headers=h, timeout=30)
    r.raise_for_status()
    cfg = r.json()[0]["data"]
    ret = [str(x) for x in (cfg.get("retired_logins") or [])]
    print(f"Cuenta {a.login} = «{cu.get('label')}» (ultimo dato: {cu.get('last_seen_at')}). Retiradas ahora: {ret or 'ninguna'}")
    if a.reactivar:
        if a.login not in ret:
            sys.exit("No estaba retirada.")
        ret.remove(a.login)
    else:
        if a.login in ret:
            sys.exit("Ya estaba retirada.")
        ret.append(a.login)
    print(f"Quedaria: {ret or 'ninguna'}")
    if not a.aplicar:
        print("\nSIMULACION: no se ha escrito nada. Para aplicar: --aplicar")
        return
    ts = datetime.datetime.now().strftime("%Y%m%d_%H%M%S")
    resp = os.path.join(os.path.dirname(os.path.abspath(__file__)), f"respaldo_config_{ts}.json")
    json.dump(cfg, open(resp, "w", encoding="utf-8"), ensure_ascii=False)
    print(f"Respaldo de la config: {resp}")
    cfg["retired_logins"] = ret
    r = requests.patch(f"{a.url}/rest/v1/app_config", params={"id": "eq.1"},
                       headers={**h, "Prefer": "return=minimal"}, data=json.dumps({"data": cfg}), timeout=60)
    if r.status_code >= 300:
        sys.exit(f"Error {r.status_code}: {r.text[:300]}")
    print("Hecho.")


if __name__ == "__main__":
    main()
