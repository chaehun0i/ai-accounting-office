# 요청 시점의 사용자 상태와 회사 소속을 확인한 뒤 회사별 업무 권한을 검사한다.
from collections.abc import Callable
from dataclasses import replace
from datetime import date
from uuid import UUID, uuid4

from app.companies.application.contracts import CompanyUnitOfWork
from app.companies.domain.entities import Company, CompanyAccess, Membership, MembershipChange
from app.companies.domain.permissions import ROLES
from app.contracts.access_errors import (
    AuthenticationRequired,
    AuthorizationDenied,
    InvalidInput,
    ResourceNotFound,
    StateConflict,
    VersionConflict,
)
from app.core.digests import digest
from app.identity.users.domain.entities import Principal


def validate_principal(uow: CompanyUnitOfWork, principal: Principal) -> None:
    user = uow.users.get(principal.user_id, lock=True)
    session = uow.sessions.get(principal.user_id, principal.session_id)
    if (
        user is None
        or user.status != "ACTIVE"
        or session is None
        or session.revoked_at
        or session.expires_at <= uow.now()
    ):
        raise AuthenticationRequired()


def require_company(
    uow: CompanyUnitOfWork, principal: Principal, company_id: UUID, permission: str
) -> CompanyAccess:
    validate_principal(uow, principal)
    access = uow.companies.accessible(principal.user_id, company_id, lock=True)
    if access is None:
        raise ResourceNotFound()
    if permission not in access.permissions:
        raise AuthorizationDenied()
    return access


class CompanyService:
    def __init__(
        self,
        factory: Callable[[], CompanyUnitOfWork],
        prepare_accounts: Callable[[CompanyUnitOfWork, UUID], None] | None = None,
    ) -> None:
        self.factory = factory
        self.prepare_accounts = prepare_accounts

    def list_members(self, principal: Principal, company_id: UUID) -> list[Membership]:
        with self.factory() as uow:
            require_company(uow, principal, company_id, "company.members.manage")
            return uow.companies.list_members(company_id)

    def membership_changes(self, principal: Principal, company_id: UUID) -> list[MembershipChange]:
        with self.factory() as uow:
            self._membership_manager(uow, principal, company_id)
            return uow.companies.changes(company_id)

    @staticmethod
    def _membership_manager(uow: CompanyUnitOfWork, principal: Principal, company_id: UUID) -> None:
        access = require_company(uow, principal, company_id, "company.members.manage")
        if access.role_code not in {"OWNER", "ADMIN"}:
            raise AuthorizationDenied()

    @staticmethod
    def _target(
        uow: CompanyUnitOfWork,
        principal: Principal,
        company_id: UUID,
        user_id: UUID,
        expected_version: int,
    ) -> Membership:
        target = uow.companies.membership(company_id, user_id)
        if target is None:
            raise ResourceNotFound()
        # 일반 구성원 관리 경로에서 자기 권한이나 소유자·관리자의 권한을 바꿀 수 없다.
        if target.user_id == principal.user_id or target.role_code in {"OWNER", "ADMIN"}:
            raise AuthorizationDenied()
        if target.version != expected_version:
            raise VersionConflict()
        if target.status != "ACTIVE":
            raise StateConflict()
        return target

    @staticmethod
    def _role_digest(uow: CompanyUnitOfWork, before: str, after: str | None) -> tuple[str, bool]:
        current = uow.companies.permissions_for_role(before)
        proposed = uow.companies.permissions_for_role(after) if after else ()
        return digest((before, current, after, proposed)), not set(proposed).issubset(current)

    @staticmethod
    def _apply_membership(
        uow: CompanyUnitOfWork, target: Membership, change: MembershipChange
    ) -> None:
        revoked = change.after_role is None
        uow.companies.update_membership(
            change.company_id,
            replace(
                target,
                role_code=change.after_role or target.role_code,
                status="REVOKED" if revoked else "ACTIVE",
                revoked_at=change.created_at if revoked else None,
                version=target.version + 1,
            ),
        )

    def change_membership(
        self,
        principal: Principal,
        company_id: UUID,
        user_id: UUID,
        *,
        expected_version: int,
        role_code: str | None,
        reason: str,
        command_key: UUID,
    ) -> MembershipChange:
        if role_code is not None and role_code not in ROLES:
            raise InvalidInput()
        with self.factory() as uow:
            self._membership_manager(uow, principal, company_id)
            existing = uow.companies.get_change(
                company_id, actor_id=principal.user_id, command_key=command_key
            )
            if existing is not None:
                if (
                    existing.user_id,
                    existing.expected_version,
                    existing.after_role,
                    existing.reason,
                    existing.request_event_id,
                ) != (user_id, expected_version, role_code, reason, None):
                    raise StateConflict()
                return existing
            target = self._target(uow, principal, company_id, user_id, expected_version)
            if role_code in {"OWNER", "ADMIN"}:
                raise AuthorizationDenied()
            if role_code == target.role_code:
                raise StateConflict()
            grant_digest, expands = self._role_digest(uow, target.role_code, role_code)
            action = "REVOKED" if role_code is None else "REQUESTED" if expands else "CHANGED"
            change = MembershipChange(
                uuid4(),
                company_id,
                user_id,
                principal.user_id,
                action,
                target.role_code,
                role_code,
                expected_version,
                grant_digest,
                command_key,
                None,
                reason,
                uow.now(),
            )
            if not expands:
                self._apply_membership(uow, target, change)
            uow.companies.add_change(change)
            return change

    def approve_membership(
        self,
        principal: Principal,
        company_id: UUID,
        event_id: UUID,
        *,
        reason: str,
        command_key: UUID,
    ) -> MembershipChange:
        with self.factory() as uow:
            self._membership_manager(uow, principal, company_id)
            request = uow.companies.get_change(company_id, event_id=event_id)
            if request is None:
                raise ResourceNotFound()
            if request.action != "REQUESTED" or request.after_role is None:
                raise StateConflict()
            if principal.user_id in {request.actor_id, request.user_id}:
                raise AuthorizationDenied()
            existing = uow.companies.get_change(
                company_id, actor_id=principal.user_id, command_key=command_key
            )
            if existing is not None:
                if existing.request_event_id != event_id or existing.reason != reason:
                    raise StateConflict()
                return existing
            if uow.companies.get_change(company_id, request_event_id=event_id) is not None:
                raise StateConflict()
            actor = uow.users.get(request.actor_id)
            access = uow.companies.accessible(request.actor_id, company_id)
            if (
                actor is None
                or actor.status != "ACTIVE"
                or access is None
                or access.role_code not in {"OWNER", "ADMIN"}
                or "company.members.manage" not in access.permissions
                or request.after_role in {"OWNER", "ADMIN"}
            ):
                raise AuthorizationDenied()
            target = self._target(
                uow, principal, company_id, request.user_id, request.expected_version
            )
            grant_digest, expands = self._role_digest(uow, target.role_code, request.after_role)
            if not expands or grant_digest != request.permission_digest:
                raise VersionConflict()
            change = replace(
                request,
                id=uuid4(),
                actor_id=principal.user_id,
                action="APPROVED",
                command_key=command_key,
                request_event_id=request.id,
                reason=reason,
                created_at=uow.now(),
            )
            self._apply_membership(uow, target, change)
            uow.companies.add_change(change)
            return change

    def list(self, principal: Principal) -> list[CompanyAccess]:
        with self.factory() as uow:
            validate_principal(uow, principal)
            return [
                access
                for access in uow.companies.list_accessible(principal.user_id)
                if "company.read" in access.permissions
            ]

    def get(self, principal: Principal, company_id: UUID) -> CompanyAccess:
        with self.factory() as uow:
            return require_company(uow, principal, company_id, "company.read")

    def create(
        self,
        principal: Principal,
        *,
        company_name: str,
        business_number: str,
        taxpayer_type: str,
        opening_date: date,
        address: str,
        corporation_number: str | None = None,
    ) -> CompanyAccess:
        with self.factory() as uow:
            validate_principal(uow, principal)
            now = uow.now()
            company = Company(
                uuid4(),
                uuid4(),
                company_name,
                business_number,
                taxpayer_type,
                opening_date,
                address,
                corporation_number,
                created_at=now,
                updated_at=now,
            )
            uow.companies.create_tenant(company.tenant_id, company_name)
            uow.companies.add(company)
            uow.companies.add_member(company.id, principal.user_id, "OWNER", now)
            if self.prepare_accounts is not None:
                self.prepare_accounts(uow, company.id)
            access = uow.companies.accessible(principal.user_id, company.id)
            assert access is not None
            return access

    def update(
        self,
        principal: Principal,
        company_id: UUID,
        expected_version: int,
        *,
        company_name: str | None = None,
        address: str | None = None,
    ) -> CompanyAccess:
        with self.factory() as uow:
            access = require_company(uow, principal, company_id, "company.update")
            company = replace(
                access.company,
                company_name=company_name or access.company.company_name,
                address=address or access.company.address,
                version=expected_version + 1,
                updated_at=uow.now(),
            )
            if not uow.companies.update(company, expected_version):
                raise VersionConflict()
            return CompanyAccess(company, access.role_code, access.permissions)
