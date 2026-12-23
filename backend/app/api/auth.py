from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.storage.base import BaseStore, normalize_invite_code

router = APIRouter(prefix="/api/auth", tags=["auth"])


class VerifyInviteRequest(BaseModel):
    invite_code: str = Field(..., min_length=1, max_length=128)


class VerifyInviteResponse(BaseModel):
    valid: bool = True
    label: str
    row_quota: int
    rows_used: int
    remaining_rows: int


@router.post("/verify-invite", response_model=VerifyInviteResponse)
def verify_invite(payload: VerifyInviteRequest, request: Request) -> VerifyInviteResponse:
    normalized_code = normalize_invite_code(payload.invite_code)
    if normalized_code is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive invite code.",
        )

    store: BaseStore = request.app.state.store
    invite = store.verify_invite(normalized_code)
    if invite is None:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or inactive invite code.",
        )

    return VerifyInviteResponse(
        valid=True,
        label=invite.label,
        row_quota=invite.row_quota,
        rows_used=invite.rows_used,
        remaining_rows=invite.remaining_rows,
    )
