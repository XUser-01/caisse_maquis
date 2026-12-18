import secrets
from functools import wraps

from flask import Blueprint, current_app, flash, g, redirect, render_template, request, session, url_for
from werkzeug.security import check_password_hash, generate_password_hash

from ..extensions import db
from ..models import Personnel

auth_bp = Blueprint("auth", __name__)


def administrateur_existe():
    return db.session.scalar(db.select(Personnel.id_personnel).where(Personnel.role == "ADMIN")) is not None


ADRESSES_LOCALES = {"127.0.0.1", "::1", "localhost"}


def code_installation_requis():
    """Sans CODE_INSTALLATION, la création de l'administrateur n'est permise
    que depuis l'ordinateur lui-même (développement local). En ligne, il faut
    le code : sinon le premier visiteur deviendrait administrateur."""
    from .. import en_production
    return (
        bool(current_app.config.get("CODE_INSTALLATION"))
        or en_production()
        or request.remote_addr not in ADRESSES_LOCALES
    )


def code_installation_valide(code_saisi):
    attendu = current_app.config.get("CODE_INSTALLATION") or ""
    if not attendu:
        return not code_installation_requis()
    return secrets.compare_digest(attendu, code_saisi or "")


def connexion_requise(*roles):
    def decorateur(vue):
        @wraps(vue)
        def vue_protegee(*args, **kwargs):
            personnel_id = session.get("personnel_id")
            role = session.get("role")
            if not personnel_id or not role:
                flash("Connectez-vous pour continuer.", "erreur")
                return redirect(url_for("auth.connexion"))
            personnel = db.session.get(Personnel, personnel_id)
            if personnel is None or not personnel.actif or personnel.role != role:
                session.clear()
                flash("Votre accès n'est plus actif. Connectez-vous avec un compte autorisé.", "erreur")
                return redirect(url_for("auth.connexion"))
            if roles and role not in roles:
                flash("Vous n'avez pas accès à cette page.", "erreur")
                return redirect(url_for("auth.accueil"))
            g.personnel = personnel
            return vue(*args, **kwargs)

        return vue_protegee

    return decorateur


@auth_bp.route("/")
def accueil():
    if not administrateur_existe():
        return redirect(url_for("auth.setup"))
    personnel_id = session.get("personnel_id")
    if not personnel_id:
        return redirect(url_for("auth.connexion"))
    personnel = db.session.get(Personnel, personnel_id)
    if personnel is None or not personnel.actif or personnel.role != session.get("role"):
        session.clear()
        flash("Votre accès n'est plus actif. Connectez-vous avec un compte autorisé.", "erreur")
        return redirect(url_for("auth.connexion"))
    if session.get("role") == "ADMIN":
        return redirect(url_for("admin.index"))
    return redirect(url_for("caisse.index"))


@auth_bp.route("/setup", methods=["GET", "POST"])
def setup():
    if administrateur_existe():
        return redirect(url_for("auth.connexion"))

    if request.method == "POST":
        nom = request.form.get("nom", "").strip()
        mot_de_passe = request.form.get("mot_de_passe", "")
        confirmation = request.form.get("confirmation", "")

        code_saisi = request.form.get("code_installation", "").strip()
        if code_installation_requis() and not current_app.config.get("CODE_INSTALLATION"):
            flash("Installation verrouillée : définissez CODE_INSTALLATION dans les variables "
                  "d'environnement du serveur, puis rechargez la page.", "erreur")
        elif not code_installation_valide(code_saisi):
            flash("Code d'installation incorrect.", "erreur")
        elif not nom or not mot_de_passe or not confirmation:
            flash("Tous les champs sont obligatoires.", "erreur")
        elif len(nom) > 100:
            flash("Le nom ne doit pas dépasser 100 caractères.", "erreur")
        elif len(mot_de_passe) < 8:
            flash("Le mot de passe doit contenir au moins 8 caractères.", "erreur")
        elif mot_de_passe != confirmation:
            flash("Les deux mots de passe ne correspondent pas.", "erreur")
        else:
            admin = Personnel(
                nom=nom,
                role="ADMIN",
                mot_de_passe_hash=generate_password_hash(mot_de_passe),
            )
            db.session.add(admin)
            db.session.commit()
            flash("Administrateur créé. Vous pouvez maintenant vous connecter.", "succes")
            return redirect(url_for("auth.connexion"))

    return render_template("auth/setup.html", code_requis=code_installation_requis())


@auth_bp.route("/connexion", methods=["GET", "POST"])
def connexion():
    if not administrateur_existe():
        return redirect(url_for("auth.setup"))

    if request.method == "POST":
        nom = request.form.get("nom", "").strip()
        mot_de_passe = request.form.get("mot_de_passe", "")
        personnel = db.session.scalar(
            db.select(Personnel).where(db.func.lower(Personnel.nom) == nom.lower())
        )

        if (
            personnel is None
            or not personnel.actif
            or personnel.role not in {"ADMIN", "CAISSIER"}
            or not personnel.mot_de_passe_hash
            or not check_password_hash(personnel.mot_de_passe_hash, mot_de_passe)
        ):
            flash("Nom, mot de passe ou statut du compte incorrect.", "erreur")
        else:
            session.clear()
            session["personnel_id"] = personnel.id_personnel
            session["role"] = personnel.role
            # Session gardée même si l'application mobile est fermée (durée réglée
            # dans la configuration) : la file hors connexion reste valable.
            session.permanent = True
            flash(f"Bonjour {personnel.nom}, bon service !", "succes")
            return redirect(url_for("auth.accueil"))

    return render_template("auth/connexion.html")


@auth_bp.route("/deconnexion")
def deconnexion():
    session.clear()
    flash("Vous êtes déconnecté.", "info")
    return redirect(url_for("auth.connexion"))
