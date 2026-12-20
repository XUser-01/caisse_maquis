"""contrôle de l'administrateur : ajustements de stock, journal, vérification des opérations hors ligne

Revision ID: e5a1c3d7b902
Revises: d4f8b2c61a90
Create Date: 2026-12-20 11:00:00

"""
from alembic import op
import sqlalchemy as sa


revision = 'e5a1c3d7b902'
down_revision = 'd4f8b2c61a90'
branch_labels = None
depends_on = None


def upgrade():
    op.create_table('ajustement_stock',
        sa.Column('id_ajustement', sa.Integer(), nullable=False),
        sa.Column('produit_id', sa.Integer(), nullable=False),
        sa.Column('personnel_id', sa.Integer(), nullable=False),
        sa.Column('quantite_avant', sa.Integer(), nullable=False),
        sa.Column('quantite_apres', sa.Integer(), nullable=False),
        sa.Column('motif', sa.String(length=120), nullable=False),
        sa.Column('date_heure', sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint('quantite_avant >= 0 AND quantite_apres >= 0', name='ck_ajustement_quantites'),
        sa.ForeignKeyConstraint(['personnel_id'], ['personnel.id_personnel'], ),
        sa.ForeignKeyConstraint(['produit_id'], ['produit.id_produit'], ),
        sa.PrimaryKeyConstraint('id_ajustement')
    )
    op.create_table('journal_admin',
        sa.Column('id_journal', sa.Integer(), nullable=False),
        sa.Column('personnel_id', sa.Integer(), nullable=False),
        sa.Column('action', sa.String(length=60), nullable=False),
        sa.Column('detail', sa.String(length=500), nullable=False),
        sa.Column('date_heure', sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(['personnel_id'], ['personnel.id_personnel'], ),
        sa.PrimaryKeyConstraint('id_journal')
    )
    with op.batch_alter_table('operation_hors_ligne', schema=None) as batch_op:
        batch_op.add_column(sa.Column('verifiee_le', sa.DateTime(timezone=True), nullable=True))
        batch_op.add_column(sa.Column('verifiee_par_id', sa.Integer(), nullable=True))
        batch_op.create_foreign_key('fk_operation_verifiee_par', 'personnel', ['verifiee_par_id'], ['id_personnel'])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("ALTER TABLE ajustement_stock ENABLE ROW LEVEL SECURITY")
        op.execute("ALTER TABLE journal_admin ENABLE ROW LEVEL SECURITY")


def downgrade():
    with op.batch_alter_table('operation_hors_ligne', schema=None) as batch_op:
        batch_op.drop_constraint('fk_operation_verifiee_par', type_='foreignkey')
        batch_op.drop_column('verifiee_par_id')
        batch_op.drop_column('verifiee_le')
    op.drop_table('journal_admin')
    op.drop_table('ajustement_stock')
