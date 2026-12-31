"""선수금·선급금 대체를 확정 정산과 분리된 불변 사건으로 저장한다."""

from alembic import op

revision = "050_settlement_applications"
down_revision = "049_tax_inventory_scope"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE settlement_applications (
    company_id UUID NOT NULL,
    collection_id UUID,
    payment_id UUID,
    journal_id UUID NOT NULL,
    effective_date DATE NOT NULL,
    reason VARCHAR(500) NOT NULL,
    created_by UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_settlement_applications PRIMARY KEY (id),
    CONSTRAINT uq_settlement_applications_company_id_id UNIQUE (company_id, id),
    CONSTRAINT uq_settlement_applications_company_id_journal_id UNIQUE (company_id, journal_id),
    CONSTRAINT ck_settlement_applications_one_source CHECK ((collection_id IS NULL) <>
        (payment_id IS NULL)),
    CONSTRAINT fk_settlement_applications_company_id_collection_id_collections FOREIGN
        KEY(company_id, collection_id) REFERENCES collections (company_id, id),
    CONSTRAINT fk_settlement_applications_company_id_payment_id_payments FOREIGN KEY(company_id,
        payment_id) REFERENCES payments (company_id, id),
    CONSTRAINT fk_settlement_applications_company_id_journal_id_journa_f97f FOREIGN
        KEY(company_id, journal_id) REFERENCES journal_entries (company_id, id),
    CONSTRAINT fk_settlement_applications_company_id_companies FOREIGN KEY(company_id)
        REFERENCES companies (id),
    CONSTRAINT fk_settlement_applications_created_by_users FOREIGN KEY(created_by) REFERENCES
        users (id)
)""")
    op.execute("""CREATE TABLE settlement_application_lines (
    company_id UUID NOT NULL,
    application_id UUID NOT NULL,
    receivable_id UUID,
    payable_id UUID,
    amount NUMERIC(19, 4) NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_settlement_application_lines PRIMARY KEY (id),
    CONSTRAINT ck_settlement_application_lines_one_target CHECK ((receivable_id IS NULL) <>
        (payable_id IS NULL)),
    CONSTRAINT ck_settlement_application_lines_positive CHECK (amount > 0),
    CONSTRAINT uq_settlement_application_lines_application_id_receivable_id UNIQUE
        (application_id, receivable_id),
    CONSTRAINT uq_settlement_application_lines_application_id_payable_id UNIQUE (application_id,
        payable_id),
    CONSTRAINT fk_settlement_application_lines_company_id_application__306b FOREIGN
        KEY(company_id, application_id) REFERENCES settlement_applications (company_id, id),
    CONSTRAINT fk_settlement_application_lines_company_id_receivable_i_27ed FOREIGN
        KEY(company_id, receivable_id) REFERENCES receivables (company_id, id),
    CONSTRAINT fk_settlement_application_lines_company_id_payable_id_payables FOREIGN
        KEY(company_id, payable_id) REFERENCES payables (company_id, id),
    CONSTRAINT fk_settlement_application_lines_company_id_companies FOREIGN KEY(company_id)
        REFERENCES companies (id)
)""")

    op.execute("""
    CREATE FUNCTION reject_settlement_application_edit() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION '확정 후속 배분은 수정하거나 삭제할 수 없습니다';
    END
    $$ LANGUAGE plpgsql
    """)
    op.execute("""
    CREATE FUNCTION validate_settlement_application_side() RETURNS trigger AS $$
    BEGIN
        IF NOT EXISTS (
            SELECT 1 FROM settlement_applications a
            WHERE a.company_id = NEW.company_id AND a.id = NEW.application_id
              AND (a.collection_id IS NULL) = (NEW.receivable_id IS NULL)
        ) THEN
            RAISE EXCEPTION '후속 배분의 수금·지급과 채권·채무 방향이 다릅니다';
        END IF;
        RETURN NEW;
    END
    $$ LANGUAGE plpgsql
    """)
    op.execute(
        "CREATE TRIGGER settlement_application_lines_side "
        "BEFORE INSERT ON settlement_application_lines FOR EACH ROW "
        "EXECUTE FUNCTION validate_settlement_application_side()"
    )
    for table in ("settlement_application_lines", "settlement_applications"):
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION reject_settlement_application_edit()"
        )


def downgrade() -> None:
    if op.get_bind().exec_driver_sql("SELECT 1 FROM settlement_applications LIMIT 1").first():
        raise RuntimeError("후속 배분 이력이 있어 하향 이관 전에 별도 검토가 필요합니다.")
    op.drop_table("settlement_application_lines")
    op.drop_table("settlement_applications")
    op.execute("DROP FUNCTION reject_settlement_application_edit()")
    op.execute("DROP FUNCTION validate_settlement_application_side()")
