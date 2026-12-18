"""Tests des règles de gestion corrigées en décembre 2026."""
from datetime import datetime, timezone
from decimal import Decimal
from types import SimpleNamespace

import pytest
from sqlalchemy.exc import IntegrityError

from caisse_maquis import cle_secrete, create_app
from caisse_maquis.extensions import db
from caisse_maquis.models import Commande, Personnel, Produit, SessionCaisse
from caisse_maquis.routes import caisse as module_caisse
from caisse_maquis.routes.caisse import enregistrer_ticket, montant_initial_om_pour


def session_factice(type_session, debut):
    return SimpleNamespace(type_session=type_session, debut=debut)


LE_14 = datetime(2026, 12, 14, 18, 0, tzinfo=timezone.utc)
LE_14_MATIN = datetime(2026, 12, 14, 8, 0, tzinfo=timezone.utc)
LE_13_SOIR = datetime(2026, 12, 13, 18, 0, tzinfo=timezone.utc)


# --- Mobile Money : JOUR -> NUIT du même jour uniquement --------------------
def test_om_reporte_du_jour_vers_la_nuit_du_meme_jour():
    precedente = session_factice("JOUR", LE_14_MATIN)
    assert montant_initial_om_pour("NUIT", precedente, Decimal("15000"), LE_14) == Decimal("15000")


def test_om_remis_a_zero_entre_deux_sessions_jour():
    precedente = session_factice("JOUR", LE_13_SOIR.replace(hour=8))
    assert montant_initial_om_pour("JOUR", precedente, Decimal("15000"), LE_14_MATIN) == Decimal("0")


def test_om_remis_a_zero_si_la_nuit_suit_un_jour_d_une_autre_date():
    precedente = session_factice("JOUR", LE_13_SOIR.replace(hour=8))
    assert montant_initial_om_pour("NUIT", precedente, Decimal("15000"), LE_14) == Decimal("0")


def test_om_remis_a_zero_apres_une_nuit():
    precedente = session_factice("NUIT", LE_13_SOIR)
    assert montant_initial_om_pour("JOUR", precedente, Decimal("15000"), LE_14_MATIN) == Decimal("0")


def test_om_a_zero_pour_la_toute_premiere_session():
    assert montant_initial_om_pour("JOUR", None, Decimal("15000"), LE_14_MATIN) == Decimal("0")


# --- Clé secrète obligatoire en production -----------------------------------
@pytest.mark.parametrize("variable, valeur", [("RENDER", "true"), ("VERCEL", "1"), ("APP_ENV", "production")])
def test_cle_secrete_obligatoire_en_production(environnement_propre, variable, valeur):
    environnement_propre.setenv(variable, valeur)
    with pytest.raises(RuntimeError):
        cle_secrete()


def test_cle_d_exemple_refusee_en_production(environnement_propre):
    environnement_propre.setenv("RENDER", "true")
    environnement_propre.setenv("SECRET_KEY", "changez-cette-cle-avant-la-production")
    with pytest.raises(RuntimeError):
        cle_secrete()


def test_cle_fournie_utilisee_en_production(environnement_propre):
    environnement_propre.setenv("RENDER", "true")
    environnement_propre.setenv("SECRET_KEY", "une-vraie-cle-tres-longue")
    assert cle_secrete() == "une-vraie-cle-tres-longue"


def test_cle_temporaire_en_local(environnement_propre):
    premiere, seconde = cle_secrete(), cle_secrete()
    assert len(premiere) == 64 and premiere != seconde


# --- Page /setup verrouillée ------------------------------------------------
def formulaire_admin(**extra):
    donnees = {"nom": "Patron", "mot_de_passe": "motdepasse123", "confirmation": "motdepasse123"}
    donnees.update(extra)
    return donnees


def nombre_admins():
    return db.session.query(Personnel).filter_by(role="ADMIN").count()


def test_setup_refuse_un_visiteur_distant_sans_code(client):
    client.post("/setup", data=formulaire_admin(), environ_base={"REMOTE_ADDR": "41.203.1.10"})
    assert nombre_admins() == 0


def test_setup_refuse_un_mauvais_code(app, client):
    app.config["CODE_INSTALLATION"] = "1234-abcd"
    client.post("/setup", data=formulaire_admin(code_installation="faux"),
                environ_base={"REMOTE_ADDR": "41.203.1.10"})
    assert nombre_admins() == 0


def test_setup_accepte_le_bon_code(app, client):
    app.config["CODE_INSTALLATION"] = "1234-abcd"
    client.post("/setup", data=formulaire_admin(code_installation="1234-abcd"),
                environ_base={"REMOTE_ADDR": "41.203.1.10"})
    assert nombre_admins() == 1


def test_setup_sans_code_permis_en_local(client):
    client.post("/setup", data=formulaire_admin(), environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert nombre_admins() == 1


def test_setup_en_production_exige_un_code_meme_en_local(environnement_propre, client):
    environnement_propre.setenv("VERCEL", "1")
    client.post("/setup", data=formulaire_admin(), environ_base={"REMOTE_ADDR": "127.0.0.1"})
    assert nombre_admins() == 0


# --- Numéros de ticket ------------------------------------------------------
@pytest.fixture
def donnees_ticket(app):
    caissier = Personnel(nom="Awa", role="CAISSIER", mot_de_passe_hash="x")
    serveuse = Personnel(nom="Mariam", role="SERVEUR")
    produit = Produit(nom="Brakina", quantite_en_stock=24, prix_actuel=Decimal("600"), prix_achat=Decimal("450"))
    db.session.add_all([caissier, serveuse, produit])
    db.session.flush()
    session_caisse = SessionCaisse(personnel_id=caissier.id_personnel, type_session="JOUR",
                                   montant_initial_cash=Decimal("22000"), montant_initial_om=Decimal("0"))
    db.session.add(session_caisse)
    db.session.commit()
    prix = {produit.id_produit: (produit.prix_actuel, produit.prix_achat)}
    return session_caisse.id_session, serveuse.id_personnel, {produit.id_produit: 2}, prix


def test_numeros_de_ticket_successifs(donnees_ticket):
    session_id, serveuse_id, lignes, prix = donnees_ticket
    premier = enregistrer_ticket(session_id, serveuse_id, "Table 1", lignes, prix)
    second = enregistrer_ticket(session_id, serveuse_id, "Table 2", lignes, prix)
    assert (premier.numero_ticket, second.numero_ticket) == (1, 2)
    assert len(second.lignes) == 1 and second.lignes[0].prix_unitaire == Decimal("600")


def test_numero_deja_pris_on_reessaie(donnees_ticket, monkeypatch):
    """Simule deux caisses qui calculent le même numéro au même instant."""
    session_id, serveuse_id, lignes, prix = donnees_ticket
    enregistrer_ticket(session_id, serveuse_id, "Table 1", lignes, prix)

    vrai_calcul = module_caisse.prochain_numero_ticket
    appels = []

    def calcul_en_retard(annee, semaine):
        appels.append(1)
        return 1 if len(appels) == 1 else vrai_calcul(annee, semaine)

    monkeypatch.setattr(module_caisse, "prochain_numero_ticket", calcul_en_retard)
    ticket = enregistrer_ticket(session_id, serveuse_id, "Table 2", lignes, prix)
    assert ticket.numero_ticket == 2
    assert len(appels) == 2
    assert db.session.query(Commande).count() == 2


def test_abandon_apres_plusieurs_collisions(donnees_ticket, monkeypatch):
    session_id, serveuse_id, lignes, prix = donnees_ticket
    enregistrer_ticket(session_id, serveuse_id, "Table 1", lignes, prix)
    monkeypatch.setattr(module_caisse, "prochain_numero_ticket", lambda annee, semaine: 1)
    with pytest.raises(IntegrityError):
        enregistrer_ticket(session_id, serveuse_id, "Table 2", lignes, prix)


# --- Démarrage de l'application ----------------------------------------------
def test_application_demarre_et_redirige_vers_setup(client):
    reponse = client.get("/")
    assert reponse.status_code in (301, 302)


def test_page_hors_ligne_existe(client):
    assert client.get("/hors-ligne").status_code == 200


def test_create_app_refuse_de_demarrer_sans_cle_sur_vercel(environnement_propre):
    environnement_propre.setenv("VERCEL", "1")
    with pytest.raises(RuntimeError):
        create_app()
