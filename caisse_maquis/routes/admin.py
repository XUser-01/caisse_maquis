import csv
import io
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from flask import Blueprint, Response, flash, redirect, render_template, request, url_for
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from werkzeug.security import generate_password_hash

from ..extensions import db
from ..models import Commande, Depense, Passation, Personnel, Perte, Produit, SessionCaisse
from .auth import connexion_requise
from .caisse import SEUIL_STOCK_BAS, cout_unitaire, montant_saisi, total_commande, totaux_session


admin_bp = Blueprint("admin", __name__, url_prefix="/administration")
JOURS = ["Lun", "Mar", "Mer", "Jeu", "Ven", "Sam", "Dim"]


def nom_valide(nom):
    return nom.strip() if nom and len(nom.strip()) <= 100 else ""


def prix_saisi(champ="prix", facultatif=False):
    valeur = (request.form.get(champ) or "").strip()
    if facultatif and valeur == "":
        return None
    try:
        prix = int(valeur)
    except ValueError:
        return -1
    return prix if 0 <= prix <= 10_000_000 else -1


def categorie_saisie():
    return (request.form.get("categorie") or "").strip()[:50].capitalize() or None


def analyser_commandes(commandes):
    """Agrège un lot de tickets payés : CA, coût, ventes par produit, par jour, par caissier."""
    resultat = {
        "chiffre": Decimal("0"), "cout": Decimal("0"), "tickets": 0,
        "produits": defaultdict(lambda: {"quantite": 0, "montant": Decimal("0"), "cout": Decimal("0")}),
        "jours": defaultdict(lambda: {"montant": Decimal("0"), "tickets": 0}),
        "caissiers": defaultdict(lambda: {"montant": Decimal("0"), "tickets": 0}),
        "categories": defaultdict(lambda: Decimal("0")),
    }
    for commande in commandes:
        total = total_commande(commande)
        resultat["chiffre"] += total
        resultat["tickets"] += 1
        jour = commande.heure_commande.date()
        resultat["jours"][jour]["montant"] += total
        resultat["jours"][jour]["tickets"] += 1
        caissier = commande.session_caisse.caissier.nom
        resultat["caissiers"][caissier]["montant"] += total
        resultat["caissiers"][caissier]["tickets"] += 1
        for ligne in commande.lignes:
            montant = ligne.quantite * ligne.prix_unitaire
            cout = ligne.quantite * cout_unitaire(ligne)
            resultat["cout"] += cout
            fiche = resultat["produits"][ligne.produit.nom]
            fiche["quantite"] += ligne.quantite
            fiche["montant"] += montant
            fiche["cout"] += cout
            resultat["categories"][ligne.produit.categorie or "Sans catégorie"] += montant
    resultat["benefice"] = resultat["chiffre"] - resultat["cout"]
    return resultat


def commandes_payees(debut, fin):
    return db.session.scalars(
        select(Commande).where(Commande.statut_paiement == "PAYEE",
                               Commande.heure_commande >= debut, Commande.heure_commande < fin)
        .order_by(Commande.heure_commande)
    ).all()


def periode_demandee():
    aujourd_hui = datetime.now(timezone.utc).date()
    try:
        du = date.fromisoformat(request.args.get("du", ""))
    except ValueError:
        du = aujourd_hui - timedelta(days=6)
    try:
        au = date.fromisoformat(request.args.get("au", ""))
    except ValueError:
        au = aujourd_hui
    if au < du:
        du, au = au, du
    debut = datetime.combine(du, time.min, tzinfo=timezone.utc)
    fin = datetime.combine(au + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return du, au, debut, fin


def statistiques_ventes(nb_jours=7):
    """Chiffre d'affaires encaissé par jour et top produits (calcul Python : trafic faible)."""
    aujourd_hui = datetime.now(timezone.utc).date()
    debut = datetime.combine(aujourd_hui - timedelta(days=nb_jours - 1), time.min, tzinfo=timezone.utc)
    commandes = db.session.scalars(
        select(Commande).where(Commande.statut_paiement == "PAYEE", Commande.heure_commande >= debut)
    ).all()
    benefice_jour = sum((total_commande(c) - sum((l.quantite * cout_unitaire(l) for l in c.lignes), Decimal("0"))
                         for c in commandes if c.heure_commande.date() == aujourd_hui), Decimal("0"))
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
        "benefice_aujourd_hui": benefice_jour,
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
        categories=sorted({p.categorie for p in produits if p.categorie}),
        passations_ecart=db.session.scalars(
            select(Passation).where(Passation.statut == "AVEC_ECART").order_by(Passation.date_heure.desc()).limit(8)
        ).all(),
        sans_prix_achat=sum(1 for p in produits if p.actif and p.prix_achat is None),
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
    prix_achat = prix_saisi("prix_achat", facultatif=True)
    if not nom or prix < 0 or prix_achat == -1:
        flash("Indiquez un nom et des prix positifs ou nuls.", "erreur")
    else:
        try:
            db.session.add(Produit(nom=nom, prix_actuel=prix, prix_achat=prix_achat,
                                   categorie=categorie_saisie(), quantite_en_stock=0))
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
    prix_achat = prix_saisi("prix_achat", facultatif=True)
    if produit is None:
        flash("Produit introuvable.", "erreur")
    elif not nom or prix < 0 or prix_achat == -1:
        flash("Le nom et le prix de vente sont obligatoires ; les prix doivent être positifs.", "erreur")
    else:
        try:
            produit.nom, produit.prix_actuel, produit.prix_achat = nom, prix, prix_achat
            produit.categorie = categorie_saisie()
            produit.actif = request.form.get("actif") == "on"
            db.session.commit()
            flash(f"Produit {nom} mis à jour.", "succes")
        except IntegrityError:
            db.session.rollback()
            flash("Ce produit existe déjà.", "erreur")
    return redirect(url_for("admin.index") + "#produits")


@admin_bp.route("/sessions/<int:session_id>/cloturer", methods=["POST"])
@connexion_requise("ADMIN")
def cloturer_d_office(session_id):
    """Clôture une session oubliée par un caissier, pour débloquer la caisse."""
    session_caisse = db.session.get(SessionCaisse, session_id)
    cash, om = montant_saisi("montant_final_cash", ""), montant_saisi("montant_final_om", "")
    if session_caisse is None or session_caisse.statut != "OUVERTE":
        flash("Cette session n’est plus ouverte.", "erreur")
    elif cash is None or om is None:
        flash("Saisissez le cash et le Mobile Money réellement constatés.", "erreur")
    else:
        fin = datetime.now(timezone.utc)
        debut = session_caisse.debut if session_caisse.debut.tzinfo else session_caisse.debut.replace(tzinfo=timezone.utc)
        session_caisse.fin = max(fin, debut + timedelta(seconds=1))
        session_caisse.montant_final_cash, session_caisse.montant_final_om = cash, om
        session_caisse.statut = "FERMEE"
        db.session.commit()
        flash(f"Session de {session_caisse.caissier.nom} clôturée d’office. La caisse peut être reprise.", "succes")
    return redirect(url_for("admin.index") + "#tableau")


@admin_bp.route("/rapports")
@connexion_requise("ADMIN")
def rapports():
    du, au, debut, fin = periode_demandee()
    analyse = analyser_commandes(commandes_payees(debut, fin))
    sessions = db.session.scalars(select(SessionCaisse).where(
        SessionCaisse.debut >= debut, SessionCaisse.debut < fin).order_by(SessionCaisse.debut)).all()
    encaisse = {"cash": Decimal("0"), "om": Decimal("0"), "ecarts": Decimal("0")}
    totaux = {}
    for s in sessions:
        t = totaux[s.id_session] = totaux_session(s)
        encaisse["cash"] += t["cash_ventes"]
        encaisse["om"] += t["om_ventes"]
        if t["ecart_cash"] is not None:
            encaisse["ecarts"] += t["ecart_cash"] + t["ecart_om"]
    depenses = db.session.scalars(select(Depense).where(Depense.date_heure >= debut, Depense.date_heure < fin)
                                  .order_by(Depense.date_heure.desc())).all()
    pertes = db.session.scalars(select(Perte).where(Perte.date_heure >= debut, Perte.date_heure < fin)
                                .order_by(Perte.date_heure.desc())).all()
    total_depenses = sum((d.montant for d in depenses), Decimal("0"))
    valeur_pertes = sum((p.quantite * (p.produit.prix_achat or p.produit.prix_actuel) for p in pertes), Decimal("0"))
    produits = sorted(analyse["produits"].items(), key=lambda item: -item[1]["montant"])
    categories = sorted(analyse["categories"].items(), key=lambda item: -item[1])
    max_produit = produits[0][1]["montant"] if produits and produits[0][1]["montant"] else Decimal("1")
    max_categorie = categories[0][1] if categories and categories[0][1] else Decimal("1")
    aujourd_hui = datetime.now(timezone.utc).date()
    raccourcis = [
        ("Aujourd’hui", aujourd_hui, aujourd_hui),
        ("Hier", aujourd_hui - timedelta(days=1), aujourd_hui - timedelta(days=1)),
        ("7 jours", aujourd_hui - timedelta(days=6), aujourd_hui),
        ("Ce mois", aujourd_hui.replace(day=1), aujourd_hui),
        ("30 jours", aujourd_hui - timedelta(days=29), aujourd_hui),
    ]
    return render_template(
        "admin/rapports.html", du=du, au=au, analyse=analyse, encaisse=encaisse,
        produits=produits, categories=categories, max_produit=max_produit, max_categorie=max_categorie,
        caissiers=sorted(analyse["caissiers"].items(), key=lambda item: -item[1]["montant"]),
        jours=sorted(analyse["jours"].items()), sessions=sessions, totaux=totaux,
        depenses=depenses, total_depenses=total_depenses, pertes=pertes, valeur_pertes=valeur_pertes,
        resultat_net=analyse["benefice"] - total_depenses - valeur_pertes, raccourcis=raccourcis,
    )


@admin_bp.route("/rapports.csv")
@connexion_requise("ADMIN")
def rapports_csv():
    du, au, debut, fin = periode_demandee()
    sortie = io.StringIO()
    sortie.write("\ufeff")  # BOM : accents corrects à l'ouverture dans Excel
    ecrivain = csv.writer(sortie, delimiter=";")
    ecrivain.writerow(["Date", "Heure", "Ticket", "Table / client", "Caissier", "Serveuse", "Session",
                       "Produit", "Catégorie", "Quantité", "Prix unitaire", "Montant", "Coût d'achat", "Marge"])
    for commande in commandes_payees(debut, fin):
        for ligne in commande.lignes:
            montant = ligne.quantite * ligne.prix_unitaire
            cout = ligne.quantite * cout_unitaire(ligne)
            ecrivain.writerow([
                commande.heure_commande.strftime("%d/%m/%Y"), commande.heure_commande.strftime("%H:%M"),
                commande.numero_ticket, commande.libelle or "", commande.session_caisse.caissier.nom,
                commande.serveuse.nom, commande.session_caisse.type_session, ligne.produit.nom,
                ligne.produit.categorie or "", ligne.quantite, int(ligne.prix_unitaire), int(montant),
                int(cout), int(montant - cout),
            ])
    nom_fichier = f"ventes_{du.isoformat()}_{au.isoformat()}.csv"
    return Response(sortie.getvalue(), mimetype="text/csv; charset=utf-8",
                    headers={"Content-Disposition": f"attachment; filename={nom_fichier}"})
