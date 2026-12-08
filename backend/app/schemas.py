import re
from datetime import datetime
from enum import Enum
from typing import Any, Literal, Optional

from pydantic import BaseModel, ConfigDict, Field, model_validator


class RoleEnum(str, Enum):
    frontend = "frontend"
    backend = "backend"
    ai_ml = "ai_ml"
    security = "security"
    devops = "devops"


# User Schemas
class UserBase(BaseModel):
    username: str
    avatar_url: Optional[str] = None


class UserResponse(UserBase):
    id: int
    github_id: int

    model_config = ConfigDict(from_attributes=True)


# Auth Schemas
class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse


# Member Schemas
class MemberCreate(BaseModel):
    role: RoleEnum
    user_id: Optional[int] = None


class MemberUpdateRole(BaseModel):
    role: RoleEnum


class MemberResponse(BaseModel):
    id: int
    project_id: int
    user_id: int
    role: str
    username: Optional[str] = None

    model_config = ConfigDict(from_attributes=True)


class NodeOwnerUpdate(BaseModel):
    owner_id: Optional[int] = None


# Project Schemas
class ProjectCreate(BaseModel):
    repo_owner: str = Field(..., min_length=1, max_length=255, description="GitHub repository owner/organization")
    repo_name: str = Field(..., min_length=1, max_length=255, description="GitHub repository name")
    owner_role: RoleEnum = Field(default=RoleEnum.backend, description="Role assigned to project creator")


class ProjectResponse(BaseModel):
    id: int
    owner_id: int
    repo_owner: str
    repo_name: str
    readme_text: Optional[str] = None
    project_understanding: Optional[dict[str, Any]] = None
    understanding_confirmed: bool = False
    webhook_secret: str
    plan_status: str
    status: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# Plan Schemas
class PlanNodeSchema(BaseModel):
    key: str = Field(..., min_length=1, max_length=50)
    title: str = Field(..., min_length=1, max_length=255)
    description: str = Field(default="")
    role: RoleEnum
    done_criteria: str = Field(default="")
    path_hints: list[str] = Field(default_factory=list)
    depends_on: list[str] = Field(default_factory=list)

    @model_validator(mode="before")
    @classmethod
    def normalize_dependencies(cls, data: Any):
        if isinstance(data, dict):
            if "dependencies" in data and "depends_on" not in data:
                data["depends_on"] = data["dependencies"]
        return data


class PlanSchema(BaseModel):
    nodes: list[PlanNodeSchema]


class PlanApproveResponse(BaseModel):
    message: str = "Plan approved and tree activated"
    project_id: int
    nodes_created: int
    edges_created: int
    plan_status: str = "approved"


# Tree & Node Schemas
class EdgeSchema(BaseModel):
    id: int
    project_id: int
    from_node: int
    to_node: int
    state: str

    model_config = ConfigDict(from_attributes=True)


class NodeSchema(BaseModel):
    id: int
    project_id: int
    key: str
    title: str
    description: str
    role: str
    done_criteria: str
    path_hints: list[str] = Field(default_factory=list)
    status: str
    parent_node_id: Optional[int] = None
    owner_id: Optional[int] = None
    done_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class ProgressSchema(BaseModel):
    done: int
    total: int
    percentage: float


class TreeResponse(BaseModel):
    project_id: int
    nodes: list[NodeSchema]
    edges: list[EdgeSchema]
    progress: ProgressSchema
    last_event_id: int


class UnderstandingRefineRequest(BaseModel):
    user_feedback: str = Field(..., min_length=1)


class ConfirmUnderstandingRequest(BaseModel):
    user_feedback: Optional[str] = None
    roles: list[RoleEnum] = Field(default_factory=list)


class ConfirmUnderstandingResponse(BaseModel):
    project_id: int
    understanding: dict[str, Any]
    initial_node: NodeSchema
    tree: TreeResponse


class AdvanceNodeResponse(BaseModel):
    completed_node: NodeSchema
    new_nodes: list[NodeSchema]
    new_edges: list[EdgeSchema]
    project_complete: bool
    tree: TreeResponse


class MatchedCommitDetail(BaseModel):
    commit_id: int
    sha: str
    message: str
    author_login: Optional[str] = None
    confidence: float
    method: str


class NodeOwnerInfo(BaseModel):
    id: int
    username: str
    avatar_url: Optional[str] = None


class AIDecisionInfo(BaseModel):
    verdict: str
    confidence: float
    reason: str


class NodeDetailResponse(BaseModel):
    node: NodeSchema
    title: str
    role: str
    status: str
    done_criteria: str
    owner: Optional[NodeOwnerInfo] = None
    commits: list[MatchedCommitDetail] = Field(default_factory=list)
    latest_ai_decision: Optional[AIDecisionInfo] = None


# Notification Schemas
class NotificationResponse(BaseModel):
    id: int
    user_id: int
    project_id: int
    message: str
    node_id: Optional[int] = None
    is_read: bool
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


# Share Link & Viewer Schemas
class ShareLinkResponse(BaseModel):
    id: int
    project_id: int
    token: str
    revoked: bool
    created_at: datetime
    share_url: str

    model_config = ConfigDict(from_attributes=True)


class ProjectInviteCreate(BaseModel):
    type: Literal["username", "link", "mentor"]
    github_username: Optional[str] = Field(default=None, min_length=1, max_length=39)
    role: Optional[RoleEnum] = None
    expires_in: Literal["24h", "7d", "30d"] = "7d"
    max_uses: int = Field(default=5, ge=1, le=8)

    @model_validator(mode="after")
    def validate_invite(self):
        if self.type == "username":
            if not self.github_username:
                raise ValueError("github_username is required for username invitations")
            if self.github_username.startswith("@"):
                self.github_username = self.github_username[1:]
            if not re.fullmatch(
                r"[A-Za-z0-9](?:[A-Za-z0-9]|-(?=[A-Za-z0-9])){0,38}",
                self.github_username,
            ):
                raise ValueError("github_username is invalid")
        elif self.github_username is not None:
            raise ValueError("github_username is only valid for username invitations")
        return self


class ProjectInviteResponse(BaseModel):
    id: int
    project_id: int
    type: Literal["username", "link", "mentor"]
    github_username: Optional[str] = None
    role: Optional[str] = None
    token: str
    status: Literal["pending", "accepted", "expired", "revoked"]
    created_at: datetime
    expires_at: datetime
    max_uses: Optional[int] = None
    uses_count: int = 0
    invited_by_username: str
    avatar_url: Optional[str] = None
    last_sent_at: Optional[datetime] = None


class InviteProjectResponse(BaseModel):
    id: int
    repo_owner: str
    repo_name: str
    plan_status: str
    status: str

    model_config = ConfigDict(from_attributes=True)


class InviteDetailsResponse(BaseModel):
    invite: ProjectInviteResponse
    project: InviteProjectResponse
    invited_by: str


class InviteAcceptRequest(BaseModel):
    role: Optional[RoleEnum] = None


class ViewerProjectInfo(BaseModel):
    id: int
    repo_owner: str
    repo_name: str
    plan_status: str
    status: str

    model_config = ConfigDict(from_attributes=True)


class ViewerTreeResponse(BaseModel):
    project: ViewerProjectInfo
    nodes: list[NodeSchema]
    edges: list[EdgeSchema]
