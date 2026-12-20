"""Calculs des statistiques de l'administration (ventes, équipe, heures, stock).

Le trafic d'un maquis est faible : les calculs se font en Python sur les tickets
de la période, ce qui garde les requêtes simples et identiques sur SQLite et PostgreSQL.
"""
from collections import defaultdict
from datetime import datetime, timedelta, timezone
from decimal import Decimal

from sqlalchemy import select

from ..extensions import db
from ..models import Avoir, Commande, Depense, Paiement, Perte, Presence, Produit, SessionCaisse
from .caisse import cout_unitaire, total_commande, totaux_session

JOURS_SEMAINE = ["Lundi", "Mardi", "Mercredi", "Jeudi", "Vendredi", "Samedi", "Dimanche"]
ZERO = Decimal("0")


def en_utc(moment):
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def variation(actuel, precedent):
    """Évolution en % par rapport à la période précédente (None si rien à comparer)."""
    if not precedent:
        return None
    return int(round((Decimal(actuel) - Decimal(precedent)) * 100 / Decimal(precedent)))


def commandes_periode(debut, fin, statut="PAYEE"):
    return db.session.scalars(
        select(Commande).where(Commande.statut_paiement == statut,
                               Commande.heure_commande >= debut, Commande.heure_commande < fin)
        .order_by(Commande.heure_commande)
    ).all()


def resume_ventes(commandes):
    chiffre = cout = ZERO
    articles = 0
    for commande in commandes:
        chiffre += total_commande(commande)
        for ligne in commande.lignes:
            cout += ligne.quantite * cout_unitaire(ligne)
            articles += ligne.quantite
    tickets = len(commandes)
    return {
        "chiffre": chiffre, "cout": cout, "marge": chiffre - cout, "tickets": tickets, "articles": articles,
        "panier": (chiffre / tickets).quantize(Decimal("1")) if tickets else ZERO,
        "taux_marge": int(round((chiffre - cout) * 100 / chiffre)) if chiffre else 0,
    }


def charges(debut, fin):
    """Dépenses de caisse et valeur des pertes de stock (au prix d'achat) sur la période."""
    depenses = db.session.scalars(select(Depense).where(Depense.date_heure >= debut, Depense.date_heure < fin)).all()
    pertes = db.session.scalars(select(Perte).where(Perte.date_heure >= debut, Perte.date_heure < fin)).all()
    return (sum((d.montant for d in depenses), ZERO),
            sum((p.quantite * (p.produit.prix_achat or p.produit.prix_actuel) for p in pertes), ZERO))


def bilan(debut, fin):
    """Ventes, bénéfice brut (ventes − prix d'achat) et bénéfice net (− dépenses − pertes)."""
    resume = resume_ventes(commandes_periode(debut, fin))
    depenses, pertes = charges(debut, fin)
    resume.update(depenses=depenses, pertes=pertes, benefice_net=resume["marge"] - depenses - pertes)
    return resume


def comparaison(debut, fin):
    """Résumé de la période et de la période précédente de même durée."""
    duree = fin - debut
    actuel = bilan(debut, fin)
    precedent = bilan(debut - duree, debut)
    return {
        "actuel": actuel, "precedent": precedent,
        "evolution": {cle: variation(actuel[cle], precedent[cle])
                      for cle in ("chiffre", "tickets", "panier", "marge", "benefice_net")},
    }


def heures_pointees(serveuse_id, debut, fin):
    """Heures de présence pointées (sessions de nuit) dans la période."""
    total = timedelta()
    presences = db.session.scalars(select(Presence).where(
        Presence.personnel_id == serveuse_id, Presence.heure_arrivee >= debut, Presence.heure_arrivee < fin)).all()
    for presence in presences:
        depart = presence.heure_depart or presence.session_caisse.fin or datetime.now(timezone.utc)
        total += max(en_utc(depart) - en_utc(presence.heure_arrivee), timedelta())
    return round(total.total_seconds() / 3600, 1), len(presences)


def performance_equipe(debut, fin):
    """Performance par serveuse (celle qui a servi le ticket) sur la période."""
    payees = commandes_periode(debut, fin)
    annulees = commandes_periode(debut, fin, "ANNULEE")
    chiffre_total = sum((total_commande(c) for c in payees), ZERO)
    fiches = {}

    def fiche(personne):
        if personne.id_personnel not in fiches:
            fiches[personne.id_personnel] = {
                "personne": personne, "chiffre": ZERO, "marge": ZERO, "tickets": 0, "articles": 0,
                "annules": 0, "montant_annule": ZERO, "sessions": set(), "produits": defaultdict(int),
                "heures": defaultdict(lambda: ZERO),
            }
        return fiches[personne.id_personnel]

    for commande in payees:
        f = fiche(commande.serveuse)
        total = total_commande(commande)
        f["chiffre"] += total
        f["tickets"] += 1
        f["sessions"].add(commande.session_id)
        f["heures"][en_utc(commande.heure_commande).hour] += total
        for ligne in commande.lignes:
            f["articles"] += ligne.quantite
            f["marge"] += ligne.quantite * (ligne.prix_unitaire - cout_unitaire(ligne))
            f["produits"][ligne.produit.nom] += ligne.quantite
    for commande in annulees:
        f = fiche(commande.serveuse)
        f["annules"] += 1
        f["montant_annule"] += total_commande(commande)

    resultat = []
    for f in fiches.values():
        heures, presences = heures_pointees(f["personne"].id_personnel, debut, fin)
        meilleure_heure = max(f["heures"].items(), key=lambda item: item[1])[0] if f["heures"] else None
        top = sorted(f["produits"].items(), key=lambda item: -item[1])[:3]
        services = len(f["sessions"])
        resultat.append({
            "personne": f["personne"], "chiffre": f["chiffre"], "marge": f["marge"], "tickets": f["tickets"],
            "articles": f["articles"], "annules": f["annules"], "montant_annule": f["montant_annule"],
            "panier": (f["chiffre"] / f["tickets"]).quantize(Decimal("1")) if f["tickets"] else ZERO,
            "articles_ticket": round(f["articles"] / f["tickets"], 1) if f["tickets"] else 0,
            "part": int(round(f["chiffre"] * 100 / chiffre_total)) if chiffre_total else 0,
            "services": services,
            "par_service": (f["chiffre"] / services).quantize(Decimal("1")) if services else ZERO,
            "heures_pointees": heures, "presences": presences,
            "par_heure": (f["chiffre"] / Decimal(str(heures))).quantize(Decimal("1")) if heures else None,
            "meilleure_heure": meilleure_heure, "top_produits": top,
        })
    resultat.sort(key=lambda item: -item["chiffre"])
    for rang, item in enumerate(resultat, start=1):
        item["rang"] = rang
    return resultat


def performance_caissiers(debut, fin):
    """Sessions, ventes encaissées, écarts et dépenses par caissier."""
    sessions = db.session.scalars(select(SessionCaisse).where(
        SessionCaisse.debut >= debut, SessionCaisse.debut < fin)).all()
    fiches = {}
    for s in sessions:
        f = fiches.setdefault(s.personnel_id, {
            "personne": s.caissier, "sessions": 0, "encaisse": ZERO, "ecart": ZERO,
            "sessions_avec_ecart": 0, "depenses": ZERO, "pertes": 0, "duree": timedelta()})
        t = totaux_session(s)
        f["sessions"] += 1
        f["encaisse"] += t["cash_ventes"] + t["om_ventes"]
        f["depenses"] += t["depenses"]
        if t["ecart_cash"] is not None:
            ecart = t["ecart_cash"] + t["ecart_om"]
            f["ecart"] += ecart
            if ecart:
                f["sessions_avec_ecart"] += 1
        f["duree"] += (en_utc(s.fin) if s.fin else datetime.now(timezone.utc)) - en_utc(s.debut)
    pertes = db.session.scalars(select(Perte).where(Perte.date_heure >= debut, Perte.date_heure < fin)).all()
    for perte in pertes:
        if perte.personnel_id in fiches:
            fiches[perte.personnel_id]["pertes"] += perte.quantite
    resultat = sorted(fiches.values(), key=lambda f: -f["encaisse"])
    for f in resultat:
        f["heures"] = round(f["duree"].total_seconds() / 3600, 1)
    return resultat


def repartition_temps(debut, fin):
    """Chiffre d'affaires par heure de la journée et par jour de la semaine."""
    payees = commandes_periode(debut, fin)
    heures = [{"heure": h, "chiffre": ZERO, "tickets": 0} for h in range(24)]
    jours = [{"jour": JOURS_SEMAINE[j], "chiffre": ZERO, "tickets": 0, "dates": set()} for j in range(7)]
    for commande in payees:
        moment = en_utc(commande.heure_commande)
        total = total_commande(commande)
        heures[moment.hour]["chiffre"] += total
        heures[moment.hour]["tickets"] += 1
        jours[moment.weekday()]["chiffre"] += total
        jours[moment.weekday()]["tickets"] += 1
        jours[moment.weekday()]["dates"].add(moment.date())
    max_heure = max((h["chiffre"] for h in heures), default=ZERO) or Decimal("1")
    for h in heures:
        h["hauteur"] = int(h["chiffre"] * 100 / max_heure)
    max_jour = max((j["chiffre"] for j in jours), default=ZERO) or Decimal("1")
    for j in jours:
        j["moyenne"] = (j["chiffre"] / len(j["dates"])).quantize(Decimal("1")) if j["dates"] else ZERO
        j["largeur"] = int(j["chiffre"] * 100 / max_jour)
        j["nb_jours"] = len(j["dates"])
    actives = [h for h in heures if h["tickets"]]
    pointe = max(actives, key=lambda h: h["chiffre"]) if actives else None
    meilleur_jour = max(jours, key=lambda j: j["moyenne"]) if any(j["dates"] for j in jours) else None
    return {"heures": heures, "jours": jours, "pointe": pointe, "meilleur_jour": meilleur_jour}


def moyens_paiement(debut, fin):
    paiements = db.session.scalars(select(Paiement).join(Commande).where(
        Commande.statut_paiement == "PAYEE", Paiement.heure_paiement >= debut, Paiement.heure_paiement < fin)).all()
    cash = sum((p.montant for p in paiements if p.mode_paiement == "CASH"), ZERO)
    om = sum((p.montant for p in paiements if p.mode_paiement == "MOBILE_MONEY"), ZERO)
    avoirs = db.session.scalars(select(Avoir).where(Avoir.date_creation >= debut, Avoir.date_creation < fin)).all()
    total = cash + om
    return {
        "cash": cash, "om": om, "part_om": int(round(om * 100 / total)) if total else 0,
        "avoirs_crees": sum((a.montant for a in avoirs), ZERO),
        "avoirs_en_attente": sum((a.montant for a in avoirs if a.statut == "EN_ATTENTE"), ZERO),
    }


def sante_stock(debut, fin):
    """Produits qui dorment, jours de stock restants et valeur immobilisée."""
    nb_jours = max((fin - debut).days, 1)
    vendus = defaultdict(int)
    for commande in commandes_periode(debut, fin):
        for ligne in commande.lignes:
            vendus[ligne.produit_id] += ligne.quantite
    produits = db.session.scalars(select(Produit).where(Produit.actif.is_(True)).order_by(Produit.nom)).all()
    dormants, a_commander = [], []
    for produit in produits:
        par_jour = vendus[produit.id_produit] / nb_jours
        valeur = produit.quantite_en_stock * (produit.prix_achat or produit.prix_actuel)
        if produit.quantite_en_stock > 0 and not vendus[produit.id_produit]:
            dormants.append({"produit": produit, "valeur": valeur})
        elif par_jour > 0:
            jours_restants = produit.quantite_en_stock / par_jour
            if jours_restants < 3:
                a_commander.append({"produit": produit, "par_jour": round(par_jour, 1),
                                    "jours_restants": round(jours_restants, 1)})
    dormants.sort(key=lambda d: -d["valeur"])
    a_commander.sort(key=lambda d: d["jours_restants"])
    return {
        "dormants": dormants, "valeur_dormante": sum((d["valeur"] for d in dormants), ZERO),
        "a_commander": a_commander,
        "valeur_achat": sum((p.quantite_en_stock * (p.prix_achat or 0) for p in produits), ZERO),
        "valeur_vente": sum((p.quantite_en_stock * p.prix_actuel for p in produits), ZERO),
    }


def depenses_par_motif(debut, fin):
    depenses = db.session.scalars(select(Depense).where(Depense.date_heure >= debut, Depense.date_heure < fin)).all()
    par_motif = defaultdict(lambda: ZERO)
    for d in depenses:
        par_motif[d.motif] += d.montant
    return sorted(par_motif.items(), key=lambda item: -item[1])
