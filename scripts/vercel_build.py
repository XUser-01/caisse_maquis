"""Étape de construction sur Vercel (lancée par « buildCommand » dans vercel.json).

1. Copie caisse_maquis/static/ vers public/static/ : sur Vercel, les fichiers
   statiques doivent être dans public/ pour être servis directement (CDN).
   Les adresses restent les mêmes (/static/css/style.css…).
2. Applique les migrations de la base (flask db upgrade) si DATABASE_URL est
   définie, pour que les tables soient à jour avant la mise en ligne.
   Mettre SAUTER_MIGRATIONS=1 pour ne pas le faire.
"""
import os
import pathlib
import shutil
import subprocess
import sys

RACINE = pathlib.Path(__file__).resolve().parent.parent


def copier_statiques():
    source = RACINE / "caisse_maquis" / "static"
    cible = RACINE / "public" / "static"
    if cible.exists():
        shutil.rmtree(cible)
    shutil.copytree(source, cible)
    print(f"Fichiers statiques copiés vers {cible.relative_to(RACINE)}")


def migrer():
    if os.environ.get("SAUTER_MIGRATIONS") == "1":
        print("Migrations sautées (SAUTER_MIGRATIONS=1).")
        return
    if not os.environ.get("DATABASE_URL"):
        print("DATABASE_URL absente : migrations non appliquées.")
        return
    subprocess.run([sys.executable, "-m", "flask", "--app", "app", "db", "upgrade"], cwd=RACINE, check=True)


if __name__ == "__main__":
    copier_statiques()
    migrer()
