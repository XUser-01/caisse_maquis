"""dépenses, pertes, catégories, prix d'achat, libellé de ticket

Revision ID: c7e3a91f2d40
Revises: b1d20c8b4fd1
Create Date: 2026-12-10 16:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'c7e3a91f2d40'
down_revision = 'b1d20c8b4fd1'
branch_labels = None
depends_on = None


def upgrade():
    # Ajouts de colonnes simples (pas de recréation de table : on conserve les index existants).
    op.add_column('produit', sa.Column('prix_achat', sa.Numeric(precision=12, scale=0), nullable=True))
    op.add_column('produit', sa.Column('categorie', sa.String(length=50), nullable=True))
    op.add_column('commande', sa.Column('libelle', sa.String(length=50), nullable=True))
    op.add_column('ligne_commande', sa.Column('prix_achat_unitaire', sa.Numeric(precision=12, scale=0), nullable=True))
    if op.get_bind().dialect.name != 'sqlite':
        op.create_check_constraint('ck_produit_prix_achat', 'produit', 'prix_achat IS NULL OR prix_achat >= 0')

    op.create_table('depense',
        sa.Column('id_depense', sa.Integer(), nullable=False),
        sa.Column('session_id', sa.Integer(), nullable=False),
        sa.Column('personnel_id', sa.Integer(), nullable=False),
        sa.Column('motif', sa.String(length=120), nullable=False),
        sa.Column('montant', sa.Numeric(precision=12, scale=0), nullable=False),
        sa.Column('date_heure', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('montant > 0', name='ck_depense_montant'),
        sa.ForeignKeyConstraint(['personnel_id'], ['personnel.id_personnel']),
        sa.ForeignKeyConstraint(['session_id'], ['session_caisse.id_session']),
        sa.PrimaryKeyConstraint('id_depense'),
    )
    op.create_table('perte',
        sa.Column('id_perte', sa.Integer(), nullable=False),
        sa.Column('produit_id', sa.Integer(), nullable=False),
        sa.Column('personnel_id', sa.Integer(), nullable=False),
        sa.Column('session_id', sa.Integer(), nullable=True),
        sa.Column('quantite', sa.Integer(), nullable=False),
        sa.Column('motif', sa.String(length=120), nullable=False),
        sa.Column('date_heure', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('quantite > 0', name='ck_perte_quantite'),
        sa.ForeignKeyConstraint(['personnel_id'], ['personnel.id_personnel']),
        sa.ForeignKeyConstraint(['produit_id'], ['produit.id_produit']),
        sa.ForeignKeyConstraint(['session_id'], ['session_caisse.id_session']),
        sa.PrimaryKeyConstraint('id_perte'),
    )


def downgrade():
    op.drop_table('perte')
    op.drop_table('depense')
    with op.batch_alter_table('ligne_commande') as batch:
        batch.drop_column('prix_achat_unitaire')
    with op.batch_alter_table('commande') as batch:
        batch.drop_column('libelle')
    if op.get_bind().dialect.name != 'sqlite':
        op.drop_constraint('ck_produit_prix_achat', 'produit', type_='check')
    with op.batch_alter_table('produit') as batch:
        batch.drop_column('categorie')
        batch.drop_column('prix_achat')
