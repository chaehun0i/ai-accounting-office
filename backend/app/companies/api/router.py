# 현재 사용자가 접근할 수 있는 회사 목록과 회사별 구성원 관리 요청을 처리한다.
from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends, Header

from app.companies.api.schemas import (
    CompanyCreate,
    CompanyRead,
    CompanyUpdate,
    MembershipApproval,
    MembershipChangeRead,
    MembershipRead,
    MembershipUpdate,
)
from app.composition import Services
from app.identity.auth.api.dependencies import csrf, principal, services
from app.identity.users.domain.entities import Principal

router = APIRouter(prefix="/companies", tags=["회사"])
Actor = Annotated[Principal, Depends(principal)]
Container = Annotated[Services, Depends(services)]


@router.get("", response_model=list[CompanyRead])
def list_companies(actor: Actor, container: Container) -> list[CompanyRead]:
    return [CompanyRead.from_access(item) for item in container.companies.list(actor)]


@router.post("", response_model=CompanyRead, status_code=201, dependencies=[Depends(csrf)])
def create_company(payload: CompanyCreate, actor: Actor, container: Container) -> CompanyRead:
    return CompanyRead.from_access(container.companies.create(actor, **payload.model_dump()))


@router.get("/{company_id}", response_model=CompanyRead)
def read_company(company_id: UUID, actor: Actor, container: Container) -> CompanyRead:
    return CompanyRead.from_access(container.companies.get(actor, company_id))


@router.patch("/{company_id}", response_model=CompanyRead, dependencies=[Depends(csrf)])
def update_company(
    company_id: UUID, payload: CompanyUpdate, actor: Actor, container: Container
) -> CompanyRead:
    return CompanyRead.from_access(
        container.companies.update(actor, company_id, **payload.model_dump())
    )


@router.get("/{company_id}/members", response_model=list[MembershipRead])
def list_members(company_id: UUID, actor: Actor, container: Container) -> list[MembershipRead]:
    return [
        MembershipRead.model_validate(row)
        for row in container.companies.list_members(actor, company_id)
    ]


@router.get("/{company_id}/membership-changes")
def membership_changes(
    company_id: UUID, actor: Actor, container: Container
) -> list[MembershipChangeRead]:
    return [
        MembershipChangeRead.model_validate(row)
        for row in container.companies.membership_changes(actor, company_id)
    ]


@router.patch("/{company_id}/members/{user_id}", dependencies=[Depends(csrf)])
def change_membership(
    company_id: UUID,
    user_id: UUID,
    payload: MembershipUpdate,
    actor: Actor,
    container: Container,
    command_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> MembershipChangeRead:
    return MembershipChangeRead.model_validate(
        container.companies.change_membership(
            actor, company_id, user_id, command_key=command_key, **payload.model_dump()
        )
    )


@router.post("/{company_id}/membership-changes/{event_id}/approve", dependencies=[Depends(csrf)])
def approve_membership(
    company_id: UUID,
    event_id: UUID,
    payload: MembershipApproval,
    actor: Actor,
    container: Container,
    command_key: Annotated[UUID, Header(alias="Idempotency-Key")],
) -> MembershipChangeRead:
    return MembershipChangeRead.model_validate(
        container.companies.approve_membership(
            actor, company_id, event_id, command_key=command_key, reason=payload.reason
        )
    )
