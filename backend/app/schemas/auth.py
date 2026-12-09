"""What the login, workspace and API-key endpoints accept and return."""

from datetime import datetime
from typing import Annotated, Literal
from uuid import UUID

from pydantic import AfterValidator, BaseModel, ConfigDict, Field, StringConstraints

Role = Literal["owner", "admin", "member"]
Scope = Literal["read", "write"]
Name = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
# Long enough to resist guessing; the upper limit stops someone sending megabytes to hash.
Password = Annotated[str, Field(min_length=10, max_length=128)]


def _email(value: str) -> str:
    """A light check. Only sending a mail proves an address works, and S1 sends none."""
    value = value.strip()
    local, at, domain = value.rpartition("@")
    if not at or not local or "." not in domain.strip(".") or any(c.isspace() for c in value):
        raise ValueError("not an email address")
    return value


Email = Annotated[str, Field(max_length=254), AfterValidator(_email)]


class SignUp(BaseModel):
    email: Email
    password: Password
    name: Name
    workspace_name: Name = "My workspace"


class LogIn(BaseModel):
    email: Email
    password: Annotated[str, Field(min_length=1, max_length=128)]


class RefreshRequest(BaseModel):
    refresh_token: Annotated[str, Field(min_length=1, max_length=200)]


class Tokens(BaseModel):
    access_token: str
    refresh_token: str
    token_type: Literal["bearer"] = "bearer"
    expires_in: int  # seconds until the access token stops working


class UserOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    email: str
    name: str


class WorkspaceOut(BaseModel):
    id: UUID
    name: str
    role: Role


class Me(BaseModel):
    user: UserOut
    workspaces: list[WorkspaceOut]


class NewWorkspace(BaseModel):
    name: Name


class MemberIn(BaseModel):
    email: Email
    role: Role = "member"


class RoleChange(BaseModel):
    role: Role


class MemberOut(BaseModel):
    user_id: UUID
    email: str
    name: str
    role: Role


class NewApiKey(BaseModel):
    name: Name
    scope: Scope = "write"


class ApiKeyOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: UUID
    name: str
    prefix: str
    scope: Scope
    created_at: datetime
    last_used_at: datetime | None
    revoked_at: datetime | None


class ApiKeyCreated(ApiKeyOut):
    key: str  # shown this once; only its hash is stored
