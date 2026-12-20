"""Importe un catalogue de boissons (CSV) dans la table produit.

Par défaut, le script ne fait qu'afficher ce qu'il changerait : rien n'est écrit.
Ajouter --appliquer pour enregistrer.

    python scripts/importer_catalogue.py                      # aperçu avec data/catalogue_boissons.csv
    python scripts/importer_catalogue.py --appliquer          # enregistre dans la base de DATABASE_URL
    python scripts/importer_catalogue.py autre.csv --appliquer

Colonnes du CSV : nom, categorie, prix_vente, prix_achat (prix_achat peut être vide).

Règles :
- un produit est reconnu par son nom, sans tenir compte des majuscules ;
- un nouveau produit est créé avec un stock de 0 (le stock se renseigne au réapprovisionnement) ;
- un produit existant garde son stock ; son prix de vente et sa catégorie sont mis à jour,
  son prix d'achat aussi sauf si la case du CSV est vide ;
- un produit absent du CSV n'est pas touché.
"""
import argparse
import csv
import pathlib
import sys
from decimal import Decimal

RACINE = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(RACINE))

FICHIER_PAR_DEFAUT = RACINE / "data" / "catalogue_boissons.csv"


class LigneInvalide(ValueError):
    pass


def lire_catalogue(chemin):
    produits, vus = [], set()
    with open(chemin, newline="", encoding="utf-8") as f:
        for numero, ligne in enumerate(csv.DictReader(f), start=2):
            nom = " ".join((ligne.get("nom") or "").split())
            if not nom:
                continue
            if nom.lower() in vus:
                raise LigneInvalide(f"ligne {numero} : {nom} apparaît deux fois")
            vus.add(nom.lower())
            try:
                prix_vente = Decimal(ligne["prix_vente"].strip())
                achat = (ligne.get("prix_achat") or "").strip()
                prix_achat = Decimal(achat) if achat else None
            except Exception as exc:
                raise LigneInvalide(f"ligne {numero} : prix illisible pour {nom}") from exc
            if prix_vente < 0 or (prix_achat is not None and prix_achat < 0):
                raise LigneInvalide(f"ligne {numero} : prix négatif pour {nom}")
            if len(nom) > 100:
                raise LigneInvalide(f"ligne {numero} : nom trop long")
            categorie = (ligne.get("categorie") or "").strip()[:50] or None
            produits.append({"nom": nom, "categorie": categorie,
                             "prix_vente": prix_vente, "prix_achat": prix_achat})
    return produits


def importer(produits, session, Produit):
    """Applique le catalogue dans la session (sans valider). Renvoie (crees, modifies, inchanges)."""
    existants = {p.nom.lower(): p for p in session.query(Produit).all()}
    crees, modifies, inchanges = [], [], 0
    for ligne in produits:
        produit = existants.get(ligne["nom"].lower())
        if produit is None:
            session.add(Produit(nom=ligne["nom"], categorie=ligne["categorie"],
                                prix_actuel=ligne["prix_vente"], prix_achat=ligne["prix_achat"],
                                quantite_en_stock=0, actif=True))
            crees.append(ligne["nom"])
            continue
        changements = []
        if produit.prix_actuel != ligne["prix_vente"]:
            changements.append(f"prix {int(produit.prix_actuel)} → {int(ligne['prix_vente'])}")
            produit.prix_actuel = ligne["prix_vente"]
        if ligne["prix_achat"] is not None and produit.prix_achat != ligne["prix_achat"]:
            avant = "vide" if produit.prix_achat is None else int(produit.prix_achat)
            changements.append(f"achat {avant} → {int(ligne['prix_achat'])}")
            produit.prix_achat = ligne["prix_achat"]
        if ligne["categorie"] and produit.categorie != ligne["categorie"]:
            changements.append(f"catégorie {produit.categorie or 'vide'} → {ligne['categorie']}")
            produit.categorie = ligne["categorie"]
        if changements:
            modifies.append(f"{produit.nom} : {', '.join(changements)}")
        else:
            inchanges += 1
    return crees, modifies, inchanges


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("fichier", nargs="?", default=str(FICHIER_PAR_DEFAUT))
    parser.add_argument("--appliquer", action="store_true", help="enregistrer dans la base")
    args = parser.parse_args(argv)

    try:
        produits = lire_catalogue(args.fichier)
    except (OSError, LigneInvalide) as exc:
        print(f"Catalogue refusé : {exc}")
        return 1

    from caisse_maquis import create_app
    from caisse_maquis.extensions import db
    from caisse_maquis.models import Produit

    app = create_app()
    with app.app_context():
        crees, modifies, inchanges = importer(produits, db.session, Produit)
        print(f"{len(produits)} produits lus dans {pathlib.Path(args.fichier).name}")
        print(f"- {len(crees)} à créer (stock 0)")
        for nom in crees:
            print(f"    + {nom}")
        print(f"- {len(modifies)} à modifier")
        for detail in modifies:
            print(f"    ~ {detail}")
        print(f"- {inchanges} déjà à jour")
        if args.appliquer:
            db.session.commit()
            print("Enregistré.")
        else:
            db.session.rollback()
            print("Aperçu seulement : rien n'a été écrit. Ajouter --appliquer pour enregistrer.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
