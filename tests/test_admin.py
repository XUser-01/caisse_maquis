"""Espace administrateur : pages, corrections, compte et statistiques."""
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest
from werkzeug.security import check_password_hash, generate_password_hash

from caisse_maquis.extensions import db
from caisse_maquis.models import (AjustementStock, Commande, Depense, JournalAdmin, LigneCommande, OperationHorsLigne,
                                  Paiement, Personnel, Perte, Produit, SessionCaisse)
from caisse_maquis.routes import statistiques


@pytest.fixture
def maquis(app):
    admin = Personnel(nom="Patron", role="ADMIN", mot_de_passe_hash=generate_password_hash("ancien-mdp"))
    caissier = Personnel(nom="Awa", role="CAISSIER", mot_de_passe_hash=generate_password_hash("caisse-123"))
    mariam = Personnel(nom="Mariam", role="SERVEUR")
    fanta = Personnel(nom="Fanta", role="SERVEUR")
    castel = Produit(nom="Castel Gros", categorie="Bière", quantite_en_stock=20,
                     prix_actuel=Decimal("900"), prix_achat=Decimal("750"))
    poulma = Produit(nom="Poulma", categorie="Vin", quantite_en_stock=4,
                     prix_actuel=Decimal("3000"), prix_achat=Decimal("1667"))
    db.session.add_all([admin, caissier, mariam, fanta, castel, poulma])
    db.session.flush()
    maintenant = datetime.now(timezone.utc)
    session_nuit = SessionCaisse(personnel_id=caissier.id_personnel, type_session="NUIT",
                                 debut=maintenant - timedelta(hours=3),
                                 montant_initial_cash=Decimal("22000"), montant_initial_om=Decimal("0"))
    db.session.add(session_nuit)
    db.session.flush()

    def ticket(numero, serveuse, lignes, statut="PAYEE", il_y_a=60):
        commande = Commande(session_id=session_nuit.id_session, serveuse_id=serveuse.id_personnel,
                            annee_iso=2026, semaine_iso=51, numero_ticket=numero, statut_paiement=statut,
                            heure_commande=maintenant - timedelta(minutes=il_y_a))
        db.session.add(commande)
        db.session.flush()
        total = 0
        for produit, quantite in lignes:
            db.session.add(LigneCommande(commande_id=commande.id_commande, produit_id=produit.id_produit,
                                         quantite=quantite, prix_unitaire=produit.prix_actuel,
                                         prix_achat_unitaire=produit.prix_achat))
            total += quantite * int(produit.prix_actuel)
        if statut == "PAYEE":
            db.session.add(Paiement(commande_id=commande.id_commande, mode_paiement="CASH", montant=total))
        return commande

    ticket(1, mariam, [(castel, 4)])
    ticket(2, mariam, [(poulma, 1), (castel, 1)])
    ticket(3, fanta, [(castel, 2)])
    attente = ticket(4, fanta, [(castel, 1)], statut="EN_ATTENTE", il_y_a=10)
    depense = Depense(session_id=session_nuit.id_session, personnel_id=caissier.id_personnel,
                      motif="Glace", montant=Decimal("1000"))
    perte = Perte(produit_id=castel.id_produit, personnel_id=caissier.id_personnel, quantite=2,
                  motif="Bouteille cassée")
    conflit = OperationHorsLigne(uuid="op-1", type_operation="paiement", personnel_id=caissier.id_personnel,
                                 statut="CONFLIT", message="Stock insuffisant")
    db.session.add_all([depense, perte, conflit])
    db.session.commit()
    return {"admin": admin.id_personnel, "caissier": caissier.id_personnel, "mariam": mariam.id_personnel,
            "fanta": fanta.id_personnel, "castel": castel.id_produit, "attente": attente.id_commande,
            "depense": depense.id_depense, "perte": perte.id_perte, "conflit": conflit.id_operation,
            "session": session_nuit.id_session}


def connecter_admin(client, maquis):
    with client.session_transaction() as s:
        s["personnel_id"] = maquis["admin"]
        s["role"] = "ADMIN"


@pytest.mark.parametrize("chemin", [
    "/administration/", "/administration/produits", "/administration/equipe", "/administration/activite",
    "/administration/rapports", "/administration/compte",
])
def test_toutes_les_pages_admin_s_affichent(client, maquis, chemin):
    connecter_admin(client, maquis)
    reponse = client.get(chemin)
    assert reponse.status_code == 200, chemin
    assert "Traceback" not in reponse.get_data(as_text=True)


def test_fiche_d_une_serveuse(client, maquis):
    connecter_admin(client, maquis)
    page = client.get(f"/administration/equipe/{maquis['mariam']}").get_data(as_text=True)
    assert "Mariam" in page and "7 500" in page.replace("\u202f", " ").replace("\xa0", " ")


def test_pages_admin_refusees_au_caissier(client, maquis):
    with client.session_transaction() as s:
        s["personnel_id"] = maquis["caissier"]
        s["role"] = "CAISSIER"
    assert client.get("/administration/produits").status_code == 302


def test_performance_des_serveuses(app, maquis):
    debut = datetime.now(timezone.utc) - timedelta(days=1)
    fin = datetime.now(timezone.utc) + timedelta(days=1)
    perf = statistiques.performance_equipe(debut, fin)
    assert [f["personne"].nom for f in perf] == ["Mariam", "Fanta"]
    mariam, fanta = perf
    assert (int(mariam["chiffre"]), mariam["tickets"], int(mariam["panier"])) == (7500, 2, 3750)
    assert mariam["part"] == 81 and fanta["part"] == 19
    assert int(mariam["marge"]) == 4 * 150 + 1333 + 150
    assert mariam["top_produits"][0] == ("Castel Gros", 5)
    assert mariam["rang"] == 1


def test_comparaison_et_heures(app, maquis):
    fin = datetime.now(timezone.utc) + timedelta(hours=1)
    debut = fin - timedelta(days=1)
    comp = statistiques.comparaison(debut, fin)
    assert int(comp["actuel"]["chiffre"]) == 9300 and comp["precedent"]["chiffre"] == 0
    assert comp["evolution"]["chiffre"] is None
    temps = statistiques.repartition_temps(debut, fin)
    assert sum(int(h["chiffre"]) for h in temps["heures"]) == 9300


def test_corriger_le_stock_garde_l_historique(client, maquis):
    connecter_admin(client, maquis)
    client.post(f"/administration/produits/{maquis['castel']}/stock", data={"quantite": "12", "motif": "Inventaire"})
    assert db.session.get(Produit, maquis["castel"]).quantite_en_stock == 12
    ajustement = db.session.query(AjustementStock).one()
    assert (ajustement.quantite_avant, ajustement.quantite_apres) == (20, 12)
    assert db.session.query(JournalAdmin).filter_by(action="Stock corrigé").count() == 1


def test_corriger_le_stock_exige_un_motif(client, maquis):
    connecter_admin(client, maquis)
    client.post(f"/administration/produits/{maquis['castel']}/stock", data={"quantite": "12", "motif": ""})
    assert db.session.get(Produit, maquis["castel"]).quantite_en_stock == 20


def test_renommer_une_serveuse(client, maquis):
    connecter_admin(client, maquis)
    client.post(f"/administration/equipe/{maquis['fanta']}/nom", data={"nom": "Fanta K."})
    assert db.session.get(Personnel, maquis["fanta"]).nom == "Fanta K."
    # nom déjà pris
    client.post(f"/administration/equipe/{maquis['fanta']}/nom", data={"nom": "mariam"})
    assert db.session.get(Personnel, maquis["fanta"]).nom == "Fanta K."


def test_annuler_seulement_un_ticket_en_attente(client, maquis):
    connecter_admin(client, maquis)
    client.post(f"/administration/tickets/{maquis['attente']}/annuler")
    assert db.session.get(Commande, maquis["attente"]).statut_paiement == "ANNULEE"
    paye = db.session.query(Commande).filter_by(numero_ticket=1).one()
    client.post(f"/administration/tickets/{paye.id_commande}/annuler")
    assert db.session.get(Commande, paye.id_commande).statut_paiement == "PAYEE"


def test_reattribuer_un_ticket(client, maquis):
    connecter_admin(client, maquis)
    paye = db.session.query(Commande).filter_by(numero_ticket=3).one()
    client.post(f"/administration/tickets/{paye.id_commande}/serveuse", data={"serveuse_id": maquis["mariam"],
                                                                           "retour": "/administration/activite"})
    assert db.session.get(Commande, paye.id_commande).serveuse_id == maquis["mariam"]


def test_corriger_et_supprimer_une_depense(client, maquis):
    connecter_admin(client, maquis)
    client.post(f"/administration/depenses/{maquis['depense']}", data={"motif": "Glace", "montant": "1500"})
    assert int(db.session.get(Depense, maquis["depense"]).montant) == 1500
    client.post(f"/administration/depenses/{maquis['depense']}/supprimer")
    assert db.session.get(Depense, maquis["depense"]) is None


def test_annuler_une_perte_remet_le_stock(client, maquis):
    connecter_admin(client, maquis)
    client.post(f"/administration/pertes/{maquis['perte']}/supprimer")
    assert db.session.get(Produit, maquis["castel"]).quantite_en_stock == 22
    assert db.session.get(Perte, maquis["perte"]) is None


def test_marquer_une_vente_hors_ligne_verifiee(client, maquis):
    connecter_admin(client, maquis)
    assert "1 vente hors ligne à vérifier" in client.get("/administration/").get_data(as_text=True)
    client.post(f"/administration/hors-ligne/{maquis['conflit']}/verifiee")
    operation = db.session.get(OperationHorsLigne, maquis["conflit"])
    assert operation.verifiee_le is not None and operation.verifiee_par_id == maquis["admin"]
    assert "vente hors ligne à vérifier" not in client.get("/administration/").get_data(as_text=True)


def test_l_admin_change_son_nom_et_son_mot_de_passe(client, maquis):
    connecter_admin(client, maquis)
    client.post("/administration/compte/nom", data={"nom": "Seguerim"})
    admin = db.session.get(Personnel, maquis["admin"])
    assert admin.nom == "Seguerim"

    client.post("/administration/compte/mot-de-passe",
                data={"actuel": "faux", "nouveau": "nouveau-mdp", "confirmation": "nouveau-mdp"})
    assert check_password_hash(db.session.get(Personnel, maquis["admin"]).mot_de_passe_hash, "ancien-mdp")
    client.post("/administration/compte/mot-de-passe",
                data={"actuel": "ancien-mdp", "nouveau": "nouveau-mdp", "confirmation": "autre"})
    assert check_password_hash(db.session.get(Personnel, maquis["admin"]).mot_de_passe_hash, "ancien-mdp")
    client.post("/administration/compte/mot-de-passe",
                data={"actuel": "ancien-mdp", "nouveau": "nouveau-mdp", "confirmation": "nouveau-mdp"})
    assert check_password_hash(db.session.get(Personnel, maquis["admin"]).mot_de_passe_hash, "nouveau-mdp")

    # on se reconnecte avec le nouveau nom et le nouveau mot de passe
    client.get("/deconnexion")
    reponse = client.post("/connexion", data={"nom": "Seguerim", "mot_de_passe": "nouveau-mdp"})
    assert reponse.status_code == 302
    with client.session_transaction() as s:
        assert s.get("personnel_id") == maquis["admin"]


def test_retour_vers_un_autre_site_ignore(client, maquis):
    connecter_admin(client, maquis)
    reponse = client.post(f"/administration/pertes/{maquis['perte']}/supprimer",
                          data={"retour": "//exemple.com/piege"})
    assert reponse.headers["Location"].startswith("/administration/activite")


def test_benefice_net_du_jour(app, maquis):
    fin = datetime.now(timezone.utc) + timedelta(hours=1)
    debut = fin - timedelta(days=1)
    b = statistiques.bilan(debut, fin)
    # ventes 9300, achats : 7 Castel × 750 + 1 Poulma × 1667 = 6917 → brut 2383
    assert int(b["marge"]) == 2383
    # dépense 1000, perte 2 Castel × 750 = 1500
    assert (int(b["depenses"]), int(b["pertes"]), int(b["benefice_net"])) == (1000, 1500, -117)


def test_tableau_de_bord_montre_le_benefice(client, maquis):
    connecter_admin(client, maquis)
    page = client.get("/administration/").get_data(as_text=True)
    assert "Bénéfice aujourd’hui" in page
