from datetime import datetime, timezone

from sqlalchemy import CheckConstraint, Index, UniqueConstraint, func

from .extensions import db


def maintenant_utc():
    return datetime.now(timezone.utc)


class Personnel(db.Model):
    __tablename__ = "personnel"

    id_personnel = db.Column(db.Integer, primary_key=True)
    nom = db.Column(db.String(100), nullable=False)
    role = db.Column(db.String(20), nullable=False)
    mot_de_passe_hash = db.Column(db.String(255), nullable=True)
    actif = db.Column(db.Boolean, nullable=False, default=True)
    cree_le = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)

    __table_args__ = (
        CheckConstraint("role IN ('ADMIN', 'CAISSIER', 'SERVEUR')", name="ck_personnel_role"),
        CheckConstraint(
            "role = 'SERVEUR' OR mot_de_passe_hash IS NOT NULL",
            name="ck_personnel_compte_operateur",
        ),
        Index("uq_personnel_nom_insensible", func.lower(nom), unique=True),
    )


class SessionCaisse(db.Model):
    __tablename__ = "session_caisse"

    id_session = db.Column(db.Integer, primary_key=True)
    personnel_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    type_session = db.Column(db.String(10), nullable=False)
    debut = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)
    fin = db.Column(db.DateTime(timezone=True), nullable=True)
    montant_initial_cash = db.Column(db.Numeric(12, 0), nullable=False)
    montant_initial_om = db.Column(db.Numeric(12, 0), nullable=False)
    montant_final_cash = db.Column(db.Numeric(12, 0), nullable=True)
    montant_final_om = db.Column(db.Numeric(12, 0), nullable=True)
    statut = db.Column(db.String(20), nullable=False, default="OUVERTE")

    caissier = db.relationship("Personnel", foreign_keys=[personnel_id])

    __table_args__ = (
        CheckConstraint("type_session IN ('JOUR', 'NUIT')", name="ck_session_type"),
        CheckConstraint("statut IN ('OUVERTE', 'FERMEE')", name="ck_session_statut"),
        CheckConstraint("montant_initial_cash >= 0", name="ck_session_initial_cash"),
        CheckConstraint("montant_initial_om >= 0", name="ck_session_initial_om"),
        CheckConstraint("fin IS NULL OR fin > debut", name="ck_session_dates"),
        CheckConstraint(
            "(statut = 'OUVERTE' AND fin IS NULL AND montant_final_cash IS NULL "
            "AND montant_final_om IS NULL) OR "
            "(statut = 'FERMEE' AND fin IS NOT NULL AND montant_final_cash IS NOT NULL "
            "AND montant_final_om IS NOT NULL)",
            name="ck_session_coherence_fermeture",
        ),
    )


class Produit(db.Model):
    __tablename__ = "produit"

    id_produit = db.Column(db.Integer, primary_key=True)
    nom = db.Column(db.String(100), nullable=False)
    quantite_en_stock = db.Column(db.Integer, nullable=False, default=0)
    prix_actuel = db.Column(db.Numeric(12, 0), nullable=False)
    prix_achat = db.Column(db.Numeric(12, 0), nullable=True)
    categorie = db.Column(db.String(50), nullable=True)
    actif = db.Column(db.Boolean, nullable=False, default=True)

    __table_args__ = (
        CheckConstraint("prix_actuel >= 0", name="ck_produit_prix"),
        CheckConstraint("prix_achat IS NULL OR prix_achat >= 0", name="ck_produit_prix_achat"),
        CheckConstraint("quantite_en_stock >= 0", name="ck_produit_stock"),
        Index("uq_produit_nom_insensible", func.lower(nom), unique=True),
    )


class Reapprovisionnement(db.Model):
    __tablename__ = "reapprovisionnement"

    id_reapprovisionnement = db.Column(db.Integer, primary_key=True)
    produit_id = db.Column(db.Integer, db.ForeignKey("produit.id_produit"), nullable=False)
    personnel_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    quantite_ajoutee = db.Column(db.Integer, nullable=False)
    date_heure = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)

    produit = db.relationship("Produit")
    receptionne_par = db.relationship("Personnel")

    __table_args__ = (CheckConstraint("quantite_ajoutee > 0", name="ck_reappro_quantite"),)


class Presence(db.Model):
    __tablename__ = "presence"

    id_presence = db.Column(db.Integer, primary_key=True)
    personnel_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    session_id = db.Column(db.Integer, db.ForeignKey("session_caisse.id_session"), nullable=False)
    heure_arrivee = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)
    heure_depart = db.Column(db.DateTime(timezone=True), nullable=True)

    serveuse = db.relationship("Personnel")
    session_caisse = db.relationship("SessionCaisse")

    __table_args__ = (
        CheckConstraint("heure_depart IS NULL OR heure_depart > heure_arrivee", name="ck_presence_dates"),
        UniqueConstraint("personnel_id", "session_id", name="uq_presence_personnel_session"),
    )


class Commande(db.Model):
    __tablename__ = "commande"

    id_commande = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("session_caisse.id_session"), nullable=False)
    serveuse_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    annee_iso = db.Column(db.Integer, nullable=False)
    semaine_iso = db.Column(db.Integer, nullable=False)
    numero_ticket = db.Column(db.Integer, nullable=False)
    heure_commande = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)
    statut_paiement = db.Column(db.String(20), nullable=False, default="EN_ATTENTE")
    libelle = db.Column(db.String(50), nullable=True)

    session_caisse = db.relationship("SessionCaisse")
    serveuse = db.relationship("Personnel")

    __table_args__ = (
        CheckConstraint("statut_paiement IN ('EN_ATTENTE', 'PAYEE', 'ANNULEE')", name="ck_commande_statut"),
        CheckConstraint("semaine_iso BETWEEN 1 AND 53", name="ck_commande_semaine"),
        CheckConstraint("numero_ticket > 0", name="ck_commande_numero"),
        UniqueConstraint("numero_ticket", "annee_iso", "semaine_iso", name="uq_ticket_semaine_iso"),
    )


class LigneCommande(db.Model):
    __tablename__ = "ligne_commande"

    id_ligne_commande = db.Column(db.Integer, primary_key=True)
    commande_id = db.Column(db.Integer, db.ForeignKey("commande.id_commande"), nullable=False)
    produit_id = db.Column(db.Integer, db.ForeignKey("produit.id_produit"), nullable=False)
    quantite = db.Column(db.Integer, nullable=False)
    prix_unitaire = db.Column(db.Numeric(12, 0), nullable=False)
    prix_achat_unitaire = db.Column(db.Numeric(12, 0), nullable=True)

    commande = db.relationship("Commande", backref="lignes")
    produit = db.relationship("Produit")

    __table_args__ = (
        CheckConstraint("quantite > 0", name="ck_ligne_quantite"),
        CheckConstraint("prix_unitaire >= 0", name="ck_ligne_prix"),
    )


class Paiement(db.Model):
    __tablename__ = "paiement"

    id_paiement = db.Column(db.Integer, primary_key=True)
    commande_id = db.Column(db.Integer, db.ForeignKey("commande.id_commande"), nullable=False)
    mode_paiement = db.Column(db.String(20), nullable=False)
    montant = db.Column(db.Numeric(12, 0), nullable=False)
    heure_paiement = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)

    commande = db.relationship("Commande", backref="paiements")

    __table_args__ = (
        CheckConstraint("mode_paiement IN ('CASH', 'MOBILE_MONEY')", name="ck_paiement_mode"),
        CheckConstraint("montant > 0", name="ck_paiement_montant"),
    )


class Avoir(db.Model):
    __tablename__ = "avoir"

    id_avoir = db.Column(db.Integer, primary_key=True)
    commande_id = db.Column(db.Integer, db.ForeignKey("commande.id_commande"), nullable=False)
    session_recuperation_id = db.Column(
        db.Integer, db.ForeignKey("session_caisse.id_session"), nullable=True
    )
    montant = db.Column(db.Numeric(12, 0), nullable=False)
    statut = db.Column(db.String(20), nullable=False, default="EN_ATTENTE")
    date_creation = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)
    date_recuperation = db.Column(db.DateTime(timezone=True), nullable=True)

    commande = db.relationship("Commande")
    session_recuperation = db.relationship("SessionCaisse")

    __table_args__ = (
        CheckConstraint("montant > 0 AND montant <= 500", name="ck_avoir_plafond"),
        CheckConstraint("statut IN ('EN_ATTENTE', 'RECUPERE')", name="ck_avoir_statut"),
        CheckConstraint(
            "(statut = 'EN_ATTENTE' AND date_recuperation IS NULL AND session_recuperation_id IS NULL) "
            "OR (statut = 'RECUPERE' AND date_recuperation IS NOT NULL "
            "AND session_recuperation_id IS NOT NULL)",
            name="ck_avoir_recuperation",
        ),
    )


class Passation(db.Model):
    __tablename__ = "passation"

    id_passation = db.Column(db.Integer, primary_key=True)
    session_sortante_id = db.Column(db.Integer, db.ForeignKey("session_caisse.id_session"), nullable=False)
    session_entrante_id = db.Column(db.Integer, db.ForeignKey("session_caisse.id_session"), nullable=False)
    personnel_sortant_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    personnel_entrant_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    date_heure = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)
    statut = db.Column(db.String(20), nullable=False)
    observations = db.Column(db.Text, nullable=True)

    session_sortante = db.relationship("SessionCaisse", foreign_keys=[session_sortante_id])
    session_entrante = db.relationship("SessionCaisse", foreign_keys=[session_entrante_id])
    personnel_sortant = db.relationship("Personnel", foreign_keys=[personnel_sortant_id])
    personnel_entrant = db.relationship("Personnel", foreign_keys=[personnel_entrant_id])

    __table_args__ = (
        CheckConstraint("statut IN ('VALIDEE', 'AVEC_ECART')", name="ck_passation_statut"),
        CheckConstraint("session_sortante_id <> session_entrante_id", name="ck_passation_sessions"),
        UniqueConstraint("session_sortante_id", "session_entrante_id", name="uq_passation_sessions"),
    )


class CaissePassation(db.Model):
    __tablename__ = "caisse_passation"

    id_caisse_passation = db.Column(db.Integer, primary_key=True)
    passation_id = db.Column(db.Integer, db.ForeignKey("passation.id_passation"), nullable=False)
    mode_paiement = db.Column(db.String(20), nullable=False)
    montant_declare = db.Column(db.Numeric(12, 0), nullable=False)
    montant_verifie = db.Column(db.Numeric(12, 0), nullable=False)

    passation = db.relationship("Passation", backref="caisses")

    __table_args__ = (
        CheckConstraint("mode_paiement IN ('CASH', 'MOBILE_MONEY')", name="ck_caisse_passation_mode"),
        CheckConstraint("montant_declare >= 0", name="ck_caisse_passation_declare"),
        CheckConstraint("montant_verifie >= 0", name="ck_caisse_passation_verifie"),
        UniqueConstraint("passation_id", "mode_paiement", name="uq_caisse_passation_mode"),
    )


class StockPassation(db.Model):
    __tablename__ = "stock_passation"

    id_stock_passation = db.Column(db.Integer, primary_key=True)
    passation_id = db.Column(db.Integer, db.ForeignKey("passation.id_passation"), nullable=False)
    produit_id = db.Column(db.Integer, db.ForeignKey("produit.id_produit"), nullable=False)
    quantite_declaree = db.Column(db.Integer, nullable=False)
    quantite_verifiee = db.Column(db.Integer, nullable=False)

    passation = db.relationship("Passation", backref="stocks")
    produit = db.relationship("Produit")

    __table_args__ = (
        CheckConstraint("quantite_declaree >= 0", name="ck_stock_passation_declare"),
        CheckConstraint("quantite_verifiee >= 0", name="ck_stock_passation_verifie"),
        UniqueConstraint("passation_id", "produit_id", name="uq_stock_passation_produit"),
    )


class Depense(db.Model):
    """Sortie de cash pendant une session (glace, charbon, transport…)."""
    __tablename__ = "depense"

    id_depense = db.Column(db.Integer, primary_key=True)
    session_id = db.Column(db.Integer, db.ForeignKey("session_caisse.id_session"), nullable=False)
    personnel_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    motif = db.Column(db.String(120), nullable=False)
    montant = db.Column(db.Numeric(12, 0), nullable=False)
    date_heure = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)

    session_caisse = db.relationship("SessionCaisse")
    auteur = db.relationship("Personnel")

    __table_args__ = (CheckConstraint("montant > 0", name="ck_depense_montant"),)


class Perte(db.Model):
    """Sortie de stock hors vente (casse, péremption, offert…)."""
    __tablename__ = "perte"

    id_perte = db.Column(db.Integer, primary_key=True)
    produit_id = db.Column(db.Integer, db.ForeignKey("produit.id_produit"), nullable=False)
    personnel_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    session_id = db.Column(db.Integer, db.ForeignKey("session_caisse.id_session"), nullable=True)
    quantite = db.Column(db.Integer, nullable=False)
    motif = db.Column(db.String(120), nullable=False)
    date_heure = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)

    produit = db.relationship("Produit")
    declaree_par = db.relationship("Personnel")

    __table_args__ = (CheckConstraint("quantite > 0", name="ck_perte_quantite"),)


class OperationHorsLigne(db.Model):
    """Opération faite sans réseau sur un appareil, puis transmise au serveur.

    L'identifiant vient de l'appareil : si la même opération arrive deux fois
    (réseau qui coupe pendant l'envoi), elle n'est appliquée qu'une seule fois.
    """
    __tablename__ = "operation_hors_ligne"

    id_operation = db.Column(db.Integer, primary_key=True)
    uuid = db.Column(db.String(64), nullable=False, unique=True)
    type_operation = db.Column(db.String(20), nullable=False)
    personnel_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    session_id = db.Column(db.Integer, db.ForeignKey("session_caisse.id_session"), nullable=True)
    commande_id = db.Column(db.Integer, db.ForeignKey("commande.id_commande"), nullable=True)
    statut = db.Column(db.String(20), nullable=False)
    message = db.Column(db.String(500), nullable=True)
    faite_le = db.Column(db.DateTime(timezone=True), nullable=True)
    recue_le = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)
    verifiee_le = db.Column(db.DateTime(timezone=True), nullable=True)
    verifiee_par_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=True)

    auteur = db.relationship("Personnel", foreign_keys=[personnel_id])
    verifiee_par = db.relationship("Personnel", foreign_keys=[verifiee_par_id])
    commande = db.relationship("Commande")

    __table_args__ = (
        CheckConstraint("statut IN ('OK', 'CONFLIT', 'REFUSEE')", name="ck_operation_statut"),
        CheckConstraint("type_operation IN ('ticket', 'ajout', 'paiement', 'depense', 'cloture')",
                        name="ck_operation_type"),
    )


class AjustementStock(db.Model):
    """Correction du stock par l'administrateur après un comptage (inventaire)."""
    __tablename__ = "ajustement_stock"

    id_ajustement = db.Column(db.Integer, primary_key=True)
    produit_id = db.Column(db.Integer, db.ForeignKey("produit.id_produit"), nullable=False)
    personnel_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    quantite_avant = db.Column(db.Integer, nullable=False)
    quantite_apres = db.Column(db.Integer, nullable=False)
    motif = db.Column(db.String(120), nullable=False)
    date_heure = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)

    produit = db.relationship("Produit")
    auteur = db.relationship("Personnel")

    __table_args__ = (
        CheckConstraint("quantite_avant >= 0 AND quantite_apres >= 0", name="ck_ajustement_quantites"),
    )


class JournalAdmin(db.Model):
    """Trace des modifications faites par l'administrateur (qui, quoi, quand)."""
    __tablename__ = "journal_admin"

    id_journal = db.Column(db.Integer, primary_key=True)
    personnel_id = db.Column(db.Integer, db.ForeignKey("personnel.id_personnel"), nullable=False)
    action = db.Column(db.String(60), nullable=False)
    detail = db.Column(db.String(500), nullable=False)
    date_heure = db.Column(db.DateTime(timezone=True), nullable=False, default=maintenant_utc)

    auteur = db.relationship("Personnel")
