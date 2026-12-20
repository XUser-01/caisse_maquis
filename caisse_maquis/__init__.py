import os
import secrets
from datetime import datetime, timedelta, timezone

from dotenv import load_dotenv
from flask import Flask, flash, g, redirect, render_template, request, session, url_for

from .extensions import db, migrate


CLES_PAR_DEFAUT = {
    "",
    "changez-cette-cle-avant-la-production",
    "remplacez-cette-cle-par-une-longue-valeur-secrete",
}


def en_production():
    """Render définit RENDER, Vercel définit VERCEL ; APP_ENV=production marche partout ailleurs."""
    return (
        bool(os.environ.get("RENDER"))
        or bool(os.environ.get("VERCEL"))
        or os.environ.get("APP_ENV", "").lower() == "production"
    )


def options_moteur():
    """Réglages de connexion à la base.

    Sur Vercel, chaque requête peut tourner dans une instance différente qui
    s'endort ensuite : on n'y garde pas de réserve de connexions (NullPool) et
    on désactive les requêtes préparées de psycopg, incompatibles avec le
    « pooler » de Neon/Supabase en mode transaction.
    """
    options = {"pool_pre_ping": True}
    if os.environ.get("VERCEL"):
        from sqlalchemy.pool import NullPool
        options = {"poolclass": NullPool, "connect_args": {"prepare_threshold": None}}
    return options


def cle_secrete(test_config=None):
    if test_config and test_config.get("SECRET_KEY"):
        return test_config["SECRET_KEY"]
    cle = os.environ.get("SECRET_KEY", "").strip()
    if cle not in CLES_PAR_DEFAUT:
        return cle
    if en_production():
        raise RuntimeError(
            "SECRET_KEY manquante ou laissée à sa valeur d'exemple. "
            "Définissez une longue valeur aléatoire dans les variables d'environnement."
        )
    # En local seulement : clé aléatoire (les connexions sont perdues au redémarrage).
    print("[caisse_maquis] SECRET_KEY absente : clé temporaire utilisée (développement uniquement).")
    return secrets.token_hex(32)


def create_app(test_config=None):
    load_dotenv()
    app = Flask(__name__, instance_relative_config=True)

    database_url = os.environ.get("DATABASE_URL", "sqlite:///caisse_maquis.db")
    if database_url.startswith("postgres://"):
        database_url = database_url.replace("postgres://", "postgresql+psycopg://", 1)
    elif database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

    app.config.from_mapping(
        SECRET_KEY=cle_secrete(test_config),
        # Code demandé pour créer le premier administrateur (page /setup).
        CODE_INSTALLATION=os.environ.get("CODE_INSTALLATION", "").strip(),
        SQLALCHEMY_DATABASE_URI=database_url,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS=options_moteur() if database_url.startswith("postgresql") else {},
        CSRF_ACTIF=True,
        PERMANENT_SESSION_LIFETIME=timedelta(hours=16),
        MAQUIS_NOM=os.environ.get("MAQUIS_NOM", "VIGNERON"),
        MAQUIS_ADRESSE=os.environ.get("MAQUIS_ADRESSE", "Bobo-Dioulasso, Burkina Faso"),
        MAQUIS_TELEPHONE=os.environ.get("MAQUIS_TELEPHONE", ""),
        MAQUIS_MESSAGE=os.environ.get("MAQUIS_MESSAGE", "Merci de votre visite, à très bientôt\u00a0!"),
    )
    if test_config:
        app.config.update(test_config)

    db.init_app(app)
    migrate.init_app(app, db)

    # --- Protection CSRF légère (aucune dépendance supplémentaire) ---------
    def jeton_csrf():
        if "_csrf" not in session:
            session["_csrf"] = secrets.token_urlsafe(32)
        return session["_csrf"]

    @app.before_request
    def verifier_csrf():
        if not app.config["CSRF_ACTIF"] or request.method != "POST":
            return None
        attendu = session.get("_csrf")
        # Formulaires : champ caché _csrf. Envois du mode hors ligne : en-tête X-CSRF-Token.
        recu = request.form.get("_csrf") or request.headers.get("X-CSRF-Token", "")
        if not attendu or not secrets.compare_digest(attendu, recu):
            if request.path.startswith("/caisse/api/"):
                return {"erreur": "csrf", "message": "Session expirée : rechargez la page caisse."}, 403
            flash("Le formulaire a expiré. Merci de recommencer l’opération.", "erreur")
            return redirect(request.referrer or url_for("auth.accueil"))
        return None

    # --- Filtres et variables de template ----------------------------------
    @app.template_filter("fcfa")
    def format_fcfa(montant):
        return f"{int(montant or 0):,}".replace(",", " ") + " F"

    @app.template_filter("nombre")
    def format_nombre(valeur):
        return f"{int(valeur or 0):,}".replace(",", " ")

    @app.template_filter("heure")
    def format_heure(valeur, motif="%H:%M"):
        return valeur.strftime(motif) if valeur else "—"

    @app.context_processor
    def variables_globales():
        return {
            "csrf_token": jeton_csrf,
            "maquis": {
                "nom": app.config["MAQUIS_NOM"],
                "adresse": app.config["MAQUIS_ADRESSE"],
                "telephone": app.config["MAQUIS_TELEPHONE"],
                "message": app.config["MAQUIS_MESSAGE"],
            },
            "role_connecte": session.get("role"),
            "personnel_connecte": g.get("personnel"),
            "annee_courante": datetime.now(timezone.utc).year,
        }

    @app.errorhandler(404)
    def page_introuvable(_erreur):
        return render_template("erreur.html", code=404, titre="Page introuvable",
                               message="Cette page n’existe pas ou a été déplacée."), 404

    @app.errorhandler(500)
    def erreur_serveur(_erreur):
        db.session.rollback()
        return render_template("erreur.html", code=500, titre="Oups, un souci",
                               message="Une erreur inattendue est survenue. Réessayez ; si cela persiste, prévenez l’administrateur."), 500

    from . import models  # noqa: F401 -- enregistre les modèles pour les migrations
    from .routes.auth import auth_bp
    from .routes.admin import admin_bp
    from .routes.caisse import caisse_bp
    from .routes.pwa import pwa_bp
    from .routes.synchro import synchro_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(caisse_bp)
    app.register_blueprint(pwa_bp)
    app.register_blueprint(synchro_bp)
    return app
