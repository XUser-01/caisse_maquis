"""Synchronisation des opérations faites sans réseau.

Quand Internet coupe, l'écran de caisse garde les ventes, encaissements,
dépenses et la clôture dans le navigateur (IndexedDB). Au retour du réseau, il
les envoie ici, dans l'ordre où elles ont été faites.

Règles :
- chaque opération porte un identifiant unique créé sur l'appareil : si elle
  arrive deux fois, elle n'est appliquée qu'une fois (on renvoie le premier
  résultat) ;
- ce qui s'est passé au comptoir a déjà eu lieu : une vente faite hors ligne
  est enregistrée même si elle pose problème, et le problème est noté comme
  « CONFLIT » pour l'administrateur (stock devenu insuffisant, session déjà
  clôturée, serveuse inconnue…) ;
- une opération est « REFUSEE » seulement quand l'appliquer fausserait les
  comptes (ticket déjà encaissé ailleurs, montant illisible, ticket inconnu).
"""
from datetime import datetime, timedelta, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, current_app, jsonify, request, session
from sqlalchemy import func, select

from ..extensions import db
from ..models import (
    Avoir, Commande, Depense, LigneCommande, OperationHorsLigne, Paiement, Personnel, Presence, Produit,
    SessionCaisse,
)
from .caisse import PLAFOND_AVOIR, enregistrer_ticket, maintenant, total_commande

synchro_bp = Blueprint("synchro", __name__, url_prefix="/caisse/api")

TYPES = {"ticket", "ajout", "paiement", "depense", "cloture"}
MAX_OPERATIONS = 200


class Refus(Exception):
    """L'opération ne peut pas être appliquée sans fausser les comptes."""


# --------------------------------------------------------------------------
# Lecture des données envoyées par l'appareil
# --------------------------------------------------------------------------
def entier_positif(valeur, defaut=None):
    try:
        nombre = Decimal(str(valeur).replace(" ", "").replace("\u202f", ""))
    except (InvalidOperation, TypeError, ValueError):
        return defaut
    if nombre < 0 or nombre != nombre.to_integral_value():
        return defaut
    return nombre


def moment_operation(texte, session_caisse=None):
    """Heure réelle de l'opération sur l'appareil, ramenée dans un intervalle
    plausible : pas dans le futur, pas avant l'ouverture de la session."""
    present = maintenant()
    try:
        moment = datetime.fromisoformat(str(texte).replace("Z", "+00:00"))
        if moment.tzinfo is None:
            moment = moment.replace(tzinfo=timezone.utc)
    except (TypeError, ValueError):
        return present
    if moment > present:
        moment = present
    if session_caisse is not None:
        debut = session_caisse.debut if session_caisse.debut.tzinfo else session_caisse.debut.replace(tzinfo=timezone.utc)
        if moment < debut:
            moment = debut
    return moment


def lignes_valides(brutes):
    lignes = {}
    for ligne in brutes or []:
        try:
            produit_id, quantite = int(ligne["produit_id"]), int(ligne["quantite"])
        except (KeyError, TypeError, ValueError):
            raise Refus("Ligne de ticket illisible.")
        if quantite <= 0:
            raise Refus("Quantité nulle ou négative.")
        lignes[produit_id] = lignes.get(produit_id, 0) + quantite
    if not lignes:
        raise Refus("Ticket sans article.")
    produits = {p.id_produit: p for p in db.session.scalars(
        select(Produit).where(Produit.id_produit.in_(list(lignes)))).all()}
    inconnus = [str(pid) for pid in lignes if pid not in produits]
    if inconnus:
        raise Refus("Produit inconnu sur le serveur.")
    return lignes, produits


def session_de_l_operation(operation, personnel_id):
    try:
        session_id = int(operation.get("session_id"))
    except (TypeError, ValueError):
        raise Refus("Session de caisse manquante.")
    session_caisse = db.session.get(SessionCaisse, session_id)
    if session_caisse is None or session_caisse.personnel_id != personnel_id:
        raise Refus("Cette session de caisse n'appartient pas à ce caissier.")
    return session_caisse


def commande_visee(operation, personnel_id):
    """Ticket existant (numéro serveur) ou ticket créé hors ligne (référence)."""
    if operation.get("commande_id"):
        try:
            commande = db.session.get(Commande, int(operation["commande_id"]))
        except (TypeError, ValueError):
            commande = None
    elif operation.get("ref"):
        origine = db.session.scalar(select(OperationHorsLigne).where(
            OperationHorsLigne.uuid == str(operation["ref"])[:64]))
        commande = origine.commande if origine is not None else None
    else:
        commande = None
    if commande is None:
        raise Refus("Ticket introuvable sur le serveur.")
    if commande.session_caisse.personnel_id != personnel_id:
        raise Refus("Ce ticket appartient à la session d'un autre caissier.")
    return commande


# --------------------------------------------------------------------------
# Application de chaque type d'opération
# --------------------------------------------------------------------------
def appliquer_ticket(operation, personnel_id, notes):
    session_caisse = session_de_l_operation(operation, personnel_id)
    if session_caisse.statut != "OUVERTE":
        notes.append("Vente faite après la clôture de la session : à vérifier.")
    lignes, produits = lignes_valides(operation.get("lignes"))
    if any(not p.actif for p in produits.values()):
        notes.append("Un produit a été désactivé depuis la vente.")
    if session_caisse.type_session == "JOUR":
        serveuse_id = personnel_id
    else:
        try:
            serveuse_id = int(operation.get("serveuse_id"))
        except (TypeError, ValueError):
            serveuse_id = None
        serveuse = db.session.get(Personnel, serveuse_id) if serveuse_id else None
        if serveuse is None or serveuse.role != "SERVEUR":
            notes.append("Serveuse non reconnue : ticket attribué au caissier.")
            serveuse_id = personnel_id
    prix = {pid: (p.prix_actuel, p.prix_achat) for pid, p in produits.items()}
    libelle = (operation.get("libelle") or "").strip()[:50] or None
    quand = moment_operation(operation.get("cree_le"), session_caisse)
    commande = enregistrer_ticket(session_caisse.id_session, serveuse_id, libelle, lignes, prix, quand=quand)
    return session_caisse, commande, {"numero_ticket": commande.numero_ticket}


def appliquer_ajout(operation, personnel_id, notes):
    commande = commande_visee(operation, personnel_id)
    lignes, produits = lignes_valides(operation.get("lignes"))
    if commande.statut_paiement != "EN_ATTENTE":
        # Le ticket a été encaissé ou annulé entre-temps : on garde les articles
        # vendus sur un nouveau ticket plutôt que de les perdre.
        notes.append(f"Le ticket n° {commande.numero_ticket:03d} n'était plus ouvert : "
                     "articles mis sur un nouveau ticket.")
        prix = {pid: (p.prix_actuel, p.prix_achat) for pid, p in produits.items()}
        nouveau = enregistrer_ticket(commande.session_id, commande.serveuse_id, commande.libelle, lignes, prix,
                                     quand=moment_operation(operation.get("cree_le"), commande.session_caisse))
        return commande.session_caisse, nouveau, {"numero_ticket": nouveau.numero_ticket}
    for produit_id, quantite in lignes.items():
        produit = produits[produit_id]
        ligne = next((l for l in commande.lignes
                      if l.produit_id == produit_id and l.prix_unitaire == produit.prix_actuel), None)
        if ligne is not None:
            ligne.quantite += quantite
        else:
            db.session.add(LigneCommande(commande_id=commande.id_commande, produit_id=produit_id,
                                         quantite=quantite, prix_unitaire=produit.prix_actuel,
                                         prix_achat_unitaire=produit.prix_achat))
    db.session.flush()
    return commande.session_caisse, commande, {"numero_ticket": commande.numero_ticket}


def appliquer_paiement(operation, personnel_id, notes):
    commande = commande_visee(operation, personnel_id)
    if commande.statut_paiement == "PAYEE":
        raise Refus(f"Le ticket n° {commande.numero_ticket:03d} était déjà encaissé : "
                    "deuxième encaissement ignoré, vérifiez la caisse.")
    if commande.statut_paiement == "ANNULEE":
        notes.append(f"Le ticket n° {commande.numero_ticket:03d} avait été annulé : il est encaissé quand même.")
    cash = entier_positif(operation.get("cash"))
    om = entier_positif(operation.get("mobile_money"))
    if cash is None or om is None:
        raise Refus("Montants reçus illisibles.")
    total = total_commande(commande)
    recu = cash + om
    if recu < total:
        notes.append(f"Montant reçu inférieur au total : il manque {int(total - recu)} F.")
    monnaie = recu - total
    monnaie_remise = bool(operation.get("monnaie_remise", True))
    if monnaie > 0 and monnaie_remise and cash < monnaie:
        notes.append("Monnaie rendue plus grande que le cash reçu : à vérifier.")
    if monnaie > 0 and not monnaie_remise and monnaie > PLAFOND_AVOIR:
        notes.append(f"Avoir de {int(monnaie)} F au-delà du plafond : limité à {int(PLAFOND_AVOIR)} F.")

    quand = moment_operation(operation.get("cree_le"), commande.session_caisse)
    cash_conserve = max(cash - monnaie, Decimal("0")) if monnaie > 0 and monnaie_remise else cash
    if cash_conserve:
        db.session.add(Paiement(commande_id=commande.id_commande, mode_paiement="CASH",
                                montant=cash_conserve, heure_paiement=quand))
    if om:
        db.session.add(Paiement(commande_id=commande.id_commande, mode_paiement="MOBILE_MONEY",
                                montant=om, heure_paiement=quand))
    if monnaie > 0 and not monnaie_remise:
        db.session.add(Avoir(commande_id=commande.id_commande, montant=min(monnaie, PLAFOND_AVOIR),
                             date_creation=quand))
    for ligne in commande.lignes:
        produit = ligne.produit
        if produit.quantite_en_stock < ligne.quantite:
            notes.append(f"Stock de {produit.nom} insuffisant : {ligne.quantite - produit.quantite_en_stock} "
                         "vendu(s) en trop, stock remis à 0. Faites un inventaire.")
            produit.quantite_en_stock = 0
        else:
            produit.quantite_en_stock -= ligne.quantite
    commande.statut_paiement = "PAYEE"
    db.session.flush()
    return commande.session_caisse, commande, {"numero_ticket": commande.numero_ticket}


def appliquer_depense(operation, personnel_id, notes):
    session_caisse = session_de_l_operation(operation, personnel_id)
    if session_caisse.statut != "OUVERTE":
        notes.append("Dépense faite après la clôture de la session : à vérifier.")
    motif = (operation.get("motif") or "").strip()[:120]
    montant = entier_positif(operation.get("montant"))
    if not motif or montant is None or montant <= 0:
        raise Refus("Dépense sans motif ou sans montant.")
    db.session.add(Depense(session_id=session_caisse.id_session, personnel_id=personnel_id, motif=motif,
                           montant=montant, date_heure=moment_operation(operation.get("cree_le"), session_caisse)))
    db.session.flush()
    return session_caisse, None, {}


def appliquer_cloture(operation, personnel_id, notes):
    session_caisse = session_de_l_operation(operation, personnel_id)
    if session_caisse.statut != "OUVERTE":
        raise Refus("Cette session était déjà clôturée.")
    cash = entier_positif(operation.get("montant_final_cash"))
    om = entier_positif(operation.get("montant_final_om"))
    if cash is None or om is None:
        raise Refus("Montants de clôture illisibles.")
    en_attente = db.session.scalar(select(func.count(Commande.id_commande)).where(
        Commande.session_id == session_caisse.id_session, Commande.statut_paiement == "EN_ATTENTE"))
    if en_attente:
        notes.append(f"{en_attente} ticket(s) encore en attente à la clôture : repris par le caissier suivant.")
    debut = session_caisse.debut if session_caisse.debut.tzinfo else session_caisse.debut.replace(tzinfo=timezone.utc)
    fin = moment_operation(operation.get("cree_le"), session_caisse)
    if fin <= debut:
        fin = debut + timedelta(seconds=1)
    session_caisse.montant_final_cash = cash
    session_caisse.montant_final_om = om
    session_caisse.fin = fin
    session_caisse.statut = "FERMEE"
    db.session.flush()
    return session_caisse, None, {}


APPLIQUER = {
    "ticket": appliquer_ticket,
    "ajout": appliquer_ajout,
    "paiement": appliquer_paiement,
    "depense": appliquer_depense,
    "cloture": appliquer_cloture,
}


def resultat(trace, extra=None):
    donnees = {"id": trace.uuid, "statut": trace.statut, "message": trace.message}
    if trace.commande is not None:
        donnees["numero_ticket"] = trace.commande.numero_ticket
        donnees["commande_id"] = trace.commande_id
    donnees.update(extra or {})
    return donnees


def traiter(operation, personnel_id):
    uuid = str(operation.get("id") or "").strip()[:64]
    type_operation = operation.get("type")
    if not uuid or type_operation not in TYPES:
        return {"id": uuid or None, "statut": "REFUSEE", "message": "Opération illisible."}

    deja = db.session.scalar(select(OperationHorsLigne).where(OperationHorsLigne.uuid == uuid))
    if deja is not None:
        return resultat(deja, {"doublon": True})

    notes = []
    try:
        session_caisse, commande, extra = APPLIQUER[type_operation](operation, personnel_id, notes)
        statut = "CONFLIT" if notes else "OK"
        message = " ".join(notes) or None
    except Refus as refus:
        db.session.rollback()
        session_caisse, commande, extra = None, None, {}
        statut, message = "REFUSEE", str(refus)
    except Exception:  # erreur imprévue : l'appareil garde l'opération et réessaiera
        db.session.rollback()
        current_app.logger.exception("Synchronisation : échec de l'opération %s", uuid)
        return {"id": uuid, "statut": "ERREUR", "message": "Erreur du serveur, nouvel essai plus tard."}
    trace = OperationHorsLigne(
        uuid=uuid, type_operation=type_operation, personnel_id=personnel_id,
        session_id=session_caisse.id_session if session_caisse is not None else None,
        commande_id=commande.id_commande if commande is not None else None,
        statut=statut, message=(message or "")[:500] or None,
        faite_le=moment_operation(operation.get("cree_le")),
    )
    db.session.add(trace)
    db.session.commit()
    return resultat(trace, extra)


# --------------------------------------------------------------------------
# Routes (limite connue : le ticket et sa trace sont enregistrés en deux temps ;
# si le serveur tombe pile entre les deux, l'appareil renverra la vente)
# --------------------------------------------------------------------------
def caissier_connecte():
    personnel_id = session.get("personnel_id")
    if not personnel_id or session.get("role") != "CAISSIER":
        return None
    personnel = db.session.get(Personnel, personnel_id)
    if personnel is None or not personnel.actif or personnel.role != "CAISSIER":
        return None
    return personnel


@synchro_bp.route("/ping")
def ping():
    return jsonify({"ok": True, "connecte": caissier_connecte() is not None})


@synchro_bp.route("/synchroniser", methods=["POST"])
def synchroniser():
    personnel = caissier_connecte()
    if personnel is None:
        return jsonify({"erreur": "connexion", "message": "Reconnectez-vous pour envoyer les opérations."}), 401
    donnees = request.get_json(silent=True) or {}
    operations = donnees.get("operations")
    if not isinstance(operations, list):
        return jsonify({"erreur": "format", "message": "Liste d'opérations attendue."}), 400
    if len(operations) > MAX_OPERATIONS:
        return jsonify({"erreur": "format", "message": f"{MAX_OPERATIONS} opérations au plus par envoi."}), 413
    resultats = []
    for operation in operations:
        reponse = traiter(operation if isinstance(operation, dict) else {}, personnel.id_personnel)
        resultats.append(reponse)
        if reponse["statut"] == "ERREUR":
            break  # l'ordre compte : on s'arrête, la suite repartira au prochain envoi
    return jsonify({"resultats": resultats})
