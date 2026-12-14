#!/usr/bin/env bash
# Sauvegarde complète de la base PostgreSQL dans sauvegardes/.
# Usage : DATABASE_URL="postgresql://..." ./scripts/sauvegarde_base.sh
# Restaurer : pg_restore --no-owner --no-acl -d "URL_CIBLE" sauvegardes/FICHIER.dump
set -euo pipefail
: "${DATABASE_URL:?Définissez DATABASE_URL (adresse de la base à sauvegarder)}"
URL="${DATABASE_URL/postgresql+psycopg:/postgresql:}"
mkdir -p sauvegardes
FICHIER="sauvegardes/caisse_$(date +%Y-%m-%d_%H%M).dump"
pg_dump --format=custom --no-owner --no-acl --dbname="$URL" --file="$FICHIER"
echo "Sauvegarde écrite : $FICHIER"
