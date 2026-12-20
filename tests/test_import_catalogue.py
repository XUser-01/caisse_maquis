"""Import du catalogue de boissons (scripts/importer_catalogue.py)."""
import importlib.util
import pathlib
from decimal import Decimal

import pytest

from caisse_maquis.extensions import db
from caisse_maquis.models import Produit

RACINE = pathlib.Path(__file__).resolve().parent.parent
spec = importlib.util.spec_from_file_location("importer_catalogue", RACINE / "scripts" / "importer_catalogue.py")
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)


def test_le_catalogue_fourni_se_lit_sans_erreur():
    produits = module.lire_catalogue(module.FICHIER_PAR_DEFAUT)
    assert len(produits) == 112
    noms = {p["nom"] for p in produits}
    assert {"Castel Gros", "Poulma", "Vat's 69", "J.P Chenet (rouge)"} <= noms
    # l'ancien prix a été retiré des noms
    assert not any(p["nom"].endswith("F") and p["nom"][-2].isdigit() for p in produits)


def test_import_cree_puis_met_a_jour_sans_toucher_au_stock(app, tmp_path):
    db.session.add(Produit(nom="CASTEL GROS", prix_actuel=Decimal("800"), prix_achat=Decimal("700"),
                           quantite_en_stock=24))
    db.session.commit()
    csv = tmp_path / "c.csv"
    csv.write_text("nom,categorie,prix_vente,prix_achat\n"
                   "Castel Gros,Bière,900,750\n"
                   "Royal Circle,Spiritueux,4000,\n", encoding="utf-8")

    crees, modifies, inchanges = module.importer(module.lire_catalogue(csv), db.session, Produit)
    db.session.commit()
    assert crees == ["Royal Circle"] and len(modifies) == 1 and inchanges == 0
    castel = db.session.query(Produit).filter_by(nom="CASTEL GROS").one()
    assert (int(castel.prix_actuel), int(castel.prix_achat), castel.quantite_en_stock) == (900, 750, 24)
    royal = db.session.query(Produit).filter_by(nom="Royal Circle").one()
    assert royal.prix_achat is None and royal.quantite_en_stock == 0

    # Relancer ne change plus rien
    assert module.importer(module.lire_catalogue(csv), db.session, Produit) == ([], [], 2)


def test_doublon_dans_le_csv_refuse(tmp_path):
    csv = tmp_path / "c.csv"
    csv.write_text("nom,categorie,prix_vente,prix_achat\nCoca,Sucrerie,600,450\nCOCA,Sucrerie,600,350\n",
                   encoding="utf-8")
    with pytest.raises(module.LigneInvalide):
        module.lire_catalogue(csv)
