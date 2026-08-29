from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from flask import Blueprint, flash, redirect, render_template, request, session, url_for
from sqlalchemy import func, select

from ..extensions import db
from ..models import (
    Avoir, CaissePassation, Commande, LigneCommande, Paiement, Passation,
    Personnel, Presence, Produit, SessionCaisse, StockPassation,
)
from .auth import connexion_requise


FOND_DE_CAISSE = Decimal("22000")
HEURE_DEBUT_NUIT = 17
caisse_bp = Blueprint("caisse", __name__, url_prefix="/caisse")


def maintenant():
    return datetime.now(timezone.utc)


def sessions_du_jour(reference):
    debut_jour = datetime.combine(reference.date(), time.min, tzinfo=timezone.utc)
    fin_jour = debut_jour + timedelta(days=1)
    return db.session.scalars(
        select(SessionCaisse)
        .where(SessionCaisse.debut >= debut_jour, SessionCaisse.debut < fin_jour)
        .order_by(SessionCaisse.debut.desc())
    ).all()


def derniere_session():
    return db.session.scalar(select(SessionCaisse).order_by(SessionCaisse.debut.desc()))


def situation_ouverture(reference):
    """Retourne le type à ouvrir ou un message de blocage, selon le cahier des charges."""
    aujourd_hui = sessions_du_jour(reference)
    precedente = derniere_session()

    if precedente is not None and precedente.statut == "OUVERTE":
        return None, precedente, "La session précédente doit d’abord être clôturée."
    if not aujourd_hui:
        return ("JOUR" if reference.hour < HEURE_DEBUT_NUIT else "NUIT"), precedente, None

    derniere_aujourd_hui = aujourd_hui[0]
    if derniere_aujourd_hui.statut == "OUVERTE":
        return None, precedente, "La session en cours doit d’abord être clôturée."
    if derniere_aujourd_hui.type_session == "NUIT":
        return None, precedente, "Les sessions JOUR et NUIT sont déjà terminées aujourd’hui."
    if reference.hour < HEURE_DEBUT_NUIT:
        return None, precedente, "La session NUIT ne peut être ouverte qu’à partir de 17 h."
    return "NUIT", precedente, None


def quantite_saisie(produit):
    try:
        quantite = int(request.form.get(f"stock_{produit.id_produit}", ""))
    except (TypeError, ValueError):
        return None
    return quantite if quantite >= 0 else None


def session_ouverte_du_caissier():
    return db.session.scalar(
        select(SessionCaisse).where(
            SessionCaisse.personnel_id == session["personnel_id"],
            SessionCaisse.statut == "OUVERTE",
        ).order_by(SessionCaisse.debut.desc())
    )


def montant_saisi(nom):
    try:
        montant = Decimal(request.form.get(nom, "0"))
    except Exception:
        return None
    return montant if montant >= 0 and montant == montant.to_integral_value() else None


def total_commande(commande):
    return sum((ligne.prix_unitaire * ligne.quantite for ligne in commande.lignes), Decimal("0"))


def stock_reserve(produit_ids=None):
    requete = (
        select(LigneCommande.produit_id, func.coalesce(func.sum(LigneCommande.quantite), 0))
        .join(Commande)
        .join(SessionCaisse)
        .where(Commande.statut_paiement == "EN_ATTENTE", SessionCaisse.statut == "OUVERTE")
        .group_by(LigneCommande.produit_id)
    )
    if produit_ids is not None:
        requete = requete.where(LigneCommande.produit_id.in_(produit_ids))
    return {produit_id: int(quantite) for produit_id, quantite in db.session.execute(requete).all()}


def tickets_session(session_caisse):
    commandes = db.session.scalars(
        select(Commande).where(Commande.session_id == session_caisse.id_session)
        .order_by(Commande.heure_commande.desc())
    ).all()
    return [(commande, total_commande(commande)) for commande in commandes]


def donnees_tableau(session_caisse):
    produits_actifs = db.session.scalars(
        select(Produit).where(Produit.actif.is_(True)).order_by(Produit.nom)
    ).all()
    reserves = stock_reserve()
    produits = [(produit, max(0, produit.quantite_en_stock - reserves.get(produit.id_produit, 0))) for produit in produits_actifs]
    presences = []
    serveuses = []
    if session_caisse.type_session == "NUIT":
        presences = db.session.scalars(
            select(Presence).where(Presence.session_id == session_caisse.id_session)
            .order_by(Presence.heure_arrivee.desc())
        ).all()
        serveuses = db.session.scalars(
            select(Personnel).where(Personnel.role == "SERVEUR", Personnel.actif.is_(True)).order_by(Personnel.nom)
        ).all()
    cash = db.session.scalar(
        select(func.coalesce(func.sum(Paiement.montant), 0)).join(Commande)
        .where(Commande.session_id == session_caisse.id_session, Paiement.mode_paiement == "CASH")
    )
    om = db.session.scalar(
        select(func.coalesce(func.sum(Paiement.montant), 0)).join(Commande)
        .where(Commande.session_id == session_caisse.id_session, Paiement.mode_paiement == "MOBILE_MONEY")
    )
    avoirs_recuperes = db.session.scalar(
        select(func.coalesce(func.sum(Avoir.montant), 0)).where(
            Avoir.session_recuperation_id == session_caisse.id_session,
            Avoir.statut == "RECUPERE",
        )
    )
    return produits, presences, serveuses, Decimal(cash or 0) - Decimal(avoirs_recuperes or 0), Decimal(om or 0), Decimal(avoirs_recuperes or 0)


@caisse_bp.route("/")
@connexion_requise("CAISSIER")
def index():
    session_caisse = session_ouverte_du_caissier()
    if session_caisse is not None:
        produits, presences, serveuses, cash, om, avoirs_recuperes = donnees_tableau(session_caisse)
        stock_produits = db.session.scalars(select(Produit).order_by(Produit.nom)).all()
        avoirs = db.session.scalars(
            select(Avoir).where(Avoir.statut == "EN_ATTENTE").order_by(Avoir.date_creation)
        ).all()
        return render_template(
            "caisse/tableau.html", session_caisse=session_caisse, produits=produits,
            presences=presences, serveuses=serveuses, tickets=tickets_session(session_caisse),
            produits_disponibles=any(disponible > 0 for _, disponible in produits),
            stock_produits=stock_produits,
            cash_theorique=session_caisse.montant_initial_cash + cash,
            om_theorique=session_caisse.montant_initial_om + om,
            avoirs=avoirs, avoirs_recuperes=avoirs_recuperes,
        )
    reference = maintenant()
    type_session, precedente, blocage = situation_ouverture(reference)
    produits = db.session.scalars(select(Produit).order_by(Produit.nom)).all()
    return render_template(
        "caisse/prise_poste.html",
        type_session=type_session,
        precedente=precedente,
        produits=produits,
        blocage=blocage,
        fond_de_caisse=FOND_DE_CAISSE,
    )


@caisse_bp.route("/stock/verifier", methods=["POST"])
@connexion_requise("CAISSIER")
def verifier_stock():
    reference = maintenant()
    type_session, precedente, blocage = situation_ouverture(reference)
    if blocage:
        flash(blocage, "erreur")
        return redirect(url_for("caisse.index"))

    produits = db.session.scalars(select(Produit).order_by(Produit.nom)).all()
    stocks_verifies = {produit.id_produit: quantite_saisie(produit) for produit in produits}
    if any(quantite is None for quantite in stocks_verifies.values()):
        flash("Chaque quantité de stock doit être un nombre entier positif ou nul.", "erreur")
        return redirect(url_for("caisse.index"))

    try:
        om_verifie = Decimal(request.form.get("montant_om_verifie", "0"))
        cash_verifie = Decimal(request.form.get("montant_cash_verifie", "0"))
    except Exception:
        flash("Les montants comptés doivent être valides.", "erreur")
        return redirect(url_for("caisse.index"))
    if cash_verifie < 0 or om_verifie < 0 or cash_verifie != cash_verifie.to_integral_value() or om_verifie != om_verifie.to_integral_value():
        flash("Les montants comptés doivent être des entiers positifs ou nuls.", "erreur")
        return redirect(url_for("caisse.index"))

    montant_initial_om = Decimal("0")
    if precedente is not None and precedente.type_session == "JOUR":
        montant_initial_om = om_verifie

    nouvelle_session = SessionCaisse(
        personnel_id=session["personnel_id"],
        type_session=type_session,
        montant_initial_cash=FOND_DE_CAISSE,
        montant_initial_om=montant_initial_om,
        statut="OUVERTE",
        debut=reference,
    )
    db.session.add(nouvelle_session)
    db.session.flush()

    if precedente is not None:
        passation = Passation(
            session_sortante_id=precedente.id_session,
            session_entrante_id=nouvelle_session.id_session,
            personnel_sortant_id=precedente.personnel_id,
            personnel_entrant_id=session["personnel_id"],
            statut="VALIDEE",
        )
        db.session.add(passation)
        db.session.flush()

        db.session.add_all([
            CaissePassation(passation_id=passation.id_passation, mode_paiement="CASH", montant_declare=precedente.montant_final_cash, montant_verifie=cash_verifie),
            CaissePassation(passation_id=passation.id_passation, mode_paiement="MOBILE_MONEY", montant_declare=precedente.montant_final_om, montant_verifie=om_verifie),
        ])
        ecarts = cash_verifie != precedente.montant_final_cash or om_verifie != precedente.montant_final_om
        for produit in produits:
            quantite_declaree = produit.quantite_en_stock
            quantite_verifiee = stocks_verifies[produit.id_produit]
            db.session.add(StockPassation(passation_id=passation.id_passation, produit_id=produit.id_produit, quantite_declaree=quantite_declaree, quantite_verifiee=quantite_verifiee))
            ecarts = ecarts or quantite_declaree != quantite_verifiee
        passation.statut = "AVEC_ECART" if ecarts else "VALIDEE"

    for produit in produits:
        produit.quantite_en_stock = stocks_verifies[produit.id_produit]
    db.session.commit()
    flash(f"Session {type_session} ouverte avec succès.", "succes")
    return redirect(url_for("caisse.index"))


@caisse_bp.route("/presence/<int:personnel_id>/arrivee", methods=["POST"])
@connexion_requise("CAISSIER")
def pointer_arrivee(personnel_id):
    session_caisse = session_ouverte_du_caissier()
    serveuse = db.session.get(Personnel, personnel_id)
    if session_caisse is None or session_caisse.type_session != "NUIT":
        flash("Le pointage des serveuses est disponible uniquement pendant une session NUIT.", "erreur")
    elif serveuse is None or serveuse.role != "SERVEUR" or not serveuse.actif:
        flash("Serveuse introuvable ou inactive.", "erreur")
    elif db.session.scalar(select(Presence).where(Presence.session_id == session_caisse.id_session, Presence.personnel_id == personnel_id)):
        flash("Cette serveuse est déjà pointée pour cette session.", "erreur")
    else:
        db.session.add(Presence(personnel_id=personnel_id, session_id=session_caisse.id_session))
        db.session.commit()
        flash(f"Arrivée de {serveuse.nom} enregistrée.", "succes")
    return redirect(url_for("caisse.index") + "#serveuses")


@caisse_bp.route("/presence/<int:presence_id>/depart", methods=["POST"])
@connexion_requise("CAISSIER")
def pointer_depart(presence_id):
    session_caisse = session_ouverte_du_caissier()
    presence = db.session.get(Presence, presence_id)
    if session_caisse is None or presence is None or presence.session_id != session_caisse.id_session or presence.heure_depart:
        flash("Départ impossible : présence introuvable ou déjà terminée.", "erreur")
    else:
        presence.heure_depart = maintenant()
        db.session.commit()
        flash(f"Départ de {presence.serveuse.nom} enregistré.", "succes")
    return redirect(url_for("caisse.index") + "#serveuses")


@caisse_bp.route("/tickets", methods=["POST"])
@connexion_requise("CAISSIER")
def creer_ticket():
    session_caisse = session_ouverte_du_caissier()
    if session_caisse is None:
        flash("Ouvrez une session avant de créer un ticket.", "erreur")
        return redirect(url_for("caisse.index"))

    lignes = {}
    for produit_id, quantite in zip(request.form.getlist("produit_id"), request.form.getlist("quantite")):
        if not produit_id and not quantite:
            continue
        try:
            produit_id, quantite = int(produit_id), int(quantite)
        except ValueError:
            flash("Chaque ligne doit contenir un produit et une quantité entière.", "erreur")
            return redirect(url_for("caisse.index"))
        if quantite <= 0:
            flash("Les quantités doivent être supérieures à zéro.", "erreur")
            return redirect(url_for("caisse.index"))
        lignes[produit_id] = lignes.get(produit_id, 0) + quantite
    if not lignes:
        flash("Ajoutez au moins un produit au ticket.", "erreur")
        return redirect(url_for("caisse.index"))

    produits = {produit.id_produit: produit for produit in db.session.scalars(select(Produit).where(Produit.id_produit.in_(lignes))).all()}
    if len(produits) != len(lignes) or any(not produit.actif for produit in produits.values()):
        flash("Un produit sélectionné est introuvable ou inactif.", "erreur")
        return redirect(url_for("caisse.index"))
    reserves = stock_reserve(lignes.keys())
    insuffisants = [
        produits[produit_id].nom for produit_id, quantite in lignes.items()
        if produits[produit_id].quantite_en_stock - reserves.get(produit_id, 0) < quantite
    ]
    if insuffisants:
        flash(f"Stock disponible insuffisant pour : {', '.join(insuffisants)}. Les tickets en attente réservent déjà le stock restant.", "erreur")
        return redirect(url_for("caisse.index"))

    if session_caisse.type_session == "JOUR":
        serveuse_id = session_caisse.personnel_id
    else:
        try:
            serveuse_id = int(request.form.get("serveuse_id", ""))
        except ValueError:
            serveuse_id = 0
        presence = db.session.scalar(select(Presence).where(Presence.session_id == session_caisse.id_session, Presence.personnel_id == serveuse_id, Presence.heure_depart.is_(None)))
        if presence is None:
            flash("Choisissez une serveuse actuellement présente.", "erreur")
            return redirect(url_for("caisse.index"))

    iso = maintenant().isocalendar()
    dernier_numero = db.session.scalar(select(func.max(Commande.numero_ticket)).where(Commande.annee_iso == iso.year, Commande.semaine_iso == iso.week)) or 0
    commande = Commande(session_id=session_caisse.id_session, serveuse_id=serveuse_id, annee_iso=iso.year, semaine_iso=iso.week, numero_ticket=dernier_numero + 1)
    db.session.add(commande)
    db.session.flush()
    db.session.add_all([LigneCommande(commande_id=commande.id_commande, produit_id=produit_id, quantite=quantite, prix_unitaire=produits[produit_id].prix_actuel) for produit_id, quantite in lignes.items()])
    db.session.commit()
    flash(f"Ticket n° {commande.numero_ticket} enregistré en attente de paiement.", "succes")
    return redirect(url_for("caisse.index") + "#tickets")


@caisse_bp.route("/tickets/<int:commande_id>/annuler", methods=["POST"])
@connexion_requise("CAISSIER")
def annuler_ticket(commande_id):
    session_caisse = session_ouverte_du_caissier()
    commande = db.session.get(Commande, commande_id)
    if session_caisse is None or commande is None or commande.session_id != session_caisse.id_session or commande.statut_paiement != "EN_ATTENTE":
        flash("Seul un ticket en attente de cette session peut être annulé.", "erreur")
    else:
        commande.statut_paiement = "ANNULEE"
        db.session.commit()
        flash(f"Ticket n° {commande.numero_ticket} annulé. Le stock n’a pas été modifié.", "info")
    return redirect(url_for("caisse.index") + "#tickets")


@caisse_bp.route("/tickets/<int:commande_id>/payer", methods=["POST"])
@connexion_requise("CAISSIER")
def payer_ticket(commande_id):
    session_caisse = session_ouverte_du_caissier()
    commande = db.session.get(Commande, commande_id)
    cash, om = montant_saisi("cash"), montant_saisi("mobile_money")
    if session_caisse is None or commande is None or commande.session_id != session_caisse.id_session or commande.statut_paiement != "EN_ATTENTE":
        flash("Ce ticket ne peut pas être encaissé.", "erreur")
        return redirect(url_for("caisse.index"))
    if cash is None or om is None:
        flash("Les montants reçus doivent être des entiers positifs ou nuls.", "erreur")
        return redirect(url_for("caisse.index") + "#tickets")
    total = total_commande(commande)
    recu, monnaie = cash + om, cash + om - total
    if recu < total:
        flash(f"Montant insuffisant : {total - recu} F manque encore.", "erreur")
        return redirect(url_for("caisse.index") + "#tickets")
    monnaie_remise = request.form.get("monnaie_remise") == "on"
    if monnaie > 0 and not monnaie_remise and monnaie > 500:
        flash("L’avoir est limité à 500 F. Rendez la monnaie ou ajustez le paiement.", "erreur")
        return redirect(url_for("caisse.index") + "#tickets")
    if monnaie > 0 and monnaie_remise and cash < monnaie:
        flash("La monnaie rendue doit pouvoir être prélevée sur le cash reçu.", "erreur")
        return redirect(url_for("caisse.index") + "#tickets")
    for ligne in commande.lignes:
        if ligne.produit.quantite_en_stock < ligne.quantite:
            flash(f"Stock insuffisant pour {ligne.produit.nom}. Paiement non enregistré.", "erreur")
            return redirect(url_for("caisse.index") + "#tickets")

    cash_conserve = cash - monnaie if monnaie > 0 and monnaie_remise else cash
    if cash_conserve:
        db.session.add(Paiement(commande_id=commande.id_commande, mode_paiement="CASH", montant=cash_conserve))
    if om:
        db.session.add(Paiement(commande_id=commande.id_commande, mode_paiement="MOBILE_MONEY", montant=om))
    if monnaie > 0 and not monnaie_remise:
        db.session.add(Avoir(commande_id=commande.id_commande, montant=monnaie))
    for ligne in commande.lignes:
        ligne.produit.quantite_en_stock -= ligne.quantite
    commande.statut_paiement = "PAYEE"
    db.session.commit()
    message = f"Ticket n° {commande.numero_ticket} encaissé."
    if monnaie > 0 and not monnaie_remise:
        message += f" Avoir de {monnaie} F créé."
    flash(message, "succes")
    return redirect(url_for("caisse.index") + "#tickets")


@caisse_bp.route("/cloture")
@connexion_requise("CAISSIER")
def cloture():
    session_caisse = session_ouverte_du_caissier()
    if session_caisse is None:
        flash("Aucune session ouverte à clôturer.", "erreur")
        return redirect(url_for("caisse.index"))
    _, _, _, cash, om, _ = donnees_tableau(session_caisse)
    en_attente = db.session.scalars(
        select(Commande).where(
            Commande.session_id == session_caisse.id_session,
            Commande.statut_paiement == "EN_ATTENTE",
        ).order_by(Commande.numero_ticket)
    ).all()
    return render_template(
        "caisse/cloture.html", session_caisse=session_caisse,
        cash_theorique=session_caisse.montant_initial_cash + cash,
        om_theorique=session_caisse.montant_initial_om + om,
        en_attente=[(commande, total_commande(commande)) for commande in en_attente],
        stock_produits=db.session.scalars(select(Produit).order_by(Produit.nom)).all(),
    )


@caisse_bp.route("/cloture", methods=["POST"])
@connexion_requise("CAISSIER")
def fermer_session():
    session_caisse = session_ouverte_du_caissier()
    if session_caisse is None:
        flash("Aucune session ouverte à clôturer.", "erreur")
        return redirect(url_for("caisse.index"))
    cash_reel, om_reel = montant_saisi("montant_final_cash"), montant_saisi("montant_final_om")
    if cash_reel is None or om_reel is None:
        flash("Les montants finaux doivent être des entiers positifs ou nuls.", "erreur")
        return redirect(url_for("caisse.cloture"))
    en_attente = db.session.scalar(
        select(func.count(Commande.id_commande)).where(
            Commande.session_id == session_caisse.id_session,
            Commande.statut_paiement == "EN_ATTENTE",
        )
    )
    if en_attente and request.form.get("confirmer_tickets_attente") != "on":
        flash("Confirmez que les tickets en attente seront ignorés ou reportés avant de clôturer.", "erreur")
        return redirect(url_for("caisse.cloture"))
    session_caisse.montant_final_cash = cash_reel
    session_caisse.montant_final_om = om_reel
    session_caisse.fin = maintenant()
    session_caisse.statut = "FERMEE"
    db.session.commit()
    flash("Session clôturée. Les écarts éventuels seront visibles à la prochaine passation.", "succes")
    return redirect(url_for("caisse.index"))


@caisse_bp.route("/reapprovisionnement", methods=["GET", "POST"])
@connexion_requise("CAISSIER")
def reapprovisionnement():
    if request.method == "POST":
        try:
            produit_id, quantite = int(request.form.get("produit_id", "")), int(request.form.get("quantite", ""))
        except ValueError:
            produit_id, quantite = 0, 0
        produit = db.session.get(Produit, produit_id)
        if produit is None or quantite <= 0:
            flash("Choisissez un produit et une quantité positive.", "erreur")
        else:
            from ..models import Reapprovisionnement
            produit.quantite_en_stock += quantite
            db.session.add(Reapprovisionnement(produit_id=produit.id_produit, personnel_id=session["personnel_id"], quantite_ajoutee=quantite))
            db.session.commit()
            flash(f"Réapprovisionnement de {produit.nom} enregistré : +{quantite}.", "succes")
        return redirect(url_for("caisse.reapprovisionnement"))
    produits = db.session.scalars(select(Produit).order_by(Produit.nom)).all()
    from ..models import Reapprovisionnement
    historiques = db.session.scalars(select(Reapprovisionnement).order_by(Reapprovisionnement.date_heure.desc()).limit(20)).all()
    return render_template("caisse/reapprovisionnement.html", produits=produits, historiques=historiques)


@caisse_bp.route("/avoirs/<int:avoir_id>/recuperer", methods=["POST"])
@connexion_requise("CAISSIER")
def recuperer_avoir(avoir_id):
    session_caisse = session_ouverte_du_caissier()
    avoir = db.session.get(Avoir, avoir_id)
    if session_caisse is None:
        flash("Ouvrez une session avant de remettre un avoir au client.", "erreur")
    elif avoir is None or avoir.statut != "EN_ATTENTE":
        flash("Cet avoir n’est plus disponible.", "erreur")
    else:
        avoir.statut = "RECUPERE"
        avoir.session_recuperation_id = session_caisse.id_session
        avoir.date_recuperation = maintenant()
        db.session.commit()
        flash(f"Avoir de {avoir.montant} F remis au client. Il est retiré du cash théorique.", "succes")
    return redirect(url_for("caisse.index") + "#avoirs")


@caisse_bp.route("/bilans")
@connexion_requise("CAISSIER")
def bilans():
    sessions = db.session.scalars(select(SessionCaisse).where(SessionCaisse.statut == "FERMEE").order_by(SessionCaisse.fin.desc()).limit(30)).all()
    lignes = []
    for session_terminee in sessions:
        _, _, _, cash, om, _ = donnees_tableau(session_terminee)
        cash_theorique = session_terminee.montant_initial_cash + cash
        om_theorique = session_terminee.montant_initial_om + om
        lignes.append((session_terminee, cash_theorique, om_theorique, session_terminee.montant_final_cash - cash_theorique, session_terminee.montant_final_om - om_theorique))
    return render_template("caisse/bilans.html", lignes=lignes)
