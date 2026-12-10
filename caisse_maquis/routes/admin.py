from collections import defaultdict
from datetime import datetime, time, timedelta, timezone
from decimal import Decimal

from flask import Blueprint, flash, redirect, render_template, request, url_for
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

from ..extensions import db
from ..models import Commande, Personnel, Produit, SessionCaisse
from .auth import connexion_requise
from .caisse import SEUIL_STOCK_BAS, total_commande, totaux_session


admin_bp = Blueprint("admin", __name__, url_prefix="/administration")
JOURS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]


def nom_valide(nom):
    return nom.strip() if nom and len(nom.strip()) <= 100 else ""


def prix_saisi():
    try:
        prix = int((request.form.get("prix") or "").strip())
    except ValueError:
        return -1
    return prix if 0 <= prix <= 10_000_000 else -1


def statistiques_ventes(nb_jours=7):
    """Chiffre d'affaires encaissé par jour et top produits (calcul Python : trafic faible)."""
    aujourd_hui = datetime.now(timezone.utc).date()
    debut = datetime.combine(aujourd_hui - timedelta(days=nb_jours - 1), time.min, tzinfo=timezone.utc)
    commandes = db.session.scalars(
        select(Commande).where(Commande.statut_paiement == "PAYEE", Commande.heure_commande >= debut)
    ).all()
    par_jour = defaultdict(lambda: Decimal("0"))
    tickets_jour = defaultdict(int)
    produits = defaultdict(lambda: {"quantite": 0, "montant": Decimal("0")})
    for commande in commandes:
        jour = commande.heure_commande.date()
        total = total_commande(commande)
        par_jour[jour] += total
        tickets_jour[jour] += 1
        for ligne in commande.lignes:
            produits[ligne.produit.nom]["quantite"] += ligne.quantite
            produits[ligne.produit.nom]["montant"] += ligne.quantite * ligne.prix_unitaire
    jours = []
    for decalage in range(nb_jours - 1, -1, -1):
        jour = aujourd_hui - timedelta(days=decalage)
        jours.append({
            "libelle": "Auj." if decalage == 0 else JOURS[jour.weekday()],
            "date": jour.strftime("%d/%m"),
            "montant": par_jour[jour],
            "tickets": tickets_jour[jour],
        })
    maximum = max((jour["montant"] for jour in jours), default=Decimal("0")) or Decimal("1")
    for jour in jours:
        jour["hauteur"] = int(jour["montant"] * 100 / maximum)
    top = sorted(produits.items(), key=lambda item: -item[1]["montant"])[:5]
    return {
        "jours": jours,
        "semaine": sum((jour["montant"] for jour in jours), Decimal("0")),
        "aujourd_hui": jours[-1]["montant"],
        "tickets_aujourd_hui": jours[-1]["tickets"],
        "top": top,
        "top_max": top[0][1]["montant"] if top and top[0][1]["montant"] else Decimal("1"),
    }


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
    session_en_cours = db.session.scalar(
        select(SessionCaisse).where(SessionCaisse.statut == "OUVERTE").order_by(SessionCaisse.debut.desc())
    )
    return render_template(
        "admin/index.html", caissiers=caissiers, serveuses=serveuses, produits=produits,
        valeur_stock=valeur_stock,
        bilans=[(s, totaux_session(s)) for s in sessions_fermees],
        produits_actifs=sum(1 for produit in produits if produit.actif),
        unites_stock=sum(produit.quantite_en_stock for produit in produits),
        stock_bas=[p for p in produits if p.actif and p.quantite_en_stock <= SEUIL_STOCK_BAS],
        seuil_stock_bas=SEUIL_STOCK_BAS,
        stats=statistiques_ventes(),
        session_en_cours=session_en_cours,
        totaux_en_cours=totaux_session(session_en_cours) if session_en_cours else None,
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
    return redirect(url_for("admin.index") + "#equipe")


@admin_bp.route("/caissiers/<int:personnel_id>/statut", methods=["POST"])
@connexion_requise("ADMIN")
def basculer_caissier(personnel_id):
    caissier = db.session.get(Personnel, personnel_id)
    if caissier is None or caissier.role != "CAISSIER":
        flash("Caissier introuvable.", "erreur")
    else:
        caissier.actif = not caissier.actif
        db.session.commit()
        flash(f"{caissier.nom} est maintenant {'actif' if caissier.actif else 'désactivé'}.", "succes")
    return redirect(url_for("admin.index") + "#equipe")


@admin_bp.route("/caissiers/<int:personnel_id>/mot-de-passe", methods=["POST"])
@connexion_requise("ADMIN")
def reinitialiser_mot_de_passe(personnel_id):
    caissier = db.session.get(Personnel, personnel_id)
    mot_de_passe = request.form.get("mot_de_passe", "")
    if caissier is None or caissier.role != "CAISSIER":
        flash("Caissier introuvable.", "erreur")
    elif len(mot_de_passe) < 8:
        flash("Le nouveau mot de passe doit contenir au moins 8 caractères.", "erreur")
    else:
        caissier.mot_de_passe_hash = generate_password_hash(mot_de_passe)
        db.session.commit()
        flash(f"Mot de passe de {caissier.nom} réinitialisé.", "succes")
    return redirect(url_for("admin.index") + "#equipe")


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
    return redirect(url_for("admin.index") + "#equipe")


@admin_bp.route("/serveuses/<int:personnel_id>/statut", methods=["POST"])
@connexion_requise("ADMIN")
def basculer_serveuse(personnel_id):
    serveuse = db.session.get(Personnel, personnel_id)
    if serveuse is None or serveuse.role != "SERVEUR":
        flash("Serveuse introuvable.", "erreur")
    else:
        serveuse.actif = not serveuse.actif
        db.session.commit()
        flash(f"{serveuse.nom} est maintenant {'active' if serveuse.actif else 'désactivée'}.", "succes")
    return redirect(url_for("admin.index") + "#equipe")


@admin_bp.route("/produits", methods=["POST"])
@connexion_requise("ADMIN")
def creer_produit():
    nom, prix = nom_valide(request.form.get("nom", "")), prix_saisi()
    if not nom or prix < 0:
        flash("Indiquez un nom et un prix positif ou nul.", "erreur")
    else:
        try:
            db.session.add(Produit(nom=nom, prix_actuel=prix, quantite_en_stock=0))
            db.session.commit()
            flash(f"Le produit {nom} a été ajouté. Son stock se renseigne au réapprovisionnement.", "succes")
        except IntegrityError:
            db.session.rollback()
            flash("Ce produit existe déjà.", "erreur")
    return redirect(url_for("admin.index") + "#produits")


@admin_bp.route("/produits/<int:produit_id>", methods=["POST"])
@connexion_requise("ADMIN")
def modifier_produit(produit_id):
    produit, nom, prix = db.session.get(Produit, produit_id), nom_valide(request.form.get("nom", "")), prix_saisi()
    if produit is None:
        flash("Produit introuvable.", "erreur")
    elif not nom or prix < 0:
        flash("Le nom et le prix sont obligatoires.", "erreur")
    else:
        try:
            produit.nom, produit.prix_actuel = nom, prix
            produit.actif = request.form.get("actif") == "on"
            db.session.commit()
            flash(f"Produit {nom} mis à jour.", "succes")
        except IntegrityError:
            db.session.rollback()
            flash("Ce produit existe déjà.", "erreur")
    return redirect(url_for("admin.index") + "#produits")
