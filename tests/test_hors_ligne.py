"""Synchronisation des opérations faites sans réseau (routes/synchro.py)."""
import uuid
from datetime import datetime, timedelta, timezone
from decimal import Decimal

import pytest

from caisse_maquis.extensions import db
from caisse_maquis.models import (
    Avoir, Commande, Depense, OperationHorsLigne, Paiement, Personnel, Produit, SessionCaisse,
)

URL = "/caisse/api/synchroniser"


@pytest.fixture
def caisse(app):
    caissier = Personnel(nom="Awa", role="CAISSIER", mot_de_passe_hash="x")
    autre = Personnel(nom="Issa", role="CAISSIER", mot_de_passe_hash="x")
    serveuse = Personnel(nom="Mariam", role="SERVEUR")
    biere = Produit(nom="Castel gros", quantite_en_stock=10, prix_actuel=Decimal("900"), prix_achat=Decimal("750"))
    soda = Produit(nom="Coca", quantite_en_stock=2, prix_actuel=Decimal("600"), prix_achat=Decimal("450"))
    db.session.add_all([caissier, autre, serveuse, biere, soda])
    db.session.flush()
    debut = datetime.now(timezone.utc) - timedelta(hours=2)
    session_caisse = SessionCaisse(personnel_id=caissier.id_personnel, type_session="JOUR", debut=debut,
                                   montant_initial_cash=Decimal("22000"), montant_initial_om=Decimal("0"))
    db.session.add(session_caisse)
    db.session.commit()
    return {"caissier": caissier.id_personnel, "autre": autre.id_personnel, "serveuse": serveuse.id_personnel,
            "biere": biere.id_produit, "soda": soda.id_produit, "session": session_caisse.id_session}


def connecter(client, personnel_id, role="CAISSIER"):
    with client.session_transaction() as s:
        s["personnel_id"] = personnel_id
        s["role"] = role


def op(type_operation, **champs):
    base = {"id": str(uuid.uuid4()), "type": type_operation,
            "cree_le": (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()}
    base.update(champs)
    return base


def envoyer(client, *operations):
    reponse = client.post(URL, json={"operations": list(operations)})
    assert reponse.status_code == 200, reponse.get_json()
    return reponse.get_json()["resultats"]


def test_refuse_sans_connexion(client, caisse):
    reponse = client.post(URL, json={"operations": []})
    assert reponse.status_code == 401


def test_vente_puis_encaissement_hors_ligne(client, caisse):
    connecter(client, caisse["caissier"])
    vente = op("ticket", session_id=caisse["session"], libelle="Table 4",
               lignes=[{"produit_id": caisse["biere"], "quantite": 3}])
    paiement = op("paiement", ref=vente["id"], cash="3000", mobile_money="0", monnaie_remise=True)
    resultats = envoyer(client, vente, paiement)

    assert [r["statut"] for r in resultats] == ["OK", "OK"]
    assert resultats[0]["numero_ticket"] == 1
    commande = db.session.get(Commande, resultats[0]["commande_id"])
    assert commande.statut_paiement == "PAYEE"
    assert commande.libelle == "Table 4"
    assert commande.serveuse_id == caisse["caissier"]  # session JOUR
    assert db.session.get(Produit, caisse["biere"]).quantite_en_stock == 7
    # 3 000 reçus pour 2 700 : la monnaie rendue (300) est retirée du cash gardé
    assert [(p.mode_paiement, int(p.montant)) for p in commande.paiements] == [("CASH", 2700)]
    # L'heure du ticket est celle de la vente sur l'appareil, pas celle de l'envoi
    heure = commande.heure_commande.replace(tzinfo=commande.heure_commande.tzinfo or timezone.utc)
    assert heure < datetime.now(timezone.utc) - timedelta(minutes=20)


def test_une_operation_envoyee_deux_fois_ne_compte_qu_une_fois(client, caisse):
    connecter(client, caisse["caissier"])
    vente = op("ticket", session_id=caisse["session"], lignes=[{"produit_id": caisse["biere"], "quantite": 1}])
    premier = envoyer(client, vente)[0]
    second = envoyer(client, vente)[0]
    assert second["doublon"] is True
    assert second["commande_id"] == premier["commande_id"]
    assert db.session.query(Commande).count() == 1
    assert db.session.query(OperationHorsLigne).count() == 1


def test_stock_insuffisant_vente_gardee_et_conflit_signale(client, caisse):
    connecter(client, caisse["caissier"])
    vente = op("ticket", session_id=caisse["session"], lignes=[{"produit_id": caisse["soda"], "quantite": 5}])
    paiement = op("paiement", ref=vente["id"], cash="3000", mobile_money="0")
    resultats = envoyer(client, vente, paiement)
    assert resultats[1]["statut"] == "CONFLIT"
    assert "insuffisant" in resultats[1]["message"]
    assert db.session.get(Produit, caisse["soda"]).quantite_en_stock == 0


def test_ticket_deja_encaisse_en_ligne_refuse(client, caisse):
    connecter(client, caisse["caissier"])
    vente = op("ticket", session_id=caisse["session"], lignes=[{"produit_id": caisse["biere"], "quantite": 1}])
    envoyer(client, vente, op("paiement", ref=vente["id"], cash="900", mobile_money="0"))
    doublon = envoyer(client, op("paiement", ref=vente["id"], cash="900", mobile_money="0"))[0]
    assert doublon["statut"] == "REFUSEE"
    assert db.session.query(Paiement).count() == 1


def test_avoir_au_dela_du_plafond_limite(client, caisse):
    connecter(client, caisse["caissier"])
    vente = op("ticket", session_id=caisse["session"], lignes=[{"produit_id": caisse["biere"], "quantite": 1}])
    resultats = envoyer(client, vente, op("paiement", ref=vente["id"], cash="2000", mobile_money="0",
                                          monnaie_remise=False))
    assert resultats[1]["statut"] == "CONFLIT"
    assert int(db.session.query(Avoir).one().montant) == 500


def test_ajout_a_un_ticket_deja_encaisse_cree_un_nouveau_ticket(client, caisse):
    connecter(client, caisse["caissier"])
    vente = op("ticket", session_id=caisse["session"], lignes=[{"produit_id": caisse["biere"], "quantite": 1}])
    envoyer(client, vente, op("paiement", ref=vente["id"], cash="900", mobile_money="0"))
    ajout = envoyer(client, op("ajout", ref=vente["id"], lignes=[{"produit_id": caisse["biere"], "quantite": 2}]))[0]
    assert ajout["statut"] == "CONFLIT"
    assert ajout["numero_ticket"] == 2
    assert db.session.query(Commande).count() == 2


def test_depense_et_cloture_hors_ligne(client, caisse):
    connecter(client, caisse["caissier"])
    resultats = envoyer(
        client,
        op("depense", session_id=caisse["session"], motif="Glace", montant="1500"),
        op("cloture", session_id=caisse["session"], montant_final_cash="20500", montant_final_om="0"),
    )
    assert [r["statut"] for r in resultats] == ["OK", "OK"]
    session_caisse = db.session.get(SessionCaisse, caisse["session"])
    assert session_caisse.statut == "FERMEE"
    assert int(db.session.query(Depense).one().montant) == 1500
    # Une vente gardée après la clôture est quand même enregistrée, mais signalée
    tardive = envoyer(client, op("ticket", session_id=caisse["session"],
                                 lignes=[{"produit_id": caisse["biere"], "quantite": 1}]))[0]
    assert tardive["statut"] == "CONFLIT"
    # Clôturer deux fois est refusé
    assert envoyer(client, op("cloture", session_id=caisse["session"], montant_final_cash="0",
                              montant_final_om="0"))[0]["statut"] == "REFUSEE"


def test_session_d_un_autre_caissier_refusee(client, caisse):
    connecter(client, caisse["autre"])
    resultat = envoyer(client, op("ticket", session_id=caisse["session"],
                                  lignes=[{"produit_id": caisse["biere"], "quantite": 1}]))[0]
    assert resultat["statut"] == "REFUSEE"
    assert db.session.query(Commande).count() == 0


def test_operation_illisible_refusee_sans_bloquer_la_suite(client, caisse):
    connecter(client, caisse["caissier"])
    resultats = envoyer(
        client,
        {"type": "inconnu"},
        op("ticket", session_id=caisse["session"], lignes=[]),
        op("depense", session_id=caisse["session"], motif="Charbon", montant="500"),
    )
    assert [r["statut"] for r in resultats] == ["REFUSEE", "REFUSEE", "OK"]


def test_csrf_exige_l_en_tete(environnement_propre):
    from caisse_maquis import create_app
    app = create_app({"TESTING": True, "SECRET_KEY": "cle", "SQLALCHEMY_DATABASE_URI": "sqlite://"})
    with app.app_context():
        db.create_all()
        client = app.test_client()
        with client.session_transaction() as s:
            s["_csrf"] = "jeton"
        assert client.post(URL, json={"operations": []}).status_code == 403
        assert client.post(URL, json={"operations": []}, headers={"X-CSRF-Token": "jeton"}).status_code == 401
        db.drop_all()


def test_page_caisse_donne_ce_qu_il_faut_au_mode_hors_ligne(client, caisse):
    connecter(client, caisse["caissier"])
    page = client.get("/caisse/").get_data(as_text=True)
    assert 'data-hors-ligne="ticket"' in page and 'data-hors-ligne="paiement"' in page
    assert '"sessionId": %d' % caisse["session"] in page
    assert "hors-ligne-config" in page and "/caisse/api/synchroniser" in page
    assert "js/hors_ligne.js" in page
