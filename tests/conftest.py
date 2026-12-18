import pytest

from caisse_maquis import create_app
from caisse_maquis.extensions import db as _db


VARIABLES_A_NEUTRALISER = ("RENDER", "VERCEL", "APP_ENV", "CODE_INSTALLATION", "SECRET_KEY")


@pytest.fixture
def environnement_propre(monkeypatch):
    for nom in VARIABLES_A_NEUTRALISER:
        monkeypatch.delenv(nom, raising=False)
    monkeypatch.setenv("DATABASE_URL", "sqlite://")
    return monkeypatch


@pytest.fixture
def app(environnement_propre):
    application = create_app({
        "TESTING": True,
        "SECRET_KEY": "cle-de-test",
        "CSRF_ACTIF": False,
        "CODE_INSTALLATION": "",
        "SQLALCHEMY_DATABASE_URI": "sqlite://",
    })
    with application.app_context():
        _db.create_all()
        yield application
        _db.session.remove()
        _db.drop_all()


@pytest.fixture
def client(app):
    return app.test_client()
