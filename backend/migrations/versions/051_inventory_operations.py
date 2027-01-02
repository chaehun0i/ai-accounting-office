"""재고 이동·실사·반품 원천과 기존 수불의 관계형 연결."""

import sqlalchemy as sa
from alembic import op

revision = "051_inventory_operations"
down_revision = "050_settlement_applications"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.execute("""CREATE TABLE inventory_uom_conversions (
    item_id UUID NOT NULL,
    from_unit VARCHAR(20) NOT NULL,
    to_unit VARCHAR(20) NOT NULL,
    factor NUMERIC(19, 4) NOT NULL,
    effective_from DATE NOT NULL,
    effective_to DATE,
    company_id UUID NOT NULL,
    created_by UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    request_key VARCHAR(200) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_inventory_uom_conversions PRIMARY KEY (id),
    CONSTRAINT uq_inventory_uom_conversions_company_id_id UNIQUE (company_id, id),
    CONSTRAINT uq_inventory_uom_conversions_company_id_created_by_request_key UNIQUE
        (company_id, created_by, request_key),
    CONSTRAINT fk_inventory_uom_conversions_company_id_item_id_inventory_items FOREIGN
        KEY(company_id, item_id) REFERENCES inventory_items (company_id, id),
    CONSTRAINT uq_inventory_uom_conversions_company_id_item_id_from_un_4ccd UNIQUE (company_id,
        item_id, from_unit, effective_from),
    CONSTRAINT ck_inventory_uom_conversions_factor CHECK (factor > 0 AND from_unit <> to_unit),
    CONSTRAINT ck_inventory_uom_conversions_dates CHECK (effective_to IS NULL OR effective_to
        >= effective_from),
    CONSTRAINT fk_inventory_uom_conversions_company_id_companies FOREIGN KEY(company_id)
        REFERENCES companies (id),
    CONSTRAINT fk_inventory_uom_conversions_created_by_users FOREIGN KEY(created_by) REFERENCES
        users (id)
)""")
    op.execute("""CREATE TABLE inventory_transfers (
    item_id UUID NOT NULL,
    from_warehouse_id UUID NOT NULL,
    to_warehouse_id UUID NOT NULL,
    occurred_on DATE NOT NULL,
    input_quantity NUMERIC(19, 4) NOT NULL,
    input_unit VARCHAR(20) NOT NULL,
    conversion_id UUID,
    quantity NUMERIC(19, 4) NOT NULL,
    reason VARCHAR(500) NOT NULL,
    evidence_id UUID,
    approval_key VARCHAR(100),
    stock_digest VARCHAR(64) NOT NULL,
    approved_by UUID,
    approved_at TIMESTAMP WITH TIME ZONE,
    version INTEGER NOT NULL,
    company_id UUID NOT NULL,
    created_by UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    request_key VARCHAR(200) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_inventory_transfers PRIMARY KEY (id),
    CONSTRAINT uq_inventory_transfers_company_id_id UNIQUE (company_id, id),
    CONSTRAINT uq_inventory_transfers_company_id_created_by_request_key UNIQUE (company_id,
        created_by, request_key),
    CONSTRAINT uq_inventory_transfers_company_id_approved_by_approval_key UNIQUE (company_id,
        approved_by, approval_key),
    CONSTRAINT fk_inventory_transfers_company_id_item_id_inventory_items FOREIGN
        KEY(company_id, item_id) REFERENCES inventory_items (company_id, id),
    CONSTRAINT fk_inventory_transfers_company_id_from_warehouse_id_warehouses FOREIGN
        KEY(company_id, from_warehouse_id) REFERENCES warehouses (company_id, id),
    CONSTRAINT fk_inventory_transfers_company_id_to_warehouse_id_warehouses FOREIGN
        KEY(company_id, to_warehouse_id) REFERENCES warehouses (company_id, id),
    CONSTRAINT fk_inventory_transfers_company_id_conversion_id_invento_9399 FOREIGN
        KEY(company_id, conversion_id) REFERENCES inventory_uom_conversions (company_id, id),
    CONSTRAINT fk_inventory_transfers_company_id_evidence_id_evidences FOREIGN KEY(company_id,
        evidence_id) REFERENCES evidences (company_id, id),
    CONSTRAINT ck_inventory_transfers_valid CHECK (from_warehouse_id <> to_warehouse_id AND
        quantity > 0 AND input_quantity > 0),
    CONSTRAINT ck_inventory_transfers_approval CHECK ((version=1 AND approved_by IS NULL AND
        approved_at IS NULL AND approval_key IS NULL) OR (version=2 AND approved_by <>
        created_by AND approved_at IS NOT NULL AND approved_by IS NOT NULL AND approval_key IS
        NOT NULL)),
    CONSTRAINT fk_inventory_transfers_approved_by_users FOREIGN KEY(approved_by) REFERENCES
        users (id),
    CONSTRAINT fk_inventory_transfers_company_id_companies FOREIGN KEY(company_id) REFERENCES
        companies (id),
    CONSTRAINT fk_inventory_transfers_created_by_users FOREIGN KEY(created_by) REFERENCES users (id)
)""")
    op.execute("""CREATE TABLE inventory_counts (
    item_id UUID NOT NULL,
    warehouse_id UUID NOT NULL,
    occurred_on DATE NOT NULL,
    kind VARCHAR(16) NOT NULL,
    book_quantity NUMERIC(19, 4) NOT NULL,
    book_amount NUMERIC(19, 4) NOT NULL,
    counted_quantity NUMERIC(19, 4) NOT NULL,
    stock_digest VARCHAR(64) NOT NULL,
    evidence_id UUID NOT NULL,
    reason VARCHAR(500) NOT NULL,
    version INTEGER NOT NULL,
    reviewed_by UUID,
    review_key VARCHAR(100),
    journal_id UUID,
    company_id UUID NOT NULL,
    created_by UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    request_key VARCHAR(200) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_inventory_counts PRIMARY KEY (id),
    CONSTRAINT uq_inventory_counts_company_id_id UNIQUE (company_id, id),
    CONSTRAINT uq_inventory_counts_company_id_created_by_request_key UNIQUE (company_id,
        created_by, request_key),
    CONSTRAINT fk_inventory_counts_company_id_item_id_inventory_items FOREIGN KEY(company_id,
        item_id) REFERENCES inventory_items (company_id, id),
    CONSTRAINT fk_inventory_counts_company_id_warehouse_id_warehouses FOREIGN KEY(company_id,
        warehouse_id) REFERENCES warehouses (company_id, id),
    CONSTRAINT fk_inventory_counts_company_id_evidence_id_evidences FOREIGN KEY(company_id,
        evidence_id) REFERENCES evidences (company_id, id),
    CONSTRAINT fk_inventory_counts_company_id_journal_id_journal_entries FOREIGN
        KEY(company_id, journal_id) REFERENCES journal_entries (company_id, id),
    CONSTRAINT uq_inventory_counts_company_id_reviewed_by_review_key UNIQUE (company_id,
        reviewed_by, review_key),
    CONSTRAINT ck_inventory_counts_quantity CHECK (kind IN ('COUNT','SCRAP','SHRINKAGE') AND
        counted_quantity >= 0 AND book_quantity >= 0 AND book_amount >= 0),
    CONSTRAINT ck_inventory_counts_review CHECK ((version=1 AND reviewed_by IS NULL AND
        review_key IS NULL AND journal_id IS NULL) OR (version=2 AND reviewed_by IS NOT NULL
        AND reviewed_by <> created_by AND review_key IS NOT NULL AND
        ((book_quantity=counted_quantity AND journal_id IS NULL) OR
        (book_quantity>counted_quantity AND journal_id IS NOT NULL)))),
    CONSTRAINT fk_inventory_counts_reviewed_by_users FOREIGN KEY(reviewed_by) REFERENCES users (id),
    CONSTRAINT fk_inventory_counts_company_id_companies FOREIGN KEY(company_id) REFERENCES
        companies (id),
    CONSTRAINT fk_inventory_counts_created_by_users FOREIGN KEY(created_by) REFERENCES users (id)
)""")
    op.drop_constraint(op.f("ck_inventory_movements_kind"), "inventory_movements", type_="check")
    for column in ("transfer_id", "count_id", "original_move_id", "note_id"):
        op.add_column("inventory_movements", sa.Column(column, sa.Uuid(), nullable=True))
    for column in ("source_id", "journal_id"):
        op.alter_column("inventory_movements", column, nullable=True)
    op.alter_column("inventory_movements", "kind", type_=sa.String(16))
    op.execute("""ALTER TABLE inventory_movements ADD CONSTRAINT ck_inventory_movements_kind
        CHECK ((transfer_id
        IS NULL AND count_id IS NULL AND original_move_id IS NULL AND note_id IS NULL AND
        source_id IS NOT NULL AND journal_id IS NOT NULL AND ((kind='RECEIPT' AND
        journal_id=source_id) OR (kind='ISSUE' AND journal_id<>source_id))) OR (transfer_id IS
        NOT NULL AND count_id IS NULL AND original_move_id IS NULL AND note_id IS NULL AND
        source_id IS NULL AND journal_id IS NULL AND kind IN ('TRANSFER_IN','TRANSFER_OUT')) OR
        (count_id IS NOT NULL AND transfer_id IS NULL AND original_move_id IS NULL AND note_id
        IS NULL AND source_id IS NOT NULL AND journal_id IS NOT NULL AND journal_id=source_id
        AND kind IN ('COUNT_LOSS','SCRAP','SHRINKAGE')) OR (original_move_id IS NOT NULL AND
        note_id IS NOT NULL AND transfer_id IS NULL AND count_id IS NULL AND source_id IS NOT
        NULL AND journal_id IS NOT NULL AND ((kind='PURCHASE_RETURN' AND source_id=journal_id)
        OR (kind='SALES_RETURN' AND source_id<>journal_id))))""")
    op.execute("""ALTER TABLE inventory_movements ADD CONSTRAINT
        fk_inventory_movements_company_id_count_id_inventory_counts FOREIGN KEY(company_id,
        count_id) REFERENCES inventory_counts (company_id, id)""")
    op.execute("""ALTER TABLE inventory_movements ADD CONSTRAINT
        fk_inventory_movements_company_id_note_id_document_notes FOREIGN KEY(company_id,
        note_id) REFERENCES document_notes (company_id, id)""")
    op.execute("""ALTER TABLE inventory_movements ADD CONSTRAINT
        fk_inventory_movements_company_id_original_move_id_inve_60a5 FOREIGN KEY(company_id,
        original_move_id) REFERENCES inventory_movements (company_id, id)""")
    op.execute("""ALTER TABLE inventory_movements ADD CONSTRAINT
        fk_inventory_movements_company_id_transfer_id_inventory_c646 FOREIGN KEY(company_id,
        transfer_id) REFERENCES inventory_transfers (company_id, id)""")
    op.execute("""ALTER TABLE inventory_movements ADD CONSTRAINT
        uq_inventory_movements_company_id_count_id
        UNIQUE (company_id, count_id)""")
    op.execute("""ALTER TABLE inventory_movements ADD CONSTRAINT
        uq_inventory_movements_company_id_note_id UNIQUE
        (company_id, note_id)""")
    op.execute("""ALTER TABLE inventory_movements ADD CONSTRAINT
        uq_inventory_movements_company_id_original_move_id UNIQUE (company_id,
        original_move_id)""")
    op.execute("""ALTER TABLE inventory_movements ADD CONSTRAINT
        uq_inventory_movements_company_id_transfer_id_kind UNIQUE (company_id, transfer_id,
        kind)""")
    op.execute("""CREATE TABLE inventory_transfer_layers (
    company_id UUID NOT NULL,
    transfer_id UUID NOT NULL,
    origin_id UUID,
    position INTEGER NOT NULL,
    quantity NUMERIC(19, 4) NOT NULL,
    amount NUMERIC(19, 4) NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_inventory_transfer_layers PRIMARY KEY (id),
    CONSTRAINT fk_inventory_transfer_layers_company_id_transfer_id_inv_2261 FOREIGN
        KEY(company_id, transfer_id) REFERENCES inventory_transfers (company_id, id),
    CONSTRAINT fk_inventory_transfer_layers_company_id_origin_id_inven_4546 FOREIGN
        KEY(company_id, origin_id) REFERENCES inventory_movements (company_id, id),
    CONSTRAINT uq_inventory_transfer_layers_transfer_id_position UNIQUE (transfer_id, position),
    CONSTRAINT ck_inventory_transfer_layers_positive CHECK (quantity>0 AND amount>0 AND position>0),
    CONSTRAINT fk_inventory_transfer_layers_company_id_companies FOREIGN KEY(company_id)
        REFERENCES companies (id)
)""")

    op.execute("""
    CREATE FUNCTION verify_inventory_transfer_pair() RETURNS trigger AS $$
    DECLARE
        layer_quantity numeric;
        layer_amount numeric;
        matches integer;
    BEGIN
        IF NEW.version = 1 THEN
            RETURN NEW;
        END IF;
        SELECT sum(quantity), sum(amount) INTO layer_quantity, layer_amount
        FROM inventory_transfer_layers WHERE company_id=NEW.company_id AND transfer_id=NEW.id;
        SELECT count(*) INTO matches FROM inventory_movements
        WHERE company_id=NEW.company_id AND transfer_id=NEW.id
          AND item_id=NEW.item_id AND occurred_on=NEW.occurred_on
          AND quantity=NEW.quantity AND amount=layer_amount
          AND ((kind='TRANSFER_OUT' AND warehouse_id=NEW.from_warehouse_id)
               OR (kind='TRANSFER_IN' AND warehouse_id=NEW.to_warehouse_id));
        IF matches <> 2 OR layer_quantity IS DISTINCT FROM NEW.quantity THEN
            RAISE EXCEPTION '이동 수불 두 건과 원가층을 같은 사건에 보존해야 합니다';
        END IF;
        RETURN NEW;
    END
    $$ LANGUAGE plpgsql
    """)
    op.execute("""
    CREATE CONSTRAINT TRIGGER inventory_transfer_pair
    AFTER INSERT OR UPDATE ON inventory_transfers DEFERRABLE INITIALLY DEFERRED
    FOR EACH ROW EXECUTE FUNCTION verify_inventory_transfer_pair()
    """)
    op.execute("""
    CREATE FUNCTION reject_inventory_movement_edit() RETURNS trigger AS $$
    BEGIN
        RAISE EXCEPTION '재고 수불과 이동 원가층은 수정하거나 삭제할 수 없습니다';
    END
    $$ LANGUAGE plpgsql
    """)
    for table in ("inventory_movements", "inventory_transfer_layers"):
        op.execute(
            f"CREATE TRIGGER {table}_immutable BEFORE UPDATE OR DELETE ON {table} "
            "FOR EACH ROW EXECUTE FUNCTION reject_inventory_movement_edit()"
        )


def downgrade() -> None:
    if (
        op.get_bind()
        .exec_driver_sql(
            "SELECT 1 FROM inventory_movements WHERE transfer_id IS NOT NULL "
            "OR count_id IS NOT NULL OR note_id IS NOT NULL "
            "UNION ALL SELECT 1 FROM inventory_transfers "
            "UNION ALL SELECT 1 FROM inventory_counts "
            "UNION ALL SELECT 1 FROM inventory_uom_conversions LIMIT 1"
        )
        .first()
    ):
        raise RuntimeError("재고 실무 이력이 있어 먼저 이관해야 합니다.")
    op.execute("DROP TRIGGER inventory_movements_immutable ON inventory_movements")
    op.drop_table("inventory_transfer_layers")
    op.execute("DROP FUNCTION reject_inventory_movement_edit()")
    op.drop_constraint(op.f("ck_inventory_movements_kind"), "inventory_movements", type_="check")
    for column in ("transfer_id", "count_id", "original_move_id", "note_id"):
        op.drop_column("inventory_movements", column)
    for column in ("source_id", "journal_id"):
        op.alter_column("inventory_movements", column, nullable=False)
    op.alter_column("inventory_movements", "kind", type_=sa.String(12))
    op.create_check_constraint(
        op.f("ck_inventory_movements_kind"),
        "inventory_movements",
        "(kind='RECEIPT' AND journal_id=source_id) OR (kind='ISSUE' AND journal_id<>source_id)",
    )
    for table in ("inventory_counts", "inventory_transfers", "inventory_uom_conversions"):
        op.drop_table(table)
    op.execute("DROP FUNCTION verify_inventory_transfer_pair()")
