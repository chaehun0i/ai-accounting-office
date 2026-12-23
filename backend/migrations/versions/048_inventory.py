"""회사별 품목·창고·수불 및 다운로드 근거."""

from alembic import op

revision = "048_inventory"
down_revision = "047_tax_reconciliation_scope"
branch_labels = None
depends_on = None


def _sources(values: str) -> None:
    name = op.f("ck_journal_entries_source")
    op.drop_constraint(name, "journal_entries", type_="check")
    op.create_check_constraint(name, "journal_entries", values)


def upgrade() -> None:
    _sources(
        "source_type IN ('MANUAL','TRANSACTION','OPENING','REVERSAL','CLOSING','ASSET','INVENTORY')"
    )
    op.execute("""CREATE TABLE inventory_downloads (
    company_id UUID NOT NULL,
    created_by UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    as_of DATE NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    file_hash VARCHAR(64) NOT NULL,
    format VARCHAR(4) NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_inventory_downloads PRIMARY KEY (id),
    CONSTRAINT fk_inventory_downloads_company_id_companies FOREIGN KEY(company_id) REFERENCES
        companies (id),
    CONSTRAINT fk_inventory_downloads_created_by_users FOREIGN KEY(created_by) REFERENCES users (id)
)""")
    op.execute("""CREATE TABLE warehouses (
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    company_id UUID NOT NULL,
    created_by UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    request_key VARCHAR(200) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_warehouses PRIMARY KEY (id),
    CONSTRAINT uq_warehouses_company_id_id UNIQUE (company_id, id),
    CONSTRAINT uq_warehouses_company_id_created_by_request_key UNIQUE (company_id, created_by,
        request_key),
    CONSTRAINT uq_warehouses_company_id_code UNIQUE (company_id, code),
    CONSTRAINT fk_warehouses_company_id_companies FOREIGN KEY(company_id) REFERENCES companies
        (id),
    CONSTRAINT fk_warehouses_created_by_users FOREIGN KEY(created_by) REFERENCES users (id)
)""")
    op.execute("""CREATE TABLE inventory_items (
    code VARCHAR(40) NOT NULL,
    name VARCHAR(120) NOT NULL,
    unit VARCHAR(20) NOT NULL,
    method VARCHAR(32) NOT NULL,
    inventory_account_id UUID NOT NULL,
    cost_account_id UUID NOT NULL,
    company_id UUID NOT NULL,
    created_by UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    request_key VARCHAR(200) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_inventory_items PRIMARY KEY (id),
    CONSTRAINT uq_inventory_items_company_id_id UNIQUE (company_id, id),
    CONSTRAINT uq_inventory_items_company_id_created_by_request_key UNIQUE (company_id,
        created_by, request_key),
    CONSTRAINT uq_inventory_items_company_id_code UNIQUE (company_id, code),
    CONSTRAINT fk_inventory_items_company_id_inventory_account_id_char_84ab FOREIGN
        KEY(company_id, inventory_account_id) REFERENCES chart_of_accounts (company_id, id),
    CONSTRAINT fk_inventory_items_company_id_cost_account_id_chart_of_accounts FOREIGN
        KEY(company_id, cost_account_id) REFERENCES chart_of_accounts (company_id, id),
    CONSTRAINT ck_inventory_items_method CHECK (method IN ('FIFO','MOVING_WEIGHTED_AVERAGE')),
    CONSTRAINT fk_inventory_items_company_id_companies FOREIGN KEY(company_id) REFERENCES
        companies (id),
    CONSTRAINT fk_inventory_items_created_by_users FOREIGN KEY(created_by) REFERENCES users (id)
)""")
    op.execute("""CREATE TABLE inventory_movements (
    item_id UUID NOT NULL,
    warehouse_id UUID NOT NULL,
    occurred_on DATE NOT NULL,
    sequence INTEGER NOT NULL,
    kind VARCHAR(12) NOT NULL,
    quantity NUMERIC(19, 4) NOT NULL,
    amount NUMERIC(19, 4) NOT NULL,
    source_id UUID NOT NULL,
    journal_id UUID NOT NULL,
    company_id UUID NOT NULL,
    created_by UUID NOT NULL,
    created_at TIMESTAMP WITH TIME ZONE NOT NULL,
    request_key VARCHAR(200) NOT NULL,
    fingerprint VARCHAR(64) NOT NULL,
    id UUID NOT NULL,
    CONSTRAINT pk_inventory_movements PRIMARY KEY (id),
    CONSTRAINT uq_inventory_movements_company_id_id UNIQUE (company_id, id),
    CONSTRAINT uq_inventory_movements_company_id_created_by_request_key UNIQUE (company_id,
        created_by, request_key),
    CONSTRAINT fk_inventory_movements_company_id_item_id_inventory_items FOREIGN
        KEY(company_id, item_id) REFERENCES inventory_items (company_id, id),
    CONSTRAINT fk_inventory_movements_company_id_warehouse_id_warehouses FOREIGN
        KEY(company_id, warehouse_id) REFERENCES warehouses (company_id, id),
    CONSTRAINT fk_inventory_movements_company_id_source_id_journal_entries FOREIGN
        KEY(company_id, source_id) REFERENCES journal_entries (company_id, id),
    CONSTRAINT fk_inventory_movements_company_id_journal_id_journal_entries FOREIGN
        KEY(company_id, journal_id) REFERENCES journal_entries (company_id, id),
    CONSTRAINT uq_inventory_movements_company_id_source_id UNIQUE (company_id, source_id),
    CONSTRAINT uq_inventory_movements_company_id_journal_id UNIQUE (company_id, journal_id),
    CONSTRAINT uq_inventory_movements_company_id_item_id_warehouse_id_sequence UNIQUE
        (company_id, item_id, warehouse_id, sequence),
    CONSTRAINT ck_inventory_movements_positive CHECK (quantity>0 AND amount>0 AND sequence>0),
    CONSTRAINT ck_inventory_movements_kind CHECK ((kind='RECEIPT' AND journal_id=source_id) OR
        (kind='ISSUE' AND journal_id<>source_id)),
    CONSTRAINT fk_inventory_movements_company_id_companies FOREIGN KEY(company_id) REFERENCES
        companies (id),
    CONSTRAINT fk_inventory_movements_created_by_users FOREIGN KEY(created_by) REFERENCES users (id)
)""")


def downgrade() -> None:
    # 실제 재고 이력이 있는 회사의 수불부를 자동 폐기하지 않는다.
    for table in ("inventory_downloads", "inventory_movements", "inventory_items", "warehouses"):
        if op.get_bind().exec_driver_sql(f"SELECT 1 FROM {table} LIMIT 1").first():
            raise RuntimeError("재고 자료 보존 및 이관이 필요합니다.")
    for table in ("inventory_downloads", "inventory_movements", "inventory_items", "warehouses"):
        op.drop_table(table)
    _sources("source_type IN ('MANUAL','TRANSACTION','OPENING','REVERSAL','CLOSING','ASSET')")
