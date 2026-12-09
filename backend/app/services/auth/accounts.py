"""Accounts, logins, workspaces, members and API keys.

The rule that matters most: a request's workspace comes from who is calling, checked against the
memberships table on every request. Nothing the caller writes can choose a workspace they are not
in. Removing someone therefore takes effect at once, not when their token runs out.
"""

from dataclasses import dataclass
from datetime import datetime, timedelta
from uuid import UUID, uuid4

from sqlalchemy import func, select, update
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.account import ApiKey, Membership, RefreshToken, User, Workspace
from app.schemas.auth import MemberOut, Role, Scope, WorkspaceOut
from app.schemas.ingestion import DEFAULT_WORKSPACE_ID
from app.services.auth.secrets import (
    KEY_PREFIX,
    check_password,
    digest,
    hash_password,
    needs_rehash,
    new_api_key,
    new_token,
)

RANK: dict[str, int] = {"member": 1, "admin": 2, "owner": 3}
KEY_TOUCH = timedelta(minutes=5)  # how often last_used_at of an API key is written
# A dashboard page asks several things at once, and each may refresh with the same token. Uses this
# close together are one browser, not a thief.
REUSE_GRACE = timedelta(seconds=10)


class AuthError(Exception):
    """401: we do not know who this is. Every cause gets the same message on purpose."""


class ForbiddenError(Exception):
    """403: we know who this is, and they may not do this."""


class AccountError(Exception):
    """409 or 422: the request cannot be done, for example an email that is already used."""


@dataclass(frozen=True)
class Caller:
    workspace_id: UUID
    scope: Scope  # what an API key may do; people can always write
    user_id: UUID | None = None
    role: Role | None = None  # None for API keys
    key_id: UUID | None = None

    @property
    def can_write(self) -> bool:
        return self.scope == "write"

    def at_least(self, role: Role) -> bool:
        return self.role is not None and RANK[self.role] >= RANK[role]


# --- people -----------------------------------------------------------------------------------


async def find_user(session: AsyncSession, email: str) -> User | None:
    found = await session.execute(select(User).where(func.lower(User.email) == email.lower()))
    return found.scalar_one_or_none()


async def sign_up(
    session: AsyncSession, email: str, password: str, name: str, workspace_name: str
) -> User:
    """A new person with a workspace of their own, which they own.

    The very first person gets the workspace that existed before accounts did, so the memories
    stored then are theirs.
    """
    if await find_user(session, email) is not None:
        raise AccountError("An account with this email already exists.")
    user = User(email=email, name=name, password_hash=hash_password(password))
    first = await session.get(Workspace, DEFAULT_WORKSPACE_ID) is None
    workspace = Workspace(id=DEFAULT_WORKSPACE_ID if first else uuid4(), name=workspace_name)
    session.add_all([user, workspace])
    await session.flush()
    session.add(Membership(workspace_id=workspace.id, user_id=user.id, role="owner"))
    try:
        await session.flush()
    except IntegrityError as error:  # two sign-ups with the same email at the same moment
        raise AccountError("An account with this email already exists.") from error
    return user


async def log_in(session: AsyncSession, email: str, password: str) -> User:
    user = await find_user(session, email)
    # Checked even when the user is unknown, so timing does not reveal which emails exist.
    if not check_password(password, user.password_hash if user else None) or user is None:
        raise AuthError("The email or password is wrong.")
    if needs_rehash(user.password_hash):
        user.password_hash = hash_password(password)
    return user


# --- refresh tokens ---------------------------------------------------------------------------


async def start_login(session: AsyncSession, user_id: UUID, days: int, now: datetime) -> str:
    return await _issue(session, user_id, uuid4(), days, now)


async def _issue(
    session: AsyncSession, user_id: UUID, family: UUID, days: int, now: datetime
) -> str:
    token = new_token()
    session.add(
        RefreshToken(
            user_id=user_id,
            family_id=family,
            token_hash=digest(token),
            expires_at=now + timedelta(days=days),
        )
    )
    await session.flush()
    return token


async def rotate(session: AsyncSession, token: str, days: int, now: datetime) -> tuple[UUID, str]:
    """Swap a refresh token for a new one. A token that was already used means it was copied:
    the whole login ends, for the thief and for the real user, who simply logs in again."""
    found = await session.execute(
        select(RefreshToken).where(RefreshToken.token_hash == digest(token)).with_for_update()
    )
    row = found.scalar_one_or_none()
    if row is None or row.revoked_at is not None or row.expires_at <= now:
        raise AuthError("Please log in again.")
    if row.used_at is not None and now - row.used_at > REUSE_GRACE:
        await _end_family(session, row.family_id, now)
        raise AuthError("Please log in again.")
    row.used_at = row.used_at or now
    return row.user_id, await _issue(session, row.user_id, row.family_id, days, now)


async def log_out(session: AsyncSession, token: str, now: datetime) -> None:
    found = await session.execute(
        select(RefreshToken.family_id).where(RefreshToken.token_hash == digest(token))
    )
    family = found.scalar_one_or_none()
    if family is not None:
        await _end_family(session, family, now)


async def _end_family(session: AsyncSession, family: UUID, now: datetime) -> None:
    await session.execute(
        update(RefreshToken)
        .where(RefreshToken.family_id == family, RefreshToken.revoked_at.is_(None))
        .values(revoked_at=now)
    )
    await session.commit()  # must stick even though the request then fails


# --- who is calling ---------------------------------------------------------------------------


async def caller_for_user(session: AsyncSession, user_id: UUID, wanted: UUID | None) -> Caller:
    """The workspace asked for, if the user belongs to it; else their oldest workspace."""
    query = select(Membership).where(Membership.user_id == user_id)
    if wanted is not None:
        query = query.where(Membership.workspace_id == wanted)
    query = query.order_by(Membership.created_at, Membership.workspace_id).limit(1)
    membership = (await session.execute(query)).scalar_one_or_none()
    if membership is None:
        if wanted is not None:
            # Same answer whether the workspace exists or not: nothing to learn by guessing.
            raise ForbiddenError("You are not a member of this workspace.")
        raise ForbiddenError("You do not belong to any workspace.")
    role: Role = membership.role  # type: ignore[assignment]  # the database checks it
    return Caller(membership.workspace_id, "write", user_id=user_id, role=role)


async def caller_for_key(session: AsyncSession, key: str, now: datetime) -> Caller:
    if not key.startswith(KEY_PREFIX):
        raise AuthError("Please log in again.")
    found = await session.execute(select(ApiKey).where(ApiKey.key_hash == digest(key)))
    row = found.scalar_one_or_none()
    if row is None or row.revoked_at is not None:
        raise AuthError("This API key is not valid.")
    if row.last_used_at is None or now - row.last_used_at > KEY_TOUCH:
        row.last_used_at = now
        await session.commit()
    scope: Scope = row.scope  # type: ignore[assignment]  # the database checks it
    return Caller(row.workspace_id, scope, key_id=row.id)


# --- workspaces and members -------------------------------------------------------------------


async def workspaces_of(session: AsyncSession, user_id: UUID) -> list[WorkspaceOut]:
    rows = await session.execute(
        select(Workspace, Membership.role)
        .join(Membership, Membership.workspace_id == Workspace.id)
        .where(Membership.user_id == user_id)
        .order_by(Membership.created_at, Workspace.id)
    )
    return [WorkspaceOut(id=w.id, name=w.name, role=role) for w, role in rows.tuples()]


async def create_workspace(session: AsyncSession, user_id: UUID, name: str) -> WorkspaceOut:
    workspace = Workspace(name=name)
    session.add(workspace)
    await session.flush()
    session.add(Membership(workspace_id=workspace.id, user_id=user_id, role="owner"))
    await session.flush()
    return WorkspaceOut(id=workspace.id, name=workspace.name, role="owner")


async def members(session: AsyncSession, workspace_id: UUID) -> list[MemberOut]:
    rows = await session.execute(
        select(User, Membership.role)
        .join(Membership, Membership.user_id == User.id)
        .where(Membership.workspace_id == workspace_id)
        .order_by(Membership.created_at, User.id)
    )
    return [
        MemberOut(user_id=u.id, email=u.email, name=u.name, role=role) for u, role in rows.tuples()
    ]


def _may_manage(caller: Caller, role: str) -> None:
    """Admins manage members and admins. Only owners make or remove owners."""
    if not caller.at_least("admin"):
        raise ForbiddenError("Only owners and admins can manage members.")
    if role == "owner" and not caller.at_least("owner"):
        raise ForbiddenError("Only an owner can make or remove owners.")


async def add_member(session: AsyncSession, caller: Caller, email: str, role: Role) -> MemberOut:
    """Adds someone who already has an account. Invitations by email need a mail service (S4)."""
    _may_manage(caller, role)
    user = await find_user(session, email)
    if user is None:
        raise AccountError("No account has this email. Ask them to sign up first.")
    if await session.get(Membership, (caller.workspace_id, user.id)) is not None:
        raise AccountError("This person is already a member.")
    session.add(Membership(workspace_id=caller.workspace_id, user_id=user.id, role=role))
    await session.flush()
    return MemberOut(user_id=user.id, email=user.email, name=user.name, role=role)


async def _membership(session: AsyncSession, caller: Caller, user_id: UUID) -> Membership:
    found = await session.get(Membership, (caller.workspace_id, user_id), with_for_update=True)
    if found is None:
        raise AccountError("This person is not a member.")
    return found


async def _keep_an_owner(session: AsyncSession, workspace_id: UUID) -> None:
    owners = await session.scalar(
        select(func.count())
        .select_from(Membership)
        .where(Membership.workspace_id == workspace_id, Membership.role == "owner")
    )
    if not owners:
        raise AccountError("A workspace needs at least one owner.")


async def change_role(
    session: AsyncSession, caller: Caller, user_id: UUID, role: Role
) -> MemberOut:
    found = await _membership(session, caller, user_id)
    _may_manage(caller, found.role)
    _may_manage(caller, role)
    found.role = role
    await session.flush()
    await _keep_an_owner(session, caller.workspace_id)
    [member] = [m for m in await members(session, caller.workspace_id) if m.user_id == user_id]
    return member


async def remove_member(session: AsyncSession, caller: Caller, user_id: UUID) -> None:
    found = await _membership(session, caller, user_id)
    if user_id != caller.user_id:  # anyone may leave; removing others needs the rights
        _may_manage(caller, found.role)
    await session.delete(found)
    await session.flush()
    await _keep_an_owner(session, caller.workspace_id)


# --- API keys ---------------------------------------------------------------------------------


async def create_key(
    session: AsyncSession, caller: Caller, name: str, scope: Scope
) -> tuple[ApiKey, str]:
    if not caller.at_least("admin"):
        raise ForbiddenError("Only owners and admins can manage API keys.")
    key = new_api_key()
    row = ApiKey(
        workspace_id=caller.workspace_id,
        created_by=caller.user_id,
        name=name,
        prefix=key[:12],
        key_hash=digest(key),
        scope=scope,
    )
    session.add(row)
    await session.flush()
    await session.refresh(row)
    return row, key


async def list_keys(session: AsyncSession, caller: Caller) -> list[ApiKey]:
    if not caller.at_least("admin"):
        raise ForbiddenError("Only owners and admins can manage API keys.")
    rows = await session.execute(
        select(ApiKey)
        .where(ApiKey.workspace_id == caller.workspace_id)
        .order_by(ApiKey.created_at.desc(), ApiKey.id)
    )
    return list(rows.scalars())


async def revoke_key(session: AsyncSession, caller: Caller, key_id: UUID, now: datetime) -> ApiKey:
    if not caller.at_least("admin"):
        raise ForbiddenError("Only owners and admins can manage API keys.")
    row = await session.get(ApiKey, key_id)
    if row is None or row.workspace_id != caller.workspace_id:
        raise AccountError("No such API key in this workspace.")
    if row.revoked_at is None:
        row.revoked_at = now
        await session.flush()
    return row
