from __future__ import annotations

from fastapi import APIRouter, Header, HTTPException, Request, status
from pydantic import BaseModel, Field

from app.storage.base import BaseStore, InviteRecord, normalize_invite_code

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


def require_active_invite(
    request: Request,
    x_invite_code: str | None = Header(default=None, alias="X-Invite-Code"),
) -> InviteRecord:
    """FastAPI dependency enforcing a valid active invite code via X-Invite-Code header."""
    if not x_invite_code:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Missing X-Invite-Code header.",
        )

    normalized_code = normalize_invite_code(x_invite_code)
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
    return invite
