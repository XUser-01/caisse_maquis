#!/usr/bin/env bash
# Copie toutes les données d'une base PostgreSQL vers une autre
# (par exemple de Render vers Neon). La base cible doit être vide.
# Usage :
#   SOURCE_URL="postgresql://...render..." CIBLE_URL="postgresql://...neon..." ./scripts/migrer_base.sh
# Utilisez l'adresse « directe » de Neon (sans -pooler) pour cette copie.
set -euo pipefail
: "${SOURCE_URL:?Définissez SOURCE_URL (base de départ)}"
: "${CIBLE_URL:?Définissez CIBLE_URL (nouvelle base)}"
SOURCE="${SOURCE_URL/postgresql+psycopg:/postgresql:}"
CIBLE="${CIBLE_URL/postgresql+psycopg:/postgresql:}"
mkdir -p sauvegardes
FICHIER="sauvegardes/migration_$(date +%Y-%m-%d_%H%M).dump"
pg_dump --format=custom --no-owner --no-acl --dbname="$SOURCE" --file="$FICHIER"
pg_restore --no-owner --no-acl --dbname="$CIBLE" "$FICHIER"
echo "Données copiées. Copie de sécurité gardée dans $FICHIER"
