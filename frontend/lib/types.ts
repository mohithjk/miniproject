export type User = {
  id: number;
  github_id: number | null;
  google_id?: string | null;
  email?: string | null;
  auth_provider?: string;
  account_role?: "student" | "mentor" | string;
  username: string;
  avatar_url: string | null;
};

export type AuthResponse = {
  access_token: string;
  token_type: string;
  user: User;
  redirect_to?: string | null;
  role?: "student" | "mentor" | null;
};

export type ProjectUnderstanding = {
  summary: string;
  already_built: string[];
  remaining_goals: string[];
  suggested_roles: Role[];
  confirmed_roles?: Role[];
};

export type PendingPivotPrompt = {
  detected_summary: string;
  question_for_user: string;
  confidence?: number;
};

// Keep the project type limited to fields the dashboard actually displays.
export type Project = {
  id: number;
  owner_id?: number;
  repo_owner: string;
  repo_name: string;
  plan_status: string;
  status: string;
  created_at: string;
  project_understanding?: ProjectUnderstanding | null;
  understanding_confirmed?: boolean;
  pending_pivot_prompt?: PendingPivotPrompt | null;
  summary_confirmed?: boolean;
  summary_status?: "pending_confirmation" | "confirmed" | "out_of_date";
  confirmed_by?: string | null;
  confirmed_at?: string | null;
};

export type GithubRepo = {
  id: number;
  name: string;
  full_name: string;
  owner: string;
  description: string;
  private: boolean;
  default_branch: string;
  html_url: string;
  language: string | null;
  updated_at: string | null;
  connected_project_id: number | null;
};

export type SummaryConfidence = "high" | "medium" | "low";

export type RoleWorkItems = {
  frontend: string[];
  backend: string[];
  ai_ml: string[];
  security: string[];
  devops: string[];
};

export type UncertainItem = {
  id: string;
  question: string;
  assumption: string;
  user_answer?: string;
};

export type ReadmeSummary = {
  id: number;
  project_id: number;
  version: number;
  project_name: string;
  purpose: string;
  problem_solved: string;
  features: string[];
  tech_stack: {
    languages: string[];
    frameworks: string[];
    tools: string[];
    databases?: string[];
  };
  work_by_role: RoleWorkItems;
  uncertain_items: UncertainItem[];
  confidence: SummaryConfidence;
  confidence_reason: string;
  readme_raw?: string;
  readme_last_updated?: string;
  is_truncated?: boolean;
  is_empty?: boolean;
  detected_language?: string;
  edited_by_user?: boolean;
  edited_sections?: Record<string, boolean>;
  created_at: string;
};

export type SummaryVersion = {
  version: number;
  created_at: string;
  summary: ReadmeSummary;
  notes?: string;
};

export type InviteType = "username" | "link" | "mentor";

export type ProjectInvite = {
  id: number;
  project_id: number;
  type: InviteType;
  github_username?: string | null;
  role?: Role | null;
  token: string;
  status: "pending" | "accepted" | "expired" | "revoked";
  created_at: string;
  expires_at: string;
  max_uses?: number;
  uses_count?: number;
  invited_by_username: string;
  avatar_url?: string | null;
  last_sent_at?: string;
};

export type Role = "frontend" | "backend" | "ai_ml" | "security" | "devops";

export type PlanNode = {
  key: string;
  title: string;
  description: string;
  role: Role;
  done_criteria: string;
  path_hints: string[];
  depends_on: string[];
};

export type Plan = {
  nodes: PlanNode[];
};

export type Member = {
  id: number;
  project_id: number;
  user_id: number;
  role: Role;
  username: string | null;
};

export type TreeNode = {
  id: number;
  project_id: number;
  key: string;
  title: string;
  description: string;
  role: Role;
  done_criteria: string;
  path_hints: string[];
  node_type?: "task" | "pivot" | string;
  status: "locked" | "ready" | "in_progress" | "done" | "archived";
  parent_node_id?: number | null;
  owner_id: number | null;
  owner_username?: string | null;
  done_at: string | null;
};

export type TreeEdge = {
  id: number;
  project_id: number;
  from_node: number;
  to_node: number;
  state: "hidden" | "dotted" | "solid";
};

export type ProjectTree = {
  project_id: number;
  nodes: TreeNode[];
  edges: TreeEdge[];
  progress: {
    done: number;
    total: number;
    percentage: number;
  };
  last_event_id: number;
};

export type NextWorkRecommendation = {
  node_key: string | null;
  reason: string;
  suggested_steps: string[];
};

export type ConfirmUnderstandingResponse = {
  project_id: number;
  understanding: ProjectUnderstanding;
  initial_node: TreeNode;
  tree: ProjectTree;
};

export type AdvanceNodeResponse = {
  completed_node: TreeNode;
  new_nodes: TreeNode[];
  new_edges: TreeEdge[];
  project_complete: boolean;
  tree: ProjectTree;
};

export type CheckIdeaChangeResponse = {
  change_detected: boolean;
  confidence: number;
  detected_summary: string;
  question_for_user: string;
  pending_pivot_prompt: PendingPivotPrompt | null;
};

export type ConfirmPivotResponse = {
  status: string;
  pivot_node?: TreeNode | null;
  initial_task_node?: TreeNode | null;
  understanding?: ProjectUnderstanding | null;
  tree?: ProjectTree | null;
};

export type CodeCheckItem = {
  name: string;
  status: "pass" | "fail" | "warn";
  detail: string;
};

export type VerifyNodePushResponse = {
  node_id: number;
  node_key: string;
  node_status: TreeNode["status"];
  passed: boolean;
  verdict: string;
  confidence: number;
  summary: string;
  checks: CodeCheckItem[];
  missing_items: string[];
  ci_status: {
    name?: string;
    status?: string;
    conclusion?: string | null;
    head_sha?: string;
    html_url?: string;
  } | null;
  commits_checked: {
    commit_id: number;
    sha: string;
    message: string;
    author_login: string | null;
    confidence: number;
    method: string;
  }[];
  ready_to_confirm: boolean;
};

export type NodeDetail = {
  node: TreeNode;
  title: string;
  role: Role;
  status: TreeNode["status"];
  done_criteria: string;
  owner: {
    id: number;
    username: string;
    avatar_url: string | null;
  } | null;
  commits: {
    commit_id: number;
    sha: string;
    message: string;
    author_login: string | null;
    confidence: number;
    method: string;
  }[];
  latest_ai_decision: {
    verdict: string;
    confidence: number;
    reason: string;
    passed?: boolean | null;
    checks?: CodeCheckItem[];
    missing_items?: string[];
    ci_status?: {
      name?: string;
      status?: string;
      conclusion?: string | null;
      html_url?: string;
    } | null;
  } | null;
};

export type NotificationItem = {
  id: number;
  user_id: number;
  project_id: number;
  message: string;
  node_id: number | null;
  is_read: boolean;
  created_at: string;
};

export type ShareLink = {
  id: number;
  project_id: number;
  token: string;
  revoked: boolean;
  created_at: string;
  share_url: string;
};

export type MemberSummary = {
  user_id: number;
  username: string;
  role: string;
  avatar_url: string | null;
};

export type ViewerTree = {
  project: {
    id: number;
    repo_owner: string;
    repo_name: string;
    plan_status: string;
    status: string;
  };
  nodes: TreeNode[];
  edges: TreeEdge[];
  members?: MemberSummary[];
};

export type MentorTaskSummary = {
  id: number;
  key: string;
  title: string;
  role: Role | string;
  status: TreeNode["status"] | string;
  owner_username?: string | null;
  done_at?: string | null;
};

export type MentorProjectCard = {
  project_id: number;
  repo_owner: string;
  repo_name: string;
  status: string;
  plan_status: string;
  share_token?: string | null;
  created_at: string;
  progress: {
    done: number;
    total: number;
    percentage: number;
  };
  members: MemberSummary[];
  active_tasks: MentorTaskSummary[];
  recent_completed: MentorTaskSummary[];
};

export type MentorNodeDetailSummary = {
  commits_count: number;
  latest_commit_message: string | null;
  latest_commit_sha: string | null;
  latest_ai_decision: {
    verdict: string;
    confidence: number;
    reason: string;
  } | null;
};

export type MentorProjectTree = {
  project: ViewerTree["project"];
  tree: ProjectTree;
  members: MemberSummary[];
  node_details: Record<string, MentorNodeDetailSummary>;
};
