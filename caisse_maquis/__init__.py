import os

from dotenv import load_dotenv
from flask import Flask

from .extensions import db, migrate


def create_app(test_config=None):
    load_dotenv()
    app = Flask(__name__, instance_relative_config=True)

    database_url = os.environ.get("DATABASE_URL", "sqlite:///caisse_maquis.db")
    if database_url.startswith("postgresql://"):
        database_url = database_url.replace("postgresql://", "postgresql+psycopg://", 1)

    app.config.from_mapping(
        SECRET_KEY=os.environ.get("SECRET_KEY", "changez-cette-cle-avant-la-production"),
        SQLALCHEMY_DATABASE_URI=database_url,
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
    )
    if test_config:
        app.config.update(test_config)

    db.init_app(app)
    migrate.init_app(app, db)

    @app.template_filter("fcfa")
    def format_fcfa(montant):
        return f"{int(montant or 0):,}".replace(",", " ") + " F"

    from . import models  # noqa: F401 -- enregistre les modèles pour les migrations
    from .routes.auth import auth_bp
    from .routes.admin import admin_bp
    from .routes.caisse import caisse_bp

    app.register_blueprint(auth_bp)
    app.register_blueprint(admin_bp)
    app.register_blueprint(caisse_bp)
    return app
