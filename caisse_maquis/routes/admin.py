from decimal import Decimal

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from flask import Blueprint, flash, redirect, render_template, request, url_for
from werkzeug.security import generate_password_hash

from ..extensions import db
from ..models import Avoir, Commande, Paiement, Personnel, Produit, SessionCaisse
from .auth import connexion_requise


admin_bp = Blueprint("admin", __name__, url_prefix="/administration")


def nom_valide(nom):
    return nom.strip() if nom and len(nom.strip()) <= 100 else ""


def bilan_session(session_caisse):
    cash_ventes = db.session.scalar(
        select(func.coalesce(func.sum(Paiement.montant), 0)).join(Commande).where(
            Commande.session_id == session_caisse.id_session,
            Paiement.mode_paiement == "CASH",
        )
    )
    om_ventes = db.session.scalar(
        select(func.coalesce(func.sum(Paiement.montant), 0)).join(Commande).where(
            Commande.session_id == session_caisse.id_session,
            Paiement.mode_paiement == "MOBILE_MONEY",
        )
    )
    avoirs_remis = db.session.scalar(
        select(func.coalesce(func.sum(Avoir.montant), 0)).where(
            Avoir.session_recuperation_id == session_caisse.id_session,
            Avoir.statut == "RECUPERE",
        )
    )
    cash_theorique = session_caisse.montant_initial_cash + Decimal(cash_ventes or 0) - Decimal(avoirs_remis or 0)
    om_theorique = session_caisse.montant_initial_om + Decimal(om_ventes or 0)
    return cash_theorique, om_theorique


@admin_bp.route("/")
@connexion_requise("ADMIN")
def index():
    caissiers = db.session.scalars(select(Personnel).where(Personnel.role == "CAISSIER").order_by(Personnel.nom)).all()
    serveuses = db.session.scalars(select(Personnel).where(Personnel.role == "SERVEUR").order_by(Personnel.nom)).all()
    produits = db.session.scalars(select(Produit).order_by(Produit.nom)).all()
    valeur_stock = sum((produit.quantite_en_stock * produit.prix_actuel for produit in produits), Decimal("0"))
    sessions_fermees = db.session.scalars(
        select(SessionCaisse).where(SessionCaisse.statut == "FERMEE").order_by(SessionCaisse.fin.desc()).limit(30)
    ).all()
    bilans = []
    for session_terminee in sessions_fermees:
        cash_theorique, om_theorique = bilan_session(session_terminee)
        bilans.append((
            session_terminee, cash_theorique, om_theorique,
            session_terminee.montant_final_cash - cash_theorique,
            session_terminee.montant_final_om - om_theorique,
        ))
    return render_template(
        "admin/index.html", caissiers=caissiers, serveuses=serveuses, produits=produits,
        valeur_stock=valeur_stock, bilans=bilans,
        produits_actifs=sum(1 for produit in produits if produit.actif),
        unites_stock=sum(produit.quantite_en_stock for produit in produits),
    )


@admin_bp.route("/caissiers", methods=["POST"])
@connexion_requise("ADMIN")
def creer_caissier():
    nom, mot_de_passe = nom_valide(request.form.get("nom", "")), request.form.get("mot_de_passe", "")
    if not nom or len(mot_de_passe) < 8:
        flash("Indiquez un nom et un mot de passe d’au moins 8 caractères.", "erreur")
    else:
        try:
            db.session.add(Personnel(nom=nom, role="CAISSIER", mot_de_passe_hash=generate_password_hash(mot_de_passe)))
            db.session.commit()
            flash(f"Le compte de {nom} a été créé.", "succes")
        except IntegrityError:
            db.session.rollback()
            flash("Ce nom est déjà utilisé.", "erreur")
    return redirect(url_for("admin.index") + "#caissiers")


@admin_bp.route("/caissiers/<int:personnel_id>/statut", methods=["POST"])
@connexion_requise("ADMIN")
def basculer_caissier(personnel_id):
    caissier = db.session.get(Personnel, personnel_id)
    if caissier is None or caissier.role != "CAISSIER":
        flash("Caissier introuvable.", "erreur")
    else:
        caissier.actif = not caissier.actif
        db.session.commit()
        flash("Statut du caissier mis à jour.", "succes")
    return redirect(url_for("admin.index") + "#caissiers")


@admin_bp.route("/serveuses", methods=["POST"])
@connexion_requise("ADMIN")
def creer_serveuse():
    nom = nom_valide(request.form.get("nom", ""))
    if not nom:
        flash("Indiquez un nom de serveuse valide.", "erreur")
    else:
        try:
            db.session.add(Personnel(nom=nom, role="SERVEUR"))
            db.session.commit()
            flash(f"{nom} a été ajoutée aux serveuses.", "succes")
        except IntegrityError:
            db.session.rollback()
            flash("Ce nom est déjà utilisé.", "erreur")
    return redirect(url_for("admin.index") + "#serveuses")


@admin_bp.route("/serveuses/<int:personnel_id>/statut", methods=["POST"])
@connexion_requise("ADMIN")
def basculer_serveuse(personnel_id):
    serveuse = db.session.get(Personnel, personnel_id)
    if serveuse is None or serveuse.role != "SERVEUR":
        flash("Serveuse introuvable.", "erreur")
    else:
        serveuse.actif = not serveuse.actif
        db.session.commit()
        flash("Statut de la serveuse mis à jour.", "succes")
    return redirect(url_for("admin.index") + "#serveuses")


@admin_bp.route("/produits", methods=["POST"])
@connexion_requise("ADMIN")
def creer_produit():
    nom = nom_valide(request.form.get("nom", ""))
    try:
        prix = int(request.form.get("prix", ""))
    except ValueError:
        prix = -1
    if not nom or prix < 0:
        flash("Indiquez un nom et un prix positif ou nul.", "erreur")
    else:
        try:
            db.session.add(Produit(nom=nom, prix_actuel=prix, quantite_en_stock=0))
            db.session.commit()
            flash(f"Le produit {nom} a été ajouté.", "succes")
        except IntegrityError:
            db.session.rollback()
            flash("Ce produit existe déjà.", "erreur")
    return redirect(url_for("admin.index") + "#produits")


@admin_bp.route("/produits/<int:produit_id>", methods=["POST"])
@connexion_requise("ADMIN")
def modifier_produit(produit_id):
    produit, nom = db.session.get(Produit, produit_id), nom_valide(request.form.get("nom", ""))
    try:
        prix = int(request.form.get("prix", ""))
    except ValueError:
        prix = -1
    if produit is None:
        flash("Produit introuvable.", "erreur")
    elif not nom or prix < 0:
        flash("Le nom et le prix sont obligatoires.", "erreur")
    else:
        try:
            produit.nom, produit.prix_actuel = nom, prix
            produit.actif = request.form.get("actif") == "on"
            db.session.commit()
            flash("Produit mis à jour.", "succes")
        except IntegrityError:
            db.session.rollback()
            flash("Ce produit existe déjà.", "erreur")
    return redirect(url_for("admin.index") + "#produits")
