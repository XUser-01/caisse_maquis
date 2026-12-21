"""Application installable (PWA) et fonctionnement hors connexion.

- /manifest.webmanifest : carte d'identité de l'application (nom, icônes, couleurs).
- /sw.js : « service worker », un petit programme que le navigateur garde en
  arrière-plan. Il met les pages et les fichiers en cache et, sans réseau,
  garde un envoi coupé par le réseau ; js/hors_ligne.js le transforme en
  opération synchronisée au retour du réseau (voir routes/synchro.py).
- /hors-ligne : page affichée quand une page n'a encore jamais été visitée.
"""
import hashlib
import json
import os

from flask import Blueprint, current_app, render_template, url_for

pwa_bp = Blueprint("pwa", __name__)

FICHIERS_HORS_LIGNE = (
    "css/style.css",
    "js/app.js",
    "js/caisse.js",
    "js/hors_ligne.js",
    "fonts/bricolage-grotesque-latin-wght-normal.woff2",
    "fonts/bricolage-grotesque-latin-ext-wght-normal.woff2",
    "fonts/instrument-sans-latin-wght-normal.woff2",
    "fonts/instrument-sans-latin-ext-wght-normal.woff2",
    "fonts/instrument-serif-latin-400-italic.woff2",
    "fonts/instrument-serif-latin-ext-400-italic.woff2",
    "icons/icon-192.png",
    "icons/icon-512.png",
    "icons/apple-touch-icon.png",
    "icons/favicon-32.png",
)


def version_statique():
    """Empreinte des fichiers statiques : change à chaque mise à jour du code,
    ce qui force le navigateur à renouveler son cache."""
    version = current_app.config.get("_VERSION_STATIQUE")
    if version:
        return version
    commit = os.environ.get("VERCEL_GIT_COMMIT_SHA") or os.environ.get("RENDER_GIT_COMMIT")
    if commit:
        # En ligne, les fichiers statiques sont servis à part : le commit suffit.
        current_app.config["_VERSION_STATIQUE"] = commit[:10]
        return commit[:10]
    empreinte = hashlib.sha1()
    for nom in FICHIERS_HORS_LIGNE + ("../routes/pwa.py", "../templates/pwa/sw.js"):
        chemin = os.path.join(current_app.static_folder, nom)
        if os.path.exists(chemin):
            with open(chemin, "rb") as fichier:
                empreinte.update(fichier.read())
    version = empreinte.hexdigest()[:10]
    if not current_app.debug:
        current_app.config["_VERSION_STATIQUE"] = version
    return version


@pwa_bp.route("/manifest.webmanifest")
def manifeste():
    nom = current_app.config["MAQUIS_NOM"]
    donnees = {
        "name": f"{nom} — Caisse maquis",
        "short_name": nom[:12],
        "description": "Caisse du maquis : ventes, tickets, stock et bilans, même sans réseau.",
        "lang": "fr",
        "start_url": url_for("auth.accueil") + "?source=app",
        "scope": "/",
        "display": "standalone",
        "orientation": "any",
        "background_color": "#0c0806",
        "theme_color": "#0c0806",
        "categories": ["business", "finance", "productivity"],
        "icons": [
            {"src": url_for("static", filename="icons/icon-192.png"), "sizes": "192x192", "type": "image/png"},
            {"src": url_for("static", filename="icons/icon-512.png"), "sizes": "512x512", "type": "image/png"},
            {"src": url_for("static", filename="icons/icon-maskable-512.png"), "sizes": "512x512",
             "type": "image/png", "purpose": "maskable"},
        ],
        "shortcuts": [
            {"name": "Caisse", "url": url_for("caisse.index"),
             "icons": [{"src": url_for("static", filename="icons/icon-192.png"), "sizes": "192x192"}]},
            {"name": "Stock", "url": url_for("caisse.reapprovisionnement"),
             "icons": [{"src": url_for("static", filename="icons/icon-192.png"), "sizes": "192x192"}]},
        ],
    }
    reponse = current_app.response_class(json.dumps(donnees, ensure_ascii=False),
                                         mimetype="application/manifest+json")
    reponse.headers["Cache-Control"] = "no-cache"
    return reponse


@pwa_bp.route("/sw.js")
def service_worker():
    contenu = render_template(
        "pwa/sw.js",
        version=version_statique(),
        fichiers=[url_for("static", filename=f) for f in FICHIERS_HORS_LIGNE],
        page_hors_ligne=url_for("pwa.hors_ligne"),
        exclus=[url_for("auth.connexion"), url_for("auth.setup"), url_for("auth.deconnexion")],
    )
    reponse = current_app.response_class(contenu, mimetype="application/javascript")
    reponse.headers["Cache-Control"] = "no-cache"
    reponse.headers["Service-Worker-Allowed"] = "/"
    return reponse


@pwa_bp.route("/hors-ligne")
def hors_ligne():
    return render_template("pwa/hors_ligne.html")
