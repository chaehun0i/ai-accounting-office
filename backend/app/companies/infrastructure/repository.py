# 회사와 사용자 소속을 함께 조회해 다른 회사의 역할이 섞이지 않도록 한다.
from dataclasses import asdict
from datetime import datetime
from uuid import UUID, uuid4

from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.companies.domain.entities import Company, CompanyAccess, Membership, MembershipChange
from app.companies.infrastructure.models import (
    CompanyModel,
    MembershipChangeModel,
    MembershipModel,
    PermissionModel,
    RolePermissionModel,
    TenantModel,
)
from app.identity.users.infrastructure.models import UserModel


class CompanyRepository:
    def __init__(self, session: Session) -> None:
        self.session = session

    def permissions_for_role(self, role_code: str) -> tuple[str, ...]:
        # 소유자 권한은 해당 회사의 활성 구성원인 동안에만 적용한다.
        if role_code == "OWNER":
            query = select(PermissionModel.code).order_by(PermissionModel.code)
        else:
            query = (
                select(RolePermissionModel.permission_code)
                .where(RolePermissionModel.role_code == role_code)
                .order_by(RolePermissionModel.permission_code)
            )
        return tuple(self.session.scalars(query))

    def _access(self, company: CompanyModel, member: MembershipModel) -> CompanyAccess:
        permissions = self.permissions_for_role(member.role_code)
        entity = Company(**{key: getattr(company, key) for key in Company.__dataclass_fields__})
        return CompanyAccess(entity, member.role_code, permissions)

    def accessible(
        self, user_id: UUID, company_id: UUID, *, lock: bool = False
    ) -> CompanyAccess | None:
        query = (
            select(CompanyModel, MembershipModel)
            .join(MembershipModel)
            .join(TenantModel)
            .where(
                CompanyModel.id == company_id,
                MembershipModel.user_id == user_id,
                MembershipModel.status == "ACTIVE",
                CompanyModel.status == "ACTIVE",
                TenantModel.status == "ACTIVE",
            )
        )
        if lock:
            query = query.with_for_update(of=[CompanyModel, MembershipModel])
        row = self.session.execute(query).one_or_none()
        return None if row is None else self._access(row[0], row[1])

    def list_accessible(self, user_id: UUID) -> list[CompanyAccess]:
        query = (
            select(CompanyModel, MembershipModel)
            .join(MembershipModel)
            .join(TenantModel)
            .where(
                MembershipModel.user_id == user_id,
                MembershipModel.status == "ACTIVE",
                CompanyModel.status == "ACTIVE",
                TenantModel.status == "ACTIVE",
            )
            .order_by(CompanyModel.company_name, CompanyModel.id)
        )
        return [self._access(company, member) for company, member in self.session.execute(query)]

    def create_tenant(self, tenant_id: UUID, name: str) -> None:
        self.session.add(TenantModel(id=tenant_id, name=name))
        self.session.flush()

    def add(self, company: Company) -> None:
        self.session.add(CompanyModel(**asdict(company)))
        self.session.flush()

    def update(self, company: Company, expected_version: int) -> bool:
        values = asdict(company)
        values.pop("id")
        result = self.session.execute(
            update(CompanyModel)
            .where(
                CompanyModel.id == company.id,
                CompanyModel.version == expected_version,
            )
            .values(**values)
            .returning(CompanyModel.id)
        )
        return result.scalar_one_or_none() is not None

    def list_members(self, company_id: UUID) -> list[Membership]:
        rows = self.session.execute(
            select(MembershipModel, UserModel.email, UserModel.status)
            .join(UserModel, UserModel.id == MembershipModel.user_id)
            .where(MembershipModel.company_id == company_id)
            .order_by(MembershipModel.joined_at, MembershipModel.id)
        ).all()
        active_roles = {
            member.role_code
            for member, _, user_status in rows
            if member.status == "ACTIVE" and user_status == "ACTIVE"
        }
        grants = {role: self.permissions_for_role(role) for role in active_roles}
        return [
            Membership(
                member.id,
                member.user_id,
                email,
                member.role_code,
                member.status,
                member.joined_at,
                member.revoked_at,
                member.version,
                user_status,
                grants[member.role_code]
                if member.status == "ACTIVE" and user_status == "ACTIVE"
                else (),
            )
            for member, email, user_status in rows
        ]

    def membership_status(self, company_id: UUID, user_id: UUID) -> str | None:
        return self.session.scalar(
            select(MembershipModel.status).where(
                MembershipModel.company_id == company_id,
                MembershipModel.user_id == user_id,
            )
        )

    def add_member(self, company_id: UUID, user_id: UUID, role_code: str, now: datetime) -> None:
        self.session.add(
            MembershipModel(
                id=uuid4(),
                company_id=company_id,
                user_id=user_id,
                role_code=role_code,
                joined_at=now,
            )
        )
        self.session.flush()

    def membership(self, company_id: UUID, user_id: UUID) -> Membership | None:
        row = self.session.execute(
            select(MembershipModel, UserModel.email, UserModel.status)
            .join(UserModel, UserModel.id == MembershipModel.user_id)
            .where(MembershipModel.company_id == company_id, MembershipModel.user_id == user_id)
            .with_for_update(of=MembershipModel)
        ).one_or_none()
        if row is None:
            return None
        member, email, user_status = row
        permissions = (
            self.permissions_for_role(member.role_code)
            if member.status == "ACTIVE" and user_status == "ACTIVE"
            else ()
        )
        return Membership(
            member.id,
            member.user_id,
            email,
            member.role_code,
            member.status,
            member.joined_at,
            member.revoked_at,
            member.version,
            user_status,
            permissions,
        )

    def update_membership(self, company_id: UUID, membership: Membership) -> None:
        self.session.execute(
            update(MembershipModel)
            .where(MembershipModel.company_id == company_id, MembershipModel.id == membership.id)
            .values(
                role_code=membership.role_code,
                status=membership.status,
                version=membership.version,
                revoked_at=membership.revoked_at,
            )
        )

    def add_change(self, change: MembershipChange) -> None:
        self.session.add(MembershipChangeModel(**asdict(change)))
        self.session.flush()

    @staticmethod
    def _change(row: MembershipChangeModel) -> MembershipChange:
        return MembershipChange(
            **{field: getattr(row, field) for field in MembershipChange.__dataclass_fields__}
        )

    def changes(self, company_id: UUID) -> list[MembershipChange]:
        return [
            self._change(row)
            for row in self.session.scalars(
                select(MembershipChangeModel)
                .where(MembershipChangeModel.company_id == company_id)
                .order_by(MembershipChangeModel.created_at.desc(), MembershipChangeModel.id)
            )
        ]

    def get_change(
        self,
        company_id: UUID,
        *,
        event_id: UUID | None = None,
        request_event_id: UUID | None = None,
        actor_id: UUID | None = None,
        command_key: UUID | None = None,
    ) -> MembershipChange | None:
        query = select(MembershipChangeModel).where(MembershipChangeModel.company_id == company_id)
        if event_id is not None:
            query = query.where(MembershipChangeModel.id == event_id)
        elif request_event_id is not None:
            query = query.where(MembershipChangeModel.request_event_id == request_event_id)
        else:
            query = query.where(
                MembershipChangeModel.actor_id == actor_id,
                MembershipChangeModel.command_key == command_key,
            )
        row = self.session.scalar(query)
        return self._change(row) if row is not None else None
