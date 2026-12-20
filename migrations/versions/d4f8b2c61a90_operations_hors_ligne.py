"""opérations faites hors ligne puis synchronisées

Revision ID: d4f8b2c61a90
Revises: c7e3a91f2d40
Create Date: 2026-12-20 10:30:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'd4f8b2c61a90'
down_revision = 'c7e3a91f2d40'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('operation_hors_ligne',
        sa.Column('id_operation', sa.Integer(), nullable=False),
        sa.Column('uuid', sa.String(length=64), nullable=False),
        sa.Column('type_operation', sa.String(length=20), nullable=False),
        sa.Column('personnel_id', sa.Integer(), nullable=False),
        sa.Column('session_id', sa.Integer(), nullable=True),
        sa.Column('commande_id', sa.Integer(), nullable=True),
        sa.Column('statut', sa.String(length=20), nullable=False),
        sa.Column('message', sa.String(length=500), nullable=True),
        sa.Column('faite_le', sa.DateTime(timezone=True), nullable=True),
        sa.Column('recue_le', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint("statut IN ('OK', 'CONFLIT', 'REFUSEE')", name='ck_operation_statut'),
        sa.CheckConstraint("type_operation IN ('ticket', 'ajout', 'paiement', 'depense', 'cloture')",
                           name='ck_operation_type'),
        sa.ForeignKeyConstraint(['commande_id'], ['commande.id_commande']),
        sa.ForeignKeyConstraint(['personnel_id'], ['personnel.id_personnel']),
        sa.ForeignKeyConstraint(['session_id'], ['session_caisse.id_session']),
        sa.PrimaryKeyConstraint('id_operation'),
        sa.UniqueConstraint('uuid'),
    )
    if op.get_bind().dialect.name == 'postgresql':
        # Sur Supabase, l'API publique ne doit pas voir cette table.
        op.execute('ALTER TABLE operation_hors_ligne ENABLE ROW LEVEL SECURITY')


def downgrade():
    op.drop_table('operation_hors_ligne')
