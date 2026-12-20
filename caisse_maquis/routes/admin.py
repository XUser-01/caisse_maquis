import csv
import io
from collections import defaultdict
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal

from flask import Blueprint, Response, flash, g, redirect, render_template, request, url_for
from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from ..models import (AjustementStock, Commande, Depense, JournalAdmin, OperationHorsLigne, Passation, Personnel,
                      Perte, Produit, SessionCaisse)
from .auth import connexion_requise
from .caisse import SEUIL_STOCK_BAS, cout_unitaire, montant_saisi, total_commande, totaux_session
from . import statistiques as stats_mod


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


def journaliser(action, detail):
    """Garde une trace des modifications faites par l'administrateur."""
    db.session.add(JournalAdmin(personnel_id=g.personnel.id_personnel, action=action, detail=detail[:500]))


def retour(page, ancre=""):
    """Revient à la page d'origine (champ « retour » du formulaire) ou à la page donnée."""
    cible = request.form.get("retour") or ""
    if cible.startswith("/") and not cible.startswith("//"):
        return redirect(cible)
    return redirect(url_for(page) + (f"#{ancre}" if ancre else ""))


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


def periode_demandee(defaut_jours=7):
    aujourd_hui = datetime.now(timezone.utc).date()
    try:
        du = date.fromisoformat(request.args.get("du", ""))
    except ValueError:
        du = aujourd_hui - timedelta(days=defaut_jours - 1)
    try:
        au = date.fromisoformat(request.args.get("au", ""))
    except ValueError:
        au = aujourd_hui
    if au < du:
        du, au = au, du
    debut = datetime.combine(du, time.min, tzinfo=timezone.utc)
    fin = datetime.combine(au + timedelta(days=1), time.min, tzinfo=timezone.utc)
    return du, au, debut, fin


def raccourcis_periode():
    aujourd_hui = datetime.now(timezone.utc).date()
    return [
        ("Aujourd’hui", aujourd_hui, aujourd_hui),
        ("Hier", aujourd_hui - timedelta(days=1), aujourd_hui - timedelta(days=1)),
        ("7 jours", aujourd_hui - timedelta(days=6), aujourd_hui),
        ("Ce mois", aujourd_hui.replace(day=1), aujourd_hui),
        ("30 jours", aujourd_hui - timedelta(days=29), aujourd_hui),
    ]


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


def jour_utc(jour):
    return datetime.combine(jour, time.min, tzinfo=timezone.utc)


@admin_bp.route("/")
@connexion_requise("ADMIN")
def index():
    aujourd_hui = datetime.now(timezone.utc).date()
    debut_jour, demain = jour_utc(aujourd_hui), jour_utc(aujourd_hui + timedelta(days=1))
    debut_7j = jour_utc(aujourd_hui - timedelta(days=6))
    jour = stats_mod.comparaison(debut_jour, demain)
    semaine = stats_mod.comparaison(debut_7j, demain)
    produits = db.session.scalars(select(Produit).order_by(Produit.nom)).all()
    session_en_cours = db.session.scalar(
        select(SessionCaisse).where(SessionCaisse.statut == "OUVERTE").order_by(SessionCaisse.debut.desc())
    )
    en_attente = db.session.scalars(select(Commande).where(Commande.statut_paiement == "EN_ATTENTE")
                                    .order_by(Commande.heure_commande)).all()
    a_verifier = db.session.scalar(select(func.count()).select_from(OperationHorsLigne).where(
        OperationHorsLigne.statut != "OK", OperationHorsLigne.verifiee_le.is_(None))) or 0
    equipe_7j = stats_mod.performance_equipe(debut_7j, demain)
    return render_template(
        "admin/index.html",
        jour=jour, semaine=semaine, stats=statistiques_ventes(),
        paiements=stats_mod.moyens_paiement(debut_jour, demain),
        temps=stats_mod.repartition_temps(debut_7j, demain),
        equipe=equipe_7j[:5],
        stock=stats_mod.sante_stock(debut_7j, demain),
        valeur_stock=sum((p.quantite_en_stock * p.prix_actuel for p in produits), Decimal("0")),
        produits_actifs=sum(1 for p in produits if p.actif), nb_produits=len(produits),
        stock_bas=[p for p in produits if p.actif and p.quantite_en_stock <= SEUIL_STOCK_BAS],
        seuil_stock_bas=SEUIL_STOCK_BAS,
        sans_prix_achat=sum(1 for p in produits if p.actif and p.prix_achat is None),
        passations_ecart=db.session.scalars(
            select(Passation).where(Passation.statut == "AVEC_ECART").order_by(Passation.date_heure.desc()).limit(5)
        ).all(),
        session_en_cours=session_en_cours,
        totaux_en_cours=totaux_session(session_en_cours) if session_en_cours else None,
        en_attente=en_attente, a_verifier=a_verifier,
    )


@admin_bp.route("/produits")
@connexion_requise("ADMIN")
def produits():
    liste = db.session.scalars(select(Produit).order_by(Produit.categorie, Produit.nom)).all()
    groupes = defaultdict(list)
    for produit in liste:
        groupes[produit.categorie or "Sans catégorie"].append(produit)
    return render_template(
        "admin/produits.html", produits=liste, groupes=sorted(groupes.items()),
        categories=sorted({p.categorie for p in liste if p.categorie}),
        sans_prix_achat=sum(1 for p in liste if p.actif and p.prix_achat is None),
        valeur_stock=sum((p.quantite_en_stock * p.prix_actuel for p in liste), Decimal("0")),
        seuil_stock_bas=SEUIL_STOCK_BAS,
        ajustements=db.session.scalars(select(AjustementStock).order_by(AjustementStock.date_heure.desc())
                                       .limit(20)).all(),
    )


@admin_bp.route("/equipe")
@connexion_requise("ADMIN")
def equipe():
    aujourd_hui = datetime.now(timezone.utc).date()
    debut, fin = jour_utc(aujourd_hui - timedelta(days=29)), jour_utc(aujourd_hui + timedelta(days=1))
    perf = {f["personne"].id_personnel: f for f in stats_mod.performance_equipe(debut, fin)}
    perf_caissiers = {f["personne"].id_personnel: f for f in stats_mod.performance_caissiers(debut, fin)}
    return render_template(
        "admin/equipe.html",
        caissiers=db.session.scalars(select(Personnel).where(Personnel.role == "CAISSIER")
                                     .order_by(Personnel.actif.desc(), Personnel.nom)).all(),
        serveuses=db.session.scalars(select(Personnel).where(Personnel.role == "SERVEUR")
                                     .order_by(Personnel.actif.desc(), Personnel.nom)).all(),
        perf=perf, perf_caissiers=perf_caissiers,
    )


@admin_bp.route("/equipe/<int:personnel_id>")
@connexion_requise("ADMIN")
def fiche_personnel(personnel_id):
    personne = db.session.get(Personnel, personnel_id)
    if personne is None or personne.role == "ADMIN":
        flash("Membre de l’équipe introuvable.", "erreur")
        return redirect(url_for("admin.equipe"))
    du, au, debut, fin = periode_demandee(defaut_jours=30)
    perf = next((f for f in stats_mod.performance_equipe(debut, fin)
                 if f["personne"].id_personnel == personnel_id), None)
    caissier = next((f for f in stats_mod.performance_caissiers(debut, fin)
                     if f["personne"].id_personnel == personnel_id), None)
    tickets = db.session.scalars(select(Commande).where(
        Commande.serveuse_id == personnel_id, Commande.heure_commande >= debut, Commande.heure_commande < fin)
        .order_by(Commande.heure_commande.desc()).limit(40)).all()
    par_jour = defaultdict(lambda: Decimal("0"))
    for commande in tickets:
        if commande.statut_paiement == "PAYEE":
            par_jour[commande.heure_commande.date()] += total_commande(commande)
    jours = []
    nb = (au - du).days + 1
    for decalage in range(max(nb - 14, 0), nb):
        d = du + timedelta(days=decalage)
        jours.append({"libelle": JOURS[d.weekday()], "date": d.strftime("%d/%m"), "montant": par_jour[d]})
    maximum = max((j["montant"] for j in jours), default=Decimal("0")) or Decimal("1")
    for j in jours:
        j["hauteur"] = int(j["montant"] * 100 / maximum)
    return render_template("admin/fiche.html", personne=personne, perf=perf, caissier=caissier,
                           tickets=[(t, total_commande(t)) for t in tickets], jours=jours, du=du, au=au, raccourcis=raccourcis_periode())


@admin_bp.route("/equipe/<int:personnel_id>/nom", methods=["POST"])
@connexion_requise("ADMIN")
def renommer_personnel(personnel_id):
    personne = db.session.get(Personnel, personnel_id)
    nom = nom_valide(request.form.get("nom", ""))
    if personne is None or personne.role == "ADMIN":
        flash("Membre de l’équipe introuvable.", "erreur")
    elif not nom:
        flash("Indiquez un nom valide.", "erreur")
    else:
        ancien = personne.nom
        try:
            personne.nom = nom
            journaliser("Nom modifié", f"{ancien} → {nom}")
            db.session.commit()
            message = f"{ancien} s’appelle maintenant {nom}."
            if personne.role == "CAISSIER":
                message += " Il se connecte désormais avec ce nom."
            flash(message, "succes")
        except IntegrityError:
            db.session.rollback()
            flash("Ce nom est déjà utilisé.", "erreur")
    return retour("admin.equipe")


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
    return retour("admin.equipe")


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
    return retour("admin.equipe")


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
    return retour("admin.equipe")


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
    return retour("admin.equipe")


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
    return retour("admin.equipe")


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
    return retour("admin.produits")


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
    return retour("admin.produits")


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
    raccourcis = raccourcis_periode()
    return render_template(
        "admin/rapports.html", du=du, au=au, analyse=analyse, encaisse=encaisse,
        produits=produits, categories=categories, max_produit=max_produit, max_categorie=max_categorie,
        caissiers=sorted(analyse["caissiers"].items(), key=lambda item: -item[1]["montant"]),
        jours=sorted(analyse["jours"].items()), sessions=sessions, totaux=totaux,
        depenses=depenses, total_depenses=total_depenses, pertes=pertes, valeur_pertes=valeur_pertes,
        resultat_net=analyse["benefice"] - total_depenses - valeur_pertes, raccourcis=raccourcis,
        comparaison=stats_mod.comparaison(debut, fin),
        serveuses=stats_mod.performance_equipe(debut, fin),
        perf_caissiers=stats_mod.performance_caissiers(debut, fin),
        temps=stats_mod.repartition_temps(debut, fin),
        paiements=stats_mod.moyens_paiement(debut, fin),
        stock=stats_mod.sante_stock(debut, fin),
        depenses_motif=stats_mod.depenses_par_motif(debut, fin),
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


# --------------------------------------------------------------------------
# Corrections de l'administrateur


@admin_bp.route("/produits/<int:produit_id>/stock", methods=["POST"])
@connexion_requise("ADMIN")
def ajuster_stock(produit_id):
    """Fixe le stock compté lors d'un inventaire, avec un motif, et garde l'historique."""
    produit = db.session.get(Produit, produit_id)
    motif = (request.form.get("motif") or "").strip()[:120]
    try:
        quantite = int(request.form.get("quantite", ""))
    except ValueError:
        quantite = -1
    if produit is None:
        flash("Produit introuvable.", "erreur")
    elif quantite < 0 or quantite > 100_000 or not motif:
        flash("Indiquez la quantité comptée (0 ou plus) et le motif de la correction.", "erreur")
    elif quantite == produit.quantite_en_stock:
        flash(f"Le stock de {produit.nom} est déjà de {quantite}.", "info")
    else:
        avant = produit.quantite_en_stock
        produit.quantite_en_stock = quantite
        db.session.add(AjustementStock(produit_id=produit.id_produit, personnel_id=g.personnel.id_personnel,
                                       quantite_avant=avant, quantite_apres=quantite, motif=motif))
        journaliser("Stock corrigé", f"{produit.nom} : {avant} → {quantite} ({motif})")
        db.session.commit()
        flash(f"Stock de {produit.nom} corrigé : {avant} → {quantite}.", "succes")
    return retour("admin.produits")


@admin_bp.route("/activite")
@connexion_requise("ADMIN")
def activite():
    du, au, debut, fin = periode_demandee(defaut_jours=1)
    statut = request.args.get("statut", "")
    try:
        serveuse_id = int(request.args.get("serveuse", "") or 0)
    except ValueError:
        serveuse_id = 0
    requete = select(Commande).where(Commande.heure_commande >= debut, Commande.heure_commande < fin)
    if statut in {"EN_ATTENTE", "PAYEE", "ANNULEE"}:
        requete = requete.where(Commande.statut_paiement == statut)
    if serveuse_id:
        requete = requete.where(Commande.serveuse_id == serveuse_id)
    tickets = db.session.scalars(requete.order_by(Commande.heure_commande.desc()).limit(300)).all()
    operations = db.session.scalars(select(OperationHorsLigne).where(OperationHorsLigne.statut != "OK")
                                    .order_by(OperationHorsLigne.verifiee_le.is_not(None),
                                              OperationHorsLigne.recue_le.desc()).limit(50)).all()
    return render_template(
        "admin/activite.html", du=du, au=au, raccourcis=raccourcis_periode(), statut=statut,
        serveuse_id=serveuse_id, tickets=[(t, total_commande(t)) for t in tickets],
        total_tickets=sum((total_commande(t) for t in tickets if t.statut_paiement == "PAYEE"), Decimal("0")),
        equipe=db.session.scalars(select(Personnel).where(Personnel.role != "ADMIN")
                                  .order_by(Personnel.actif.desc(), Personnel.nom)).all(),
        depenses=db.session.scalars(select(Depense).where(Depense.date_heure >= debut, Depense.date_heure < fin)
                                    .order_by(Depense.date_heure.desc())).all(),
        pertes=db.session.scalars(select(Perte).where(Perte.date_heure >= debut, Perte.date_heure < fin)
                                  .order_by(Perte.date_heure.desc())).all(),
        operations=operations,
        journal=db.session.scalars(select(JournalAdmin).order_by(JournalAdmin.date_heure.desc()).limit(30)).all(),
    )


@admin_bp.route("/tickets/<int:commande_id>/annuler", methods=["POST"])
@connexion_requise("ADMIN")
def annuler_ticket(commande_id):
    commande = db.session.get(Commande, commande_id)
    motif = (request.form.get("motif") or "").strip()[:200]
    if commande is None or commande.statut_paiement != "EN_ATTENTE":
        flash("Seul un ticket en attente peut être annulé : un ticket encaissé fausserait la caisse comptée.",
              "erreur")
    else:
        commande.statut_paiement = "ANNULEE"
        journaliser("Ticket annulé", f"N° {commande.numero_ticket} ({int(total_commande(commande))} F)"
                    + (f" : {motif}" if motif else ""))
        db.session.commit()
        flash(f"Ticket n° {commande.numero_ticket:03d} annulé.", "info")
    return retour("admin.activite")


@admin_bp.route("/tickets/<int:commande_id>/serveuse", methods=["POST"])
@connexion_requise("ADMIN")
def changer_serveuse(commande_id):
    """Réattribue un ticket à la bonne serveuse (erreur de saisie) pour des statistiques justes."""
    commande = db.session.get(Commande, commande_id)
    try:
        serveuse = db.session.get(Personnel, int(request.form.get("serveuse_id", "")))
    except ValueError:
        serveuse = None
    if commande is None or serveuse is None or serveuse.role == "ADMIN":
        flash("Ticket ou serveuse introuvable.", "erreur")
    elif serveuse.id_personnel != commande.serveuse_id:
        ancienne = commande.serveuse.nom
        commande.serveuse_id = serveuse.id_personnel
        journaliser("Ticket réattribué", f"N° {commande.numero_ticket} : {ancienne} → {serveuse.nom}")
        db.session.commit()
        flash(f"Ticket n° {commande.numero_ticket:03d} attribué à {serveuse.nom}.", "succes")
    return retour("admin.activite")


@admin_bp.route("/depenses/<int:depense_id>", methods=["POST"])
@connexion_requise("ADMIN")
def modifier_depense(depense_id):
    depense = db.session.get(Depense, depense_id)
    motif = (request.form.get("motif") or "").strip()[:120]
    montant = montant_saisi("montant", "")
    if depense is None:
        flash("Dépense introuvable.", "erreur")
    elif not motif or montant is None or montant <= 0:
        flash("Indiquez un motif et un montant positif.", "erreur")
    else:
        avant = f"{depense.motif} {int(depense.montant)} F"
        depense.motif, depense.montant = motif, montant
        journaliser("Dépense corrigée", f"{avant} → {motif} {int(montant)} F")
        db.session.commit()
        flash("Dépense corrigée. Le bilan de la session est recalculé.", "succes")
    return retour("admin.activite")


@admin_bp.route("/depenses/<int:depense_id>/supprimer", methods=["POST"])
@connexion_requise("ADMIN")
def supprimer_depense(depense_id):
    depense = db.session.get(Depense, depense_id)
    if depense is None:
        flash("Dépense introuvable.", "erreur")
    else:
        journaliser("Dépense supprimée", f"{depense.motif} {int(depense.montant)} F ({depense.auteur.nom})")
        db.session.delete(depense)
        db.session.commit()
        flash("Dépense supprimée. Le bilan de la session est recalculé.", "info")
    return retour("admin.activite")


@admin_bp.route("/pertes/<int:perte_id>/supprimer", methods=["POST"])
@connexion_requise("ADMIN")
def supprimer_perte(perte_id):
    """Annule une perte déclarée par erreur : les bouteilles reviennent dans le stock."""
    perte = db.session.get(Perte, perte_id)
    if perte is None:
        flash("Perte introuvable.", "erreur")
    else:
        perte.produit.quantite_en_stock += perte.quantite
        journaliser("Perte annulée", f"{perte.quantite} {perte.produit.nom} ({perte.motif}) remis en stock")
        db.session.delete(perte)
        db.session.commit()
        flash("Perte annulée : le stock est rétabli.", "info")
    return retour("admin.activite")


@admin_bp.route("/hors-ligne/<int:operation_id>/verifiee", methods=["POST"])
@connexion_requise("ADMIN")
def marquer_verifiee(operation_id):
    operation = db.session.get(OperationHorsLigne, operation_id)
    if operation is None:
        flash("Opération introuvable.", "erreur")
    else:
        operation.verifiee_le = datetime.now(timezone.utc)
        operation.verifiee_par_id = g.personnel.id_personnel
        db.session.commit()
        flash("Marquée comme vérifiée.", "succes")
    return retour("admin.activite", "hors-ligne")


# --------------------------------------------------------------------------
# Compte de l'administrateur


@admin_bp.route("/compte")
@connexion_requise("ADMIN")
def compte():
    return render_template("admin/compte.html")


@admin_bp.route("/compte/nom", methods=["POST"])
@connexion_requise("ADMIN")
def changer_mon_nom():
    nom = nom_valide(request.form.get("nom", ""))
    if not nom:
        flash("Indiquez un nom valide.", "erreur")
    elif nom != g.personnel.nom:
        ancien = g.personnel.nom
        try:
            g.personnel.nom = nom
            journaliser("Nom de l’administrateur modifié", f"{ancien} → {nom}")
            db.session.commit()
            flash(f"Votre nom est maintenant {nom}. Utilisez-le pour vous connecter.", "succes")
        except IntegrityError:
            db.session.rollback()
            flash("Ce nom est déjà utilisé par un autre compte.", "erreur")
    return redirect(url_for("admin.compte"))


@admin_bp.route("/compte/mot-de-passe", methods=["POST"])
@connexion_requise("ADMIN")
def changer_mon_mot_de_passe():
    actuel = request.form.get("actuel", "")
    nouveau = request.form.get("nouveau", "")
    confirmation = request.form.get("confirmation", "")
    if not check_password_hash(g.personnel.mot_de_passe_hash or "", actuel):
        flash("Le mot de passe actuel est incorrect.", "erreur")
    elif len(nouveau) < 8:
        flash("Le nouveau mot de passe doit contenir au moins 8 caractères.", "erreur")
    elif nouveau != confirmation:
        flash("Les deux nouveaux mots de passe ne correspondent pas.", "erreur")
    else:
        g.personnel.mot_de_passe_hash = generate_password_hash(nouveau)
        journaliser("Mot de passe de l’administrateur modifié", g.personnel.nom)
        db.session.commit()
        flash("Mot de passe modifié.", "succes")
    return redirect(url_for("admin.compte"))
