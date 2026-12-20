from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal, InvalidOperation

from flask import Blueprint, abort, flash, g, redirect, render_template, request, session, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from ..extensions import db
from ..models import (
    Avoir, CaissePassation, Commande, Depense, LigneCommande, Paiement, Passation,
    Personnel, Perte, Presence, Produit, Reapprovisionnement, SessionCaisse, StockPassation,
)
from .auth import connexion_requise


FOND_DE_CAISSE = Decimal("22000")
HEURE_DEBUT_NUIT = 17
ESSAIS_NUMERO_TICKET = 5
PLAFOND_AVOIR = Decimal("500")
SEUIL_STOCK_BAS = 5
MOTIFS_DEPENSE = ["Glace", "Charbon", "Gaz", "Transport", "Sachets / emballages", "Eau", "Divers"]
MOTIFS_PERTE = ["Bouteille cassée", "Produit périmé", "Offert par la maison", "Erreur de service", "Vol constaté"]
caisse_bp = Blueprint("caisse", __name__, url_prefix="/caisse")


# --------------------------------------------------------------------------
# Outils
# --------------------------------------------------------------------------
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
        return None, precedente, (
            f"La session {precedente.type_session} ouverte par {precedente.caissier.nom} "
            f"à {precedente.debut.strftime('%H:%M')} le {precedente.debut.strftime('%d/%m')} "
            "doit d’abord être clôturée."
        )
    if not aujourd_hui:
        return ("JOUR" if reference.hour < HEURE_DEBUT_NUIT else "NUIT"), precedente, None

    derniere_aujourd_hui = aujourd_hui[0]
    if derniere_aujourd_hui.statut == "OUVERTE":
        return None, precedente, "La session en cours doit d’abord être clôturée."
    if derniere_aujourd_hui.type_session == "NUIT":
        return None, precedente, "Les sessions JOUR et NUIT sont déjà terminées aujourd’hui. À demain !"
    if reference.hour < HEURE_DEBUT_NUIT:
        return None, precedente, f"La session NUIT ne peut être ouverte qu’à partir de {HEURE_DEBUT_NUIT} h."
    return "NUIT", precedente, None


def montant_initial_om_pour(type_session, precedente, om_verifie, reference):
    """Mobile Money de départ d'une nouvelle session (cahier, section 5).

    Le solde OM s'accumule seulement de la session JOUR vers la session NUIT
    du même jour. Dans tous les autres cas (nouvelle journée, Jour 0), il
    repart à 0 : le patron l'a récupéré.
    """
    if (
        precedente is not None
        and type_session == "NUIT"
        and precedente.type_session == "JOUR"
        and precedente.debut.date() == reference.date()
    ):
        return om_verifie
    return Decimal("0")


def prochain_numero_ticket(annee_iso, semaine_iso):
    dernier = db.session.scalar(select(func.max(Commande.numero_ticket)).where(
        Commande.annee_iso == annee_iso, Commande.semaine_iso == semaine_iso))
    return (dernier or 0) + 1


def enregistrer_ticket(session_id, serveuse_id, libelle, lignes, prix, quand=None):
    """Crée le ticket et ses lignes. Si deux tickets prennent le même numéro
    au même instant (contrainte unique par semaine ISO), on recommence avec le
    numéro suivant au lieu de planter. `quand` sert aux ventes faites hors
    ligne : le ticket garde l'heure réelle de la vente."""
    for essai in range(ESSAIS_NUMERO_TICKET):
        moment = quand or maintenant()
        iso = moment.isocalendar()
        commande = Commande(session_id=session_id, serveuse_id=serveuse_id,
                            annee_iso=iso.year, semaine_iso=iso.week,
                            numero_ticket=prochain_numero_ticket(iso.year, iso.week),
                            libelle=libelle, heure_commande=moment)
        db.session.add(commande)
        try:
            db.session.flush()
            db.session.add_all([
                LigneCommande(commande_id=commande.id_commande, produit_id=produit_id, quantite=quantite,
                              prix_unitaire=prix[produit_id][0], prix_achat_unitaire=prix[produit_id][1])
                for produit_id, quantite in lignes.items()
            ])
            db.session.commit()
            return commande
        except IntegrityError:
            db.session.rollback()
            if essai == ESSAIS_NUMERO_TICKET - 1:
                raise
    return None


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


def montant_saisi(nom, defaut="0"):
    valeur = (request.form.get(nom) or defaut).strip().replace(" ", "").replace(" ", "")
    try:
        montant = Decimal(valeur)
    except (InvalidOperation, ValueError):
        return None
    if not montant.is_finite():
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
        requete = requete.where(LigneCommande.produit_id.in_(list(produit_ids)))
    return {produit_id: int(quantite) for produit_id, quantite in db.session.execute(requete).all()}


def tickets_session(session_caisse):
    commandes = db.session.scalars(
        select(Commande).where(Commande.session_id == session_caisse.id_session)
        .order_by(Commande.heure_commande.desc())
    ).all()
    return [(commande, total_commande(commande)) for commande in commandes]


def somme_paiements(session_caisse, mode):
    return Decimal(db.session.scalar(
        select(func.coalesce(func.sum(Paiement.montant), 0)).join(Commande)
        .where(Commande.session_id == session_caisse.id_session, Paiement.mode_paiement == mode)
    ) or 0)


def totaux_session(session_caisse):
    """Calcule en un seul endroit les montants théoriques d'une session."""
    cash_ventes = somme_paiements(session_caisse, "CASH")
    om_ventes = somme_paiements(session_caisse, "MOBILE_MONEY")
    avoirs_recuperes = Decimal(db.session.scalar(
        select(func.coalesce(func.sum(Avoir.montant), 0)).where(
            Avoir.session_recuperation_id == session_caisse.id_session,
            Avoir.statut == "RECUPERE",
        )
    ) or 0)
    depenses = Decimal(db.session.scalar(
        select(func.coalesce(func.sum(Depense.montant), 0)).where(Depense.session_id == session_caisse.id_session)
    ) or 0)
    cash_theorique = session_caisse.montant_initial_cash + cash_ventes - avoirs_recuperes - depenses
    om_theorique = session_caisse.montant_initial_om + om_ventes
    resultat = {
        "depenses": depenses,
        "cash_ventes": cash_ventes,
        "om_ventes": om_ventes,
        "avoirs_recuperes": avoirs_recuperes,
        "cash_theorique": cash_theorique,
        "om_theorique": om_theorique,
        "ecart_cash": None,
        "ecart_om": None,
    }
    if session_caisse.statut == "FERMEE":
        resultat["ecart_cash"] = session_caisse.montant_final_cash - cash_theorique
        resultat["ecart_om"] = session_caisse.montant_final_om - om_theorique
    return resultat


def produits_avec_disponible():
    produits_actifs = db.session.scalars(
        select(Produit).where(Produit.actif.is_(True)).order_by(Produit.nom)
    ).all()
    reserves = stock_reserve()
    return [
        (produit, max(0, produit.quantite_en_stock - reserves.get(produit.id_produit, 0)))
        for produit in produits_actifs
    ]


def preparer_impression(commande_id, recu=None, rendu=None):
    session["a_imprimer"] = {"id": commande_id, "recu": recu, "rendu": rendu}


def retour_caisse(onglet="tickets"):
    return redirect(url_for("caisse.index") + f"#{onglet}")


# --------------------------------------------------------------------------
# Tableau de caisse / prise de poste
# --------------------------------------------------------------------------
@caisse_bp.route("/")
@connexion_requise("CAISSIER")
def index():
    session_caisse = session_ouverte_du_caissier()
    if session_caisse is not None:
        produits = produits_avec_disponible()
        presences, serveuses = [], []
        if session_caisse.type_session == "NUIT":
            presences = db.session.scalars(
                select(Presence).where(Presence.session_id == session_caisse.id_session)
                .order_by(Presence.heure_arrivee.desc())
            ).all()
            serveuses = db.session.scalars(
                select(Personnel).where(Personnel.role == "SERVEUR", Personnel.actif.is_(True))
                .order_by(Personnel.nom)
            ).all()
        tickets = tickets_session(session_caisse)
        totaux = totaux_session(session_caisse)
        avoirs = db.session.scalars(
            select(Avoir).where(Avoir.statut == "EN_ATTENTE").order_by(Avoir.date_creation)
        ).all()
        en_attente = [(c, t) for c, t in tickets if c.statut_paiement == "EN_ATTENTE"]
        payes = [(c, t) for c, t in tickets if c.statut_paiement == "PAYEE"]
        a_imprimer = session.pop("a_imprimer", None)
        depenses = db.session.scalars(
            select(Depense).where(Depense.session_id == session_caisse.id_session).order_by(Depense.date_heure.desc())
        ).all()
        categories = sorted({p.categorie for p, _ in produits if p.categorie})
        return render_template(
            "caisse/tableau.html",
            session_caisse=session_caisse,
            produits=produits,
            presences=presences,
            serveuses=serveuses,
            presentes=[p for p in presences if p.heure_depart is None],
            tickets=tickets,
            tickets_ouverts=en_attente,
            depenses=depenses,
            categories=categories,
            motifs_depense=MOTIFS_DEPENSE,
            nb_en_attente=len(en_attente),
            montant_en_attente=sum((t for _, t in en_attente), Decimal("0")),
            nb_payes=len(payes),
            ventes_session=sum((t for _, t in payes), Decimal("0")),
            stock_produits=db.session.scalars(select(Produit).order_by(Produit.nom)).all(),
            totaux=totaux,
            avoirs=avoirs,
            a_imprimer=a_imprimer,
            celebrer=session.pop("celebrer", False),
            seuil_stock_bas=SEUIL_STOCK_BAS,
            plafond_avoir=PLAFOND_AVOIR,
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

    cash_verifie = montant_saisi("montant_cash_verifie", "")
    om_verifie = montant_saisi("montant_om_verifie", "")
    if precedente is None:
        # Jour 0 : rien à vérifier, le fond de caisse est remis par le patron.
        cash_verifie = cash_verifie if cash_verifie is not None else FOND_DE_CAISSE
        om_verifie = om_verifie if om_verifie is not None else Decimal("0")
    if cash_verifie is None or om_verifie is None:
        flash("Les montants comptés doivent être des entiers positifs ou nuls.", "erreur")
        return redirect(url_for("caisse.index"))

    montant_initial_om = montant_initial_om_pour(type_session, precedente, om_verifie, reference)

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

    ecarts = False
    if precedente is not None:
        passation = Passation(
            session_sortante_id=precedente.id_session,
            session_entrante_id=nouvelle_session.id_session,
            personnel_sortant_id=precedente.personnel_id,
            personnel_entrant_id=session["personnel_id"],
            statut="VALIDEE",
            observations=(request.form.get("observations") or "").strip()[:2000] or None,
        )
        db.session.add(passation)
        db.session.flush()

        db.session.add_all([
            CaissePassation(passation_id=passation.id_passation, mode_paiement="CASH",
                            montant_declare=precedente.montant_final_cash, montant_verifie=cash_verifie),
            CaissePassation(passation_id=passation.id_passation, mode_paiement="MOBILE_MONEY",
                            montant_declare=precedente.montant_final_om, montant_verifie=om_verifie),
        ])
        ecarts = cash_verifie != precedente.montant_final_cash or om_verifie != precedente.montant_final_om
        for produit in produits:
            quantite_declaree = produit.quantite_en_stock
            quantite_verifiee = stocks_verifies[produit.id_produit]
            db.session.add(StockPassation(
                passation_id=passation.id_passation, produit_id=produit.id_produit,
                quantite_declaree=quantite_declaree, quantite_verifiee=quantite_verifiee,
            ))
            ecarts = ecarts or quantite_declaree != quantite_verifiee
        passation.statut = "AVEC_ECART" if ecarts else "VALIDEE"

        # Report : les tickets restés en attente passent sur la nouvelle session.
        reportes = db.session.scalars(select(Commande).where(
            Commande.session_id == precedente.id_session, Commande.statut_paiement == "EN_ATTENTE")).all()
        for commande in reportes:
            commande.session_id = nouvelle_session.id_session
        if reportes:
            flash(f"{len(reportes)} ticket{'s' if len(reportes) > 1 else ''} en attente de la session précédente "
                  f"repris dans votre session.", "info")

    for produit in produits:
        produit.quantite_en_stock = stocks_verifies[produit.id_produit]
    db.session.commit()
    if ecarts:
        flash(f"Session {type_session} ouverte. Des écarts ont été enregistrés dans la passation.", "info")
    else:
        flash(f"Session {type_session} ouverte avec succès. Bon service !", "succes")
    return redirect(url_for("caisse.index"))


# --------------------------------------------------------------------------
# Serveuses
# --------------------------------------------------------------------------
@caisse_bp.route("/presence/<int:personnel_id>/arrivee", methods=["POST"])
@connexion_requise("CAISSIER")
def pointer_arrivee(personnel_id):
    session_caisse = session_ouverte_du_caissier()
    serveuse = db.session.get(Personnel, personnel_id)
    if session_caisse is None or session_caisse.type_session != "NUIT":
        flash("Le pointage des serveuses est disponible uniquement pendant une session NUIT.", "erreur")
    elif serveuse is None or serveuse.role != "SERVEUR" or not serveuse.actif:
        flash("Serveuse introuvable ou inactive.", "erreur")
    else:
        presence = db.session.scalar(select(Presence).where(
            Presence.session_id == session_caisse.id_session, Presence.personnel_id == personnel_id))
        if presence is not None and presence.heure_depart is None:
            flash("Cette serveuse est déjà pointée pour cette session.", "erreur")
        elif presence is not None:
            # Retour après un départ : une seule ligne de présence par session (contrainte unique).
            presence.heure_depart = None
            db.session.commit()
            flash(f"Retour de {serveuse.nom} enregistré.", "succes")
        else:
            db.session.add(Presence(personnel_id=personnel_id, session_id=session_caisse.id_session))
            db.session.commit()
            flash(f"Arrivée de {serveuse.nom} enregistrée.", "succes")
    return retour_caisse("serveuses")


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
    return retour_caisse("serveuses")


# --------------------------------------------------------------------------
# Tickets
# --------------------------------------------------------------------------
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
            return retour_caisse("vente")
        if quantite <= 0:
            flash("Les quantités doivent être supérieures à zéro.", "erreur")
            return retour_caisse("vente")
        lignes[produit_id] = lignes.get(produit_id, 0) + quantite
    if not lignes:
        flash("Ajoutez au moins un produit au ticket.", "erreur")
        return retour_caisse("vente")

    produits = {produit.id_produit: produit for produit in db.session.scalars(
        select(Produit).where(Produit.id_produit.in_(list(lignes)))).all()}
    if len(produits) != len(lignes) or any(not produit.actif for produit in produits.values()):
        flash("Un produit sélectionné est introuvable ou inactif.", "erreur")
        return retour_caisse("vente")
    reserves = stock_reserve(lignes.keys())
    insuffisants = [
        produits[produit_id].nom for produit_id, quantite in lignes.items()
        if produits[produit_id].quantite_en_stock - reserves.get(produit_id, 0) < quantite
    ]
    if insuffisants:
        flash(f"Stock disponible insuffisant pour : {', '.join(insuffisants)}. "
              "Les tickets en attente réservent déjà le stock restant.", "erreur")
        return retour_caisse("vente")

    libelle = (request.form.get("libelle") or "").strip()[:50] or None
    commande_existante = None
    if request.form.get("commande_id"):
        try:
            commande_existante = db.session.get(Commande, int(request.form["commande_id"]))
        except ValueError:
            commande_existante = None
        if (commande_existante is None or commande_existante.session_id != session_caisse.id_session
                or commande_existante.statut_paiement != "EN_ATTENTE"):
            flash("Ce ticket n’est plus ouvert : impossible d’y ajouter des articles.", "erreur")
            return retour_caisse("vente")

    if commande_existante is not None:
        for produit_id, quantite in lignes.items():
            produit = produits[produit_id]
            ligne = next((l for l in commande_existante.lignes
                          if l.produit_id == produit_id and l.prix_unitaire == produit.prix_actuel), None)
            if ligne is not None:
                ligne.quantite += quantite
            else:
                db.session.add(LigneCommande(commande_id=commande_existante.id_commande, produit_id=produit_id,
                                             quantite=quantite, prix_unitaire=produit.prix_actuel,
                                             prix_achat_unitaire=produit.prix_achat))
        if libelle:
            commande_existante.libelle = libelle
        db.session.commit()
        if request.form.get("imprimer") == "1":
            preparer_impression(commande_existante.id_commande)
        flash(f"Articles ajoutés au ticket n° {commande_existante.numero_ticket:03d} "
              f"(nouveau total : {int(total_commande(commande_existante))} F).", "succes")
        return retour_caisse("tickets")

    if session_caisse.type_session == "JOUR":
        serveuse_id = session_caisse.personnel_id
    else:
        try:
            serveuse_id = int(request.form.get("serveuse_id", ""))
        except ValueError:
            serveuse_id = 0
        presence = db.session.scalar(select(Presence).where(
            Presence.session_id == session_caisse.id_session,
            Presence.personnel_id == serveuse_id,
            Presence.heure_depart.is_(None),
        ))
        if presence is None:
            flash("Choisissez une serveuse actuellement présente (onglet Serveuses pour pointer).", "erreur")
            return retour_caisse("vente")

    # Prix figés au moment de la vente (lus avant tout rollback éventuel).
    prix = {produit_id: (produit.prix_actuel, produit.prix_achat) for produit_id, produit in produits.items()}
    commande = enregistrer_ticket(session_caisse.id_session, serveuse_id, libelle, lignes, prix)
    if request.form.get("imprimer") == "1":
        preparer_impression(commande.id_commande)
    flash(f"Ticket n° {commande.numero_ticket:03d} enregistré, en attente de paiement.", "succes")
    return retour_caisse("tickets")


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
        flash(f"Ticket n° {commande.numero_ticket:03d} annulé. Le stock n’a pas été modifié.", "info")
    return retour_caisse("tickets")


@caisse_bp.route("/tickets/<int:commande_id>/payer", methods=["POST"])
@connexion_requise("CAISSIER")
def payer_ticket(commande_id):
    session_caisse = session_ouverte_du_caissier()
    commande = db.session.get(Commande, commande_id)
    cash, om = montant_saisi("cash"), montant_saisi("mobile_money")
    if session_caisse is None or commande is None or commande.session_id != session_caisse.id_session or commande.statut_paiement != "EN_ATTENTE":
        flash("Ce ticket ne peut pas être encaissé.", "erreur")
        return retour_caisse("tickets")
    if cash is None or om is None:
        flash("Les montants reçus doivent être des entiers positifs ou nuls.", "erreur")
        return retour_caisse("tickets")
    total = total_commande(commande)
    recu, monnaie = cash + om, cash + om - total
    if recu < total:
        flash(f"Montant insuffisant : il manque encore {int(total - recu)} F.", "erreur")
        return retour_caisse("tickets")
    monnaie_remise = request.form.get("monnaie_remise") == "on"
    if monnaie > 0 and not monnaie_remise and monnaie > PLAFOND_AVOIR:
        flash(f"L’avoir est limité à {int(PLAFOND_AVOIR)} F. Rendez la monnaie ou ajustez le paiement.", "erreur")
        return retour_caisse("tickets")
    if monnaie > 0 and monnaie_remise and cash < monnaie:
        flash("La monnaie rendue doit pouvoir être prélevée sur le cash reçu.", "erreur")
        return retour_caisse("tickets")
    for ligne in commande.lignes:
        if ligne.produit.quantite_en_stock < ligne.quantite:
            flash(f"Stock insuffisant pour {ligne.produit.nom}. Paiement non enregistré.", "erreur")
            return retour_caisse("tickets")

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

    session["celebrer"] = True
    if request.form.get("imprimer") == "1":
        preparer_impression(commande.id_commande, int(recu),
                            int(monnaie) if monnaie > 0 and monnaie_remise else 0)
    message = f"Ticket n° {commande.numero_ticket:03d} encaissé : {int(total)} F."
    if monnaie > 0 and monnaie_remise:
        message += f" Monnaie rendue : {int(monnaie)} F."
    elif monnaie > 0:
        message += f" Avoir de {int(monnaie)} F créé."
    flash(message, "succes")
    return retour_caisse("tickets")


@caisse_bp.route("/tickets/<int:commande_id>/imprimer")
@connexion_requise("CAISSIER", "ADMIN")
def imprimer_ticket(commande_id):
    commande = db.session.get(Commande, commande_id)
    if commande is None:
        abort(404)
    paiements = {mode: Decimal("0") for mode in ("CASH", "MOBILE_MONEY")}
    for paiement in commande.paiements:
        paiements[paiement.mode_paiement] += paiement.montant
    avoir = db.session.scalar(select(Avoir).where(Avoir.commande_id == commande.id_commande))
    return render_template(
        "impression/ticket.html",
        commande=commande,
        total=total_commande(commande),
        nb_articles=sum(ligne.quantite for ligne in commande.lignes),
        paiements=paiements,
        avoir=avoir,
        recu=request.args.get("recu", type=int),
        rendu=request.args.get("rendu", type=int),
        auto=request.args.get("auto") == "1",
        imprime_le=maintenant(),
        copie=request.args.get("copie") == "1",
    )


# --------------------------------------------------------------------------
# Clôture
# --------------------------------------------------------------------------
@caisse_bp.route("/cloture")
@connexion_requise("CAISSIER")
def cloture():
    session_caisse = session_ouverte_du_caissier()
    if session_caisse is None:
        flash("Aucune session ouverte à clôturer.", "erreur")
        return redirect(url_for("caisse.index"))
    en_attente = db.session.scalars(
        select(Commande).where(
            Commande.session_id == session_caisse.id_session,
            Commande.statut_paiement == "EN_ATTENTE",
        ).order_by(Commande.numero_ticket)
    ).all()
    return render_template(
        "caisse/cloture.html", session_caisse=session_caisse,
        totaux=totaux_session(session_caisse),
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
    cash_reel = montant_saisi("montant_final_cash", "")
    om_reel = montant_saisi("montant_final_om", "")
    if cash_reel is None or om_reel is None:
        flash("Saisissez le cash et le Mobile Money réellement comptés (entiers positifs ou nuls).", "erreur")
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
    fin = maintenant()
    if fin <= session_caisse.debut.replace(tzinfo=session_caisse.debut.tzinfo or timezone.utc):
        fin = session_caisse.debut.replace(tzinfo=session_caisse.debut.tzinfo or timezone.utc) + timedelta(seconds=1)
    session_caisse.montant_final_cash = cash_reel
    session_caisse.montant_final_om = om_reel
    session_caisse.fin = fin
    session_caisse.statut = "FERMEE"
    db.session.commit()
    session["bilan_a_imprimer"] = session_caisse.id_session
    message = "Session clôturée. Les écarts éventuels seront visibles à la prochaine passation."
    if en_attente:
        message += f" {en_attente} ticket{'s' if en_attente > 1 else ''} en attente sera repris par le caissier suivant."
    flash(message, "succes")
    return redirect(url_for("caisse.bilans"))


# --------------------------------------------------------------------------
# Stock & avoirs
# --------------------------------------------------------------------------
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
        elif quantite > 100000:
            flash("Quantité trop élevée : vérifiez votre saisie.", "erreur")
        else:
            produit.quantite_en_stock += quantite
            db.session.add(Reapprovisionnement(produit_id=produit.id_produit,
                                               personnel_id=session["personnel_id"],
                                               quantite_ajoutee=quantite))
            db.session.commit()
            flash(f"Réapprovisionnement de {produit.nom} enregistré : +{quantite} "
                  f"(nouveau stock : {produit.quantite_en_stock}).", "succes")
        return redirect(url_for("caisse.reapprovisionnement"))
    produits = db.session.scalars(select(Produit).order_by(Produit.nom)).all()
    historiques = db.session.scalars(
        select(Reapprovisionnement).order_by(Reapprovisionnement.date_heure.desc()).limit(20)).all()
    pertes = db.session.scalars(select(Perte).order_by(Perte.date_heure.desc()).limit(20)).all()
    return render_template("caisse/reapprovisionnement.html", produits=produits, historiques=historiques,
                           pertes=pertes, motifs_perte=MOTIFS_PERTE,
                           seuil_stock_bas=SEUIL_STOCK_BAS,
                           session_caisse=session_ouverte_du_caissier(),
                           produit_choisi=request.args.get("produit", type=int))


@caisse_bp.route("/pertes", methods=["POST"])
@connexion_requise("CAISSIER")
def declarer_perte():
    try:
        produit_id, quantite = int(request.form.get("produit_id", "")), int(request.form.get("quantite", ""))
    except ValueError:
        produit_id, quantite = 0, 0
    motif = (request.form.get("motif") or "").strip()[:120]
    produit = db.session.get(Produit, produit_id)
    if produit is None or quantite <= 0 or not motif:
        flash("Indiquez le produit, la quantité perdue et le motif.", "erreur")
    elif quantite > produit.quantite_en_stock:
        flash(f"Impossible : il ne reste que {produit.quantite_en_stock} {produit.nom} en stock.", "erreur")
    else:
        session_caisse = session_ouverte_du_caissier()
        produit.quantite_en_stock -= quantite
        db.session.add(Perte(produit_id=produit.id_produit, personnel_id=session["personnel_id"],
                             session_id=session_caisse.id_session if session_caisse else None,
                             quantite=quantite, motif=motif))
        db.session.commit()
        flash(f"Perte enregistrée : −{quantite} {produit.nom} ({motif}). Stock restant : {produit.quantite_en_stock}.", "info")
    return redirect(url_for("caisse.reapprovisionnement") + "#pertes")


@caisse_bp.route("/depenses", methods=["POST"])
@connexion_requise("CAISSIER")
def ajouter_depense():
    session_caisse = session_ouverte_du_caissier()
    montant = montant_saisi("montant", "")
    motif = (request.form.get("motif") or "").strip()[:120]
    if session_caisse is None:
        flash("Ouvrez une session avant d’enregistrer une dépense.", "erreur")
    elif not motif or montant is None or montant <= 0:
        flash("Indiquez un motif et un montant positif.", "erreur")
    elif montant > totaux_session(session_caisse)["cash_theorique"]:
        flash("Montant supérieur au cash disponible en caisse : vérifiez la saisie.", "erreur")
    else:
        db.session.add(Depense(session_id=session_caisse.id_session, personnel_id=session["personnel_id"],
                               motif=motif, montant=montant))
        db.session.commit()
        flash(f"Dépense enregistrée : {motif} — {int(montant)} F retirés du cash théorique.", "succes")
    return retour_caisse("depenses")


@caisse_bp.route("/depenses/<int:depense_id>/supprimer", methods=["POST"])
@connexion_requise("CAISSIER")
def supprimer_depense(depense_id):
    session_caisse = session_ouverte_du_caissier()
    depense = db.session.get(Depense, depense_id)
    if session_caisse is None or depense is None or depense.session_id != session_caisse.id_session:
        flash("Seule une dépense de votre session en cours peut être supprimée.", "erreur")
    else:
        db.session.delete(depense)
        db.session.commit()
        flash("Dépense supprimée.", "info")
    return retour_caisse("depenses")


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
        flash(f"Avoir de {int(avoir.montant)} F remis au client. Il est retiré du cash théorique.", "succes")
    return retour_caisse("avoirs")


# --------------------------------------------------------------------------
# Bilans
# --------------------------------------------------------------------------
@caisse_bp.route("/bilans")
@connexion_requise("CAISSIER")
def bilans():
    sessions = db.session.scalars(
        select(SessionCaisse).where(SessionCaisse.statut == "FERMEE")
        .order_by(SessionCaisse.fin.desc()).limit(30)).all()
    lignes = [(s, totaux_session(s)) for s in sessions]
    return render_template(
        "caisse/bilans.html", lignes=lignes,
        session_caisse=session_ouverte_du_caissier(),
        bilan_a_imprimer=session.pop("bilan_a_imprimer", None),
    )


def cout_unitaire(ligne):
    """Prix d'achat figé à la vente ; à défaut, prix d'achat actuel du produit."""
    if ligne.prix_achat_unitaire is not None:
        return ligne.prix_achat_unitaire
    return ligne.produit.prix_achat or Decimal("0")


def detail_session(session_caisse):
    commandes = db.session.scalars(
        select(Commande).where(Commande.session_id == session_caisse.id_session)
        .order_by(Commande.numero_ticket)).all()
    ventes_produits = defaultdict(lambda: {"quantite": 0, "montant": Decimal("0")})
    par_serveuse = defaultdict(lambda: {"tickets": 0, "montant": Decimal("0")})
    compteurs = {"PAYEE": 0, "EN_ATTENTE": 0, "ANNULEE": 0}
    chiffre = Decimal("0")
    cout = Decimal("0")
    for commande in commandes:
        compteurs[commande.statut_paiement] += 1
        if commande.statut_paiement != "PAYEE":
            continue
        total = total_commande(commande)
        chiffre += total
        par_serveuse[commande.serveuse.nom]["tickets"] += 1
        par_serveuse[commande.serveuse.nom]["montant"] += total
        for ligne in commande.lignes:
            ventes_produits[ligne.produit.nom]["quantite"] += ligne.quantite
            ventes_produits[ligne.produit.nom]["montant"] += ligne.quantite * ligne.prix_unitaire
            cout += ligne.quantite * cout_unitaire(ligne)
    return {
        "cout": cout,
        "benefice": chiffre - cout,
        "depenses": db.session.scalars(select(Depense).where(Depense.session_id == session_caisse.id_session)
                                       .order_by(Depense.date_heure)).all(),
        "pertes": db.session.scalars(select(Perte).where(Perte.session_id == session_caisse.id_session)
                                     .order_by(Perte.date_heure)).all(),
        "compteurs": compteurs,
        "chiffre": chiffre,
        "ventes_produits": sorted(ventes_produits.items(), key=lambda item: -item[1]["montant"]),
        "par_serveuse": sorted(par_serveuse.items(), key=lambda item: -item[1]["montant"]),
    }


@caisse_bp.route("/sessions/<int:session_id>/imprimer")
@connexion_requise("CAISSIER", "ADMIN")
def imprimer_session(session_id):
    session_caisse = db.session.get(SessionCaisse, session_id)
    if session_caisse is None:
        abort(404)
    return render_template(
        "impression/session.html",
        session_caisse=session_caisse,
        totaux=totaux_session(session_caisse),
        detail=detail_session(session_caisse),
        auto=request.args.get("auto") == "1",
        imprime_le=maintenant(),
        imprime_par=g.personnel,
    )
