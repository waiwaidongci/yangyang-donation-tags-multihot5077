from typing import Annotated
from uuid import UUID

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from src.enums import Role
from src.security import current_user, require
from src.services import catalogs


class CatalogProposalInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset_id: UUID
    min_stock_support: int = Field(3, ge=1, le=15)


class CatalogIssueInput(CatalogProposalInput):
    stations: list[str] = Field(min_length=1, max_length=50)


class DeactivationInput(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    station: str = Field(min_length=1, max_length=32, pattern=r"^[A-Za-z0-9._-]+$")
    version: int = Field(ge=1)
    tag: str | None = Field(default=None, max_length=64,
                            pattern=r"^[a-z][a-z0-9_]*$")


router = APIRouter(prefix="/catalogs", tags=["Catalog versions"])


@router.get("")
def snapshot(_user=Depends(current_user)):
    return catalogs.snapshot()


@router.post("/proposals")
def propose(data: CatalogProposalInput, user=Depends(require(Role.ANALYST))):
    return catalogs.propose(data, user["id"])


@router.post("/versions", status_code=201)
def issue(data: CatalogIssueInput, user=Depends(require(Role.REVIEWER))):
    return catalogs.issue(data, user["id"])


@router.post("/deactivations", status_code=201)
def deactivate(data: DeactivationInput, user=Depends(require(Role.REVIEWER))):
    return catalogs.deactivate(data, user["id"])


@router.post("/runs/{run_id}/replan")
def replan(
    run_id: UUID,
    capacity: Annotated[int, Field(ge=0, le=500)],
    user=Depends(require(Role.REVIEWER)),
):
    return catalogs.replan(run_id, capacity, user["id"])
