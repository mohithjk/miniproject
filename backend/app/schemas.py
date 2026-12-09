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
    github_id: Optional[int] = None
    google_id: Optional[str] = None
    email: Optional[str] = None
    auth_provider: str = "github"
    account_role: str = "student"

    model_config = ConfigDict(from_attributes=True)


# Auth Schemas
class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    user: UserResponse
    redirect_to: Optional[str] = None
    role: Optional[str] = None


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

# Invitation Schemas
class InviteTypeEnum(str, Enum):
    username = "username"
    link = "link"
    mentor = "mentor"


class InviteCreate(BaseModel):
    type: InviteTypeEnum
    github_username: Optional[str] = Field(
        default=None,
        alias="githubUsername",
    )
    role: Optional[RoleEnum] = None
    expires_in: str = Field(default="7d", alias="expiresIn")
    max_uses: Optional[int] = Field(default=5, alias="maxUses")

    model_config = ConfigDict(populate_by_name=True)


class InviteResponse(BaseModel):
    id: int
    project_id: int
    type: str
    github_username: Optional[str] = None
    role: Optional[str] = None
    token: str
    status: str
    created_at: datetime
    expires_at: datetime
    max_uses: Optional[int] = None
    uses_count: int = 0
    invited_by_username: str
    avatar_url: Optional[str] = None
    last_sent_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class InviteProjectInfo(BaseModel):
    id: int
    owner_id: int
    repo_owner: str
    repo_name: str
    plan_status: str
    status: str
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class InviteDetailResponse(BaseModel):
    invite: InviteResponse
    project: InviteProjectInfo
    invited_by: str


class InviteAcceptRequest(BaseModel):
    role: Optional[RoleEnum] = None


class InviteAcceptResponse(BaseModel):
    project: InviteProjectInfo
    member: MemberResponse
    is_mentor: bool = False


class NodeOwnerUpdate(BaseModel):
    owner_id: Optional[int] = None


# Project Schemas
class ProjectCreate(BaseModel):
    repo_owner: str = Field(..., min_length=1, max_length=255, description="GitHub repository owner/organization")
    repo_name: str = Field(..., min_length=1, max_length=255, description="GitHub repository name")
    owner_role: RoleEnum = Field(default=RoleEnum.backend, description="Role assigned to project creator")


class GithubRepoResponse(BaseModel):
    id: int
    name: str
    full_name: str
    owner: str
    description: str = ""
    private: bool = False
    default_branch: str = "main"
    html_url: str = ""
    language: Optional[str] = None
    updated_at: Optional[str] = None
    connected_project_id: Optional[int] = None


class CreateGithubRepoProjectRequest(BaseModel):
    repo_name: str = Field(..., min_length=1, max_length=100, description="New GitHub repository name")
    description: str = Field(default="", max_length=350)
    private: bool = False
    owner_role: RoleEnum = Field(default=RoleEnum.backend, description="Role assigned to project creator")
    readme_content: str = Field(..., min_length=1, max_length=50000, description="Initial README.md used to build the project plan")

    @model_validator(mode="after")
    def validate_repo_name(self):
        cleaned = self.repo_name.strip()
        if not re.fullmatch(r"[A-Za-z0-9._-]{1,100}", cleaned) or cleaned in {".", ".."}:
            raise ValueError("Repository name may only contain letters, numbers, hyphens, underscores, and dots.")
        self.repo_name = cleaned
        if not self.readme_content.strip():
            raise ValueError("README content is required to generate your project plan.")
        return self


class ProjectResponse(BaseModel):
    id: int
    owner_id: int
    repo_owner: str
    repo_name: str
    readme_text: Optional[str] = None
    project_understanding: Optional[dict[str, Any]] = None
    understanding_confirmed: bool = False
    pending_pivot_prompt: Optional[dict[str, Any]] = None
    plan_status: str
    status: str
    summary_confirmed: bool = False
    summary_status: str = "pending_confirmation"
    confirmed_by: Optional[str] = None
    confirmed_at: Optional[datetime] = None
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class ProjectOwnerResponse(ProjectResponse):
    webhook_secret: str


# README Summary Schemas
class TechStackSchema(BaseModel):
    languages: list[str] = Field(default_factory=list)
    frameworks: list[str] = Field(default_factory=list)
    tools: list[str] = Field(default_factory=list)
    databases: list[str] = Field(default_factory=list)


class RoleWorkItemsSchema(BaseModel):
    frontend: list[str] = Field(default_factory=list)
    backend: list[str] = Field(default_factory=list)
    ai_ml: list[str] = Field(default_factory=list)
    security: list[str] = Field(default_factory=list)
    devops: list[str] = Field(default_factory=list)


class UncertainItemSchema(BaseModel):
    id: str
    question: str
    assumption: str
    user_answer: Optional[str] = None


class ReadmeSummaryResponse(BaseModel):
    id: int
    project_id: int
    version: int
    project_name: str
    purpose: str
    problem_solved: str
    features: list[str] = Field(default_factory=list)
    tech_stack: TechStackSchema
    work_by_role: RoleWorkItemsSchema
    uncertain_items: list[UncertainItemSchema] = Field(default_factory=list)
    confidence: str
    confidence_reason: str
    readme_raw: Optional[str] = None
    readme_last_updated: Optional[str] = None
    is_truncated: bool = False
    is_empty: bool = False
    detected_language: Optional[str] = "English"
    edited_by_user: bool = False
    edited_sections: dict[str, bool] = Field(default_factory=dict)
    created_at: datetime

    model_config = ConfigDict(from_attributes=True)


class SummaryUpdateRequest(BaseModel):
    project_name: Optional[str] = None
    purpose: Optional[str] = None
    problem_solved: Optional[str] = None
    features: Optional[list[str]] = None
    tech_stack: Optional[TechStackSchema] = None
    work_by_role: Optional[RoleWorkItemsSchema] = None
    uncertain_items: Optional[list[UncertainItemSchema]] = None
    edited_sections: Optional[dict[str, bool]] = None


class SummaryRegenerateRequest(BaseModel):
    notes: str = Field(default="")


class SummaryConfirmResponse(BaseModel):
    project_id: int
    summary_status: str
    confirmed_by: str
    confirmed_at: datetime


class SummaryVersionResponse(BaseModel):
    version: int
    created_at: datetime
    summary: ReadmeSummaryResponse
    notes: Optional[str] = None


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
            updated = dict(data)
            if "dependencies" in updated and "depends_on" not in updated:
                updated["depends_on"] = updated["dependencies"]
            for field_name in ("path_hints", "depends_on"):
                val = updated.get(field_name)
                if val is None:
                    updated[field_name] = []
                elif isinstance(val, str):
                    updated[field_name] = [val.strip()] if val.strip() else []
            return updated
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
    node_type: str = "task"
    status: str
    parent_node_id: Optional[int] = None
    owner_id: Optional[int] = None
    owner_username: Optional[str] = None
    done_at: Optional[datetime] = None

    model_config = ConfigDict(from_attributes=True)


class MemberSummarySchema(BaseModel):
    user_id: int
    username: str
    role: str
    avatar_url: Optional[str] = None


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


class CheckIdeaChangeResponse(BaseModel):
    change_detected: bool
    confidence: float
    detected_summary: str
    question_for_user: str
    pending_pivot_prompt: Optional[dict[str, Any]] = None


class ConfirmPivotRequest(BaseModel):
    confirmed: bool
    change_summary: Optional[str] = None


class ConfirmPivotResponse(BaseModel):
    status: str
    pivot_node: Optional[NodeSchema] = None
    initial_task_node: Optional[NodeSchema] = None
    understanding: Optional[dict[str, Any]] = None
    tree: Optional[TreeResponse] = None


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


class CodeCheckItemSchema(BaseModel):
    name: str
    status: Literal["pass", "fail", "warn"] = "warn"
    detail: str = ""


class AIDecisionInfo(BaseModel):
    verdict: str
    confidence: float
    reason: str
    passed: Optional[bool] = None
    checks: list[CodeCheckItemSchema] = Field(default_factory=list)
    missing_items: list[str] = Field(default_factory=list)
    ci_status: Optional[dict[str, Any]] = None


class VerifyNodePushResponse(BaseModel):
    node_id: int
    node_key: str
    node_status: str
    passed: bool
    verdict: str
    confidence: float
    summary: str
    checks: list[CodeCheckItemSchema] = Field(default_factory=list)
    missing_items: list[str] = Field(default_factory=list)
    ci_status: Optional[dict[str, Any]] = None
    commits_checked: list[MatchedCommitDetail] = Field(default_factory=list)
    ready_to_confirm: bool = False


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
    members: list[MemberSummarySchema] = Field(default_factory=list)


# Mentor Dashboard Schemas
class MentorWatchRequest(BaseModel):
    token: str = Field(..., min_length=1)


class MentorTaskSummary(BaseModel):
    id: int
    key: str
    title: str
    role: str
    node_type: str = "task"
    status: str
    owner_username: Optional[str] = None
    done_at: Optional[datetime] = None


class MentorProjectCardResponse(BaseModel):
    project_id: int
    repo_owner: str
    repo_name: str
    status: str
    plan_status: str
    share_token: Optional[str] = None
    created_at: datetime
    progress: ProgressSchema
    members: list[MemberSummarySchema] = Field(default_factory=list)
    active_tasks: list[MentorTaskSummary] = Field(default_factory=list)
    recent_completed: list[MentorTaskSummary] = Field(default_factory=list)


class MentorNodeDetailSummary(BaseModel):
    commits_count: int = 0
    latest_commit_message: Optional[str] = None
    latest_commit_sha: Optional[str] = None
    latest_ai_decision: Optional[AIDecisionInfo] = None


class MentorProjectTreeResponse(BaseModel):
    project: ViewerProjectInfo
    tree: TreeResponse
    members: list[MemberSummarySchema] = Field(default_factory=list)
    node_details: dict[int, MentorNodeDetailSummary] = Field(default_factory=dict)
