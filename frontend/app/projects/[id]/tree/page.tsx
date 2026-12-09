"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import {
  AlertTriangle,
  ArrowLeft,
  Check,
  CheckCircle2,
  Clock3,
  Eye,
  FlaskConical,
  GitBranch,
  GitCommitHorizontal,
  RefreshCw,
  Sparkles,
  UsersRound,
  X,
  XCircle,
} from "lucide-react";
import { Brand } from "@/components/Brand";
import { DemoController } from "@/components/DemoController";
import { NotificationBell } from "@/components/NotificationBell";
import { ShareControls } from "@/components/ShareControls";
import { TreeCanvas } from "@/components/TreeCanvas";
import { ApiError, api, useMockData } from "@/lib/api";
import { getCurrentUser } from "@/lib/auth";
import { clearSession, getSessionUser } from "@/lib/session";
import type { Member, NextWorkRecommendation, NodeDetail, Project, ProjectTree, TreeNode, User } from "@/lib/types";

function formatConfidence(confidence: number) {
  return `${Math.round(confidence * 100)}%`;
}

export default function ProjectTreePage() {
  const params = useParams<{ id: string }>();
  const projectId = Number(params.id);
  const router = useRouter();
  const [user, setUser] = useState<User | null>(null);
  const [project, setProject] = useState<Project | null>(null);
  const [members, setMembers] = useState<Member[]>([]);
  const [tree, setTree] = useState<ProjectTree | null>(null);
  const [selectedNode, setSelectedNode] = useState<TreeNode | null>(null);
  const [detail, setDetail] = useState<NodeDetail | null>(null);
  const [loading, setLoading] = useState(true);
  const [detailLoading, setDetailLoading] = useState(false);
  const [nextWork, setNextWork] = useState<NextWorkRecommendation | null>(null);
  const [nextWorkLoading, setNextWorkLoading] = useState(false);
  const [testingPush, setTestingPush] = useState(false);
  const [testPushError, setTestPushError] = useState("");
  const [taskFilter, setTaskFilter] = useState<"all" | "mine">("all");
  const [confirming, setConfirming] = useState(false);
  const [assigningOwner, setAssigningOwner] = useState(false);
  const [pivotSummary, setPivotSummary] = useState("");
  const [pivotBusy, setPivotBusy] = useState(false);
  const [checkingIdea, setCheckingIdea] = useState(false);
  const [showPivotModal, setShowPivotModal] = useState(false);
  const [pivotError, setPivotError] = useState("");
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");
  const [ownerError, setOwnerError] = useState("");
  const [demoMode, setDemoMode] = useState(false);
  const demoModeRef = useRef(false);
  demoModeRef.current = demoMode;
  const polling = useRef(false);
  const selectedNodeId = useRef<number | null>(null);
  const returnFocus = useRef<HTMLElement | null>(null);
  const detailPanel = useRef<HTMLElement | null>(null);
  const closeButton = useRef<HTMLButtonElement | null>(null);

  const handleAuthError = useCallback((requestError: unknown) => {
    if (requestError instanceof ApiError && requestError.status === 401) {
      clearSession();
      router.replace("/login");
      return true;
    }
    return false;
  }, [router]);

  const loadNodeDetail = useCallback(async (nodeId: number) => {
    setDetailLoading(true);
    setDetail(null);
    try {
      const nodeDetail = await api.getNodeDetail(nodeId);
      setDetail(nodeDetail);
    } catch (requestError: unknown) {
      if (!handleAuthError(requestError)) {
        setPollError(requestError instanceof Error ? requestError.message : "Could not load this work item.");
      }
    } finally {
      setDetailLoading(false);
    }
  }, [handleAuthError]);

  const closeDetails = useCallback(() => {
    selectedNodeId.current = null;
    setSelectedNode(null);
    setDetail(null);
    setOwnerError("");
    setTestPushError("");
  }, []);

  const refreshTree = useCallback(async (includeDetail = false) => {
    if (polling.current) return;
    polling.current = true;
    try {
      const [nextTree, nextProject] = await Promise.all([
        api.getProjectTree(projectId),
        useMockData ? Promise.resolve(null) : api.getProject(projectId).catch(() => null),
      ]);
      setTree(nextTree);
      if (nextProject) {
        setProject(nextProject);
        if (nextProject.pending_pivot_prompt?.detected_summary) {
          setPivotSummary((prev) => prev || nextProject.pending_pivot_prompt?.detected_summary || "");
        }
      }
      setPollError("");
      if (includeDetail && selectedNodeId.current !== null) {
        const nextDetail = await api.getNodeDetail(selectedNodeId.current);
        setDetail(nextDetail);
      }
    } catch (requestError: unknown) {
      if (!handleAuthError(requestError)) {
        setPollError(requestError instanceof Error ? requestError.message : "Could not refresh the project tree.");
      }
    } finally {
      polling.current = false;
    }
  }, [handleAuthError, projectId]);

  useEffect(() => {
    const sessionUser = getSessionUser();
    if (!sessionUser) {
      router.replace("/login");
      return;
    }
    if (!Number.isInteger(projectId) || projectId < 1) {
      setError("That project link is not valid.");
      setLoading(false);
      return;
    }
    setUser(sessionUser);
  }, [projectId, router]);

  useEffect(() => {
    if (!user) return;
    let active = true;

    Promise.all([
      api.getProject(projectId),
      api.getProjectTree(projectId),
      api.getMembers(projectId).catch(() => []),
    ])
      .then(([projectDetails, projectTree, projectMembers]) => {
        if (!active) return;
        if (
          (useMockData && projectDetails.summary_confirmed === false)
          || (!useMockData && projectDetails.understanding_confirmed === false)
        ) {
          router.replace(`/projects/${projectId}/summary`);
          return;
        }
        setProject(projectDetails);
        if (projectDetails.pending_pivot_prompt?.detected_summary) {
          setPivotSummary(projectDetails.pending_pivot_prompt.detected_summary);
        }
        setTree(projectTree);
        setMembers(projectMembers);
        setError("");
        if (!useMockData) {
          setNextWorkLoading(true);
          void api.getNextWork(projectId)
            .then(setNextWork)
            .catch(() => setNextWork(null))
            .finally(() => setNextWorkLoading(false));
        }
      })
      .catch((requestError: unknown) => {
        if (!active) return;
        if (!handleAuthError(requestError)) {
          setError(requestError instanceof Error ? requestError.message : "Could not load this project's tree.");
        }
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    const interval = window.setInterval(() => {
      if (!demoModeRef.current) {
        void refreshTree(true);
      }
    }, 5000);

    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [handleAuthError, projectId, refreshTree, router, user]);

  useEffect(() => {
    if (!selectedNode) return;
    closeButton.current?.focus();

    function keepFocusInside(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeDetails();
        return;
      }

      if (event.key !== "Tab" || !detailPanel.current) return;
      const focusable = detailPanel.current.querySelectorAll<HTMLElement>(
        'button:not([disabled]), a[href], input:not([disabled]), select:not([disabled]), textarea:not([disabled]), [tabindex]:not([tabindex="-1"])',
      );
      if (focusable.length === 0) return;
      const first = focusable[0];
      const last = focusable[focusable.length - 1];
      if (event.shiftKey && document.activeElement === first) {
        event.preventDefault();
        last.focus();
      } else if (!event.shiftKey && document.activeElement === last) {
        event.preventDefault();
        first.focus();
      }
    }

    document.addEventListener("keydown", keepFocusInside);
    return () => {
      document.removeEventListener("keydown", keepFocusInside);
      returnFocus.current?.focus();
      returnFocus.current = null;
    };
  }, [selectedNode, closeDetails]);

  const selectNode = useCallback((node: TreeNode) => {
    if (document.activeElement instanceof HTMLElement) {
      returnFocus.current = document.activeElement;
    }
    selectedNodeId.current = node.id;
    setOwnerError("");
    setTestPushError("");
    setSelectedNode(node);
    void loadNodeDetail(node.id);
  }, [loadNodeDetail]);

  async function assignOwner(nextOwnerId: number | null) {
    if (!detail || assigningOwner) return;
    const currentOwnerId = detail.owner?.id ?? detail.node.owner_id ?? null;
    if (nextOwnerId === currentOwnerId) return;

    const targetNodeId = detail.node.id;
    setAssigningOwner(true);
    setOwnerError("");
    try {
      await api.updateNodeOwner(targetNodeId, nextOwnerId);
      const matchedMember = nextOwnerId === null
        ? null
        : members.find((member) => member.user_id === nextOwnerId) ?? null;
      const updatedOwner = nextOwnerId === null
        ? null
        : {
            id: nextOwnerId,
            username: matchedMember?.username ?? `Member ${nextOwnerId}`,
            avatar_url: null,
          };

      setDetail((current) =>
        current && current.node.id === targetNodeId
          ? {
              ...current,
              node: { ...current.node, owner_id: nextOwnerId },
              owner: updatedOwner,
            }
          : current,
      );
      setTree((current) =>
        current
          ? {
              ...current,
              nodes: current.nodes.map((node) =>
                node.id === targetNodeId ? { ...node, owner_id: nextOwnerId } : node,
              ),
            }
          : current,
      );
      await refreshTree(true);
    } catch (requestError: unknown) {
      if (!handleAuthError(requestError)) {
        setOwnerError(
          requestError instanceof Error
            ? requestError.message
            : "Could not update work item owner.",
        );
      }
    } finally {
      setAssigningOwner(false);
    }
  }

  async function verifyPushedCode() {
    if (!detail || testingPush) return;
    setTestingPush(true);
    setTestPushError("");
    try {
      await api.verifyNodePush(projectId, detail.node.id);
      const updatedDetail = await api.getNodeDetail(detail.node.id);
      setDetail(updatedDetail);
      await refreshTree(false);
    } catch (requestError: unknown) {
      if (!handleAuthError(requestError)) {
        setTestPushError(
          requestError instanceof Error
            ? requestError.message
            : "Could not sync GitHub push and test code right now.",
        );
      }
    } finally {
      setTestingPush(false);
    }
  }

  async function confirmCompletion() {
    if (!detail) return;
    setConfirming(true);
    setPollError("");
    try {
      if (!useMockData) {
        const res = await api.advanceNode(projectId, detail.node.id);
        setTree(res.tree);
        const updatedDetail = await api.getNodeDetail(detail.node.id);
        setDetail(updatedDetail);
        setNextWorkLoading(true);
        void api.getNextWork(projectId)
          .then(setNextWork)
          .catch(() => setNextWork(null))
          .finally(() => setNextWorkLoading(false));
      } else {
        await api.confirmNode(detail.node.id);
        await refreshTree(true);
      }
    } catch (requestError: unknown) {
      if (!handleAuthError(requestError)) {
        setPollError(requestError instanceof Error ? requestError.message : "Could not complete this work item.");
      }
    } finally {
      setConfirming(false);
    }
  }

  async function handleConfirmPivot(confirmed: boolean, summaryText?: string) {
    setPivotBusy(true);
    setPivotError("");
    try {
      const res = await api.confirmPivot(projectId, {
        confirmed,
        change_summary: confirmed ? (summaryText ?? pivotSummary).trim() : undefined,
      });
      if (res.tree) {
        setTree(res.tree);
      }
      setProject((prev) =>
        prev
          ? {
              ...prev,
              pending_pivot_prompt: null,
              project_understanding: res.understanding ?? prev.project_understanding,
            }
          : prev,
      );
      setShowPivotModal(false);
      if (confirmed) {
        setPivotSummary("");
        setNextWorkLoading(true);
        void api.getNextWork(projectId)
          .then(setNextWork)
          .catch(() => setNextWork(null))
          .finally(() => setNextWorkLoading(false));
      }
    } catch (requestError: unknown) {
      if (!handleAuthError(requestError)) {
        setPivotError(requestError instanceof Error ? requestError.message : "Could not update project idea.");
      }
    } finally {
      setPivotBusy(false);
    }
  }

  async function handleCheckIdeaChange() {
    setCheckingIdea(true);
    setPivotError("");
    try {
      const res = await api.checkIdeaChange(projectId);
      if (res.detected_summary) {
        setPivotSummary(res.detected_summary);
      }
      if (res.pending_pivot_prompt) {
        setProject((prev) => (prev ? { ...prev, pending_pivot_prompt: res.pending_pivot_prompt } : prev));
        setShowPivotModal(false);
      } else if (!res.change_detected) {
        setPivotError("No automatic README shift was detected, or type your new idea below.");
      }
    } catch (requestError: unknown) {
      if (!handleAuthError(requestError)) {
        setPivotError(requestError instanceof Error ? requestError.message : "Could not check repository README.");
      }
    } finally {
      setCheckingIdea(false);
    }
  }

  const isUserMentor = getCurrentUser()?.role === "mentor";
  const canAssignOwner = Boolean(!isUserMentor && !demoMode && user && project);

  const canConfirm = Boolean(
    !isUserMentor
    && detail
    && project
    && user
    && (project.owner_id === user.id || detail.node.owner_id === user.id)
    && (detail.status === "ready" || detail.status === "in_progress"),
  );
  const aiDecision = detail?.latest_ai_decision;
  const aiNeedsConfirmation = aiDecision?.verdict === "done" && aiDecision.confidence < 0.8;
  const codeTestPassed = aiDecision?.passed === true || aiDecision?.verdict === "done";
  const myActiveTasks = tree && user
    ? tree.nodes.filter(
        (n) =>
          (n.status === "ready" || n.status === "in_progress")
          && (n.owner_id === user.id || (n.owner_id === null && project?.owner_id === user.id)),
      )
    : [];
  const filteredTree: ProjectTree | null = tree
    ? taskFilter === "mine" && user
      ? (() => {
          const myNodeIds = new Set(
            tree.nodes
              .filter((n) => n.owner_id === user.id || n.node_type === "pivot")
              .map((n) => n.id),
          );
          return {
            ...tree,
            nodes: tree.nodes.filter((n) => myNodeIds.has(n.id)),
            edges: tree.edges.filter((e) => myNodeIds.has(e.from_node) && myNodeIds.has(e.to_node)),
          };
        })()
      : tree
    : null;

  return (
    <main className="tree-page">
      <header className="dashboard-header">
        <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
          <Brand />
          {isUserMentor && (
            <span className="view-only-badge" title="Logged in as Mentor">
              <Eye aria-hidden="true" size={12} />
              View only
            </span>
          )}
        </div>
        <nav aria-label="Project navigation" className="tree-nav">
          <Link className="back-link" href="/dashboard"><ArrowLeft aria-hidden="true" size={16} /> Projects</Link>
          {!isUserMentor && useMockData && (
            <Link aria-label="Project plan" className="back-link" href={`/projects/${projectId}/plan`}>
              <GitBranch aria-hidden="true" className="mobile-nav-icon" size={16} /><span>Plan</span>
            </Link>
          )}
          <Link aria-label="Project team" className="back-link" href={`/projects/${projectId}/members`}>
            <UsersRound aria-hidden="true" className="mobile-nav-icon" size={16} /><span>Team</span>
          </Link>
          {!isUserMentor && <ShareControls projectId={projectId} />}
          <NotificationBell />
        </nav>
      </header>

      <section className="tree-content">
        {loading ? (
          <div aria-live="polite" className="tree-loading">
            <span className="spinner reading-spinner" />
            <p>Growing your project tree...</p>
          </div>
        ) : error ? (
          <div className="tree-load-error" role="alert">
            <h1>We couldn&apos;t load this project.</h1>
            <p>{error}</p>
            <Link className="primary-button" href="/dashboard">Back to dashboard</Link>
          </div>
        ) : tree && project ? (
          <>
            <div className="tree-heading">
              <div>
                <p className="eyebrow">{project.repo_owner}/{project.repo_name}</p>
                <h1>Watch your canopy grow.</h1>
                <p>Each branch is a piece of work. Finish a step and the next teammate can begin.</p>
              </div>
              <div className="tree-heading-actions">
                {!isUserMentor && !useMockData && (
                  <button
                    aria-label="Update project idea"
                    className="update-idea-button"
                    onClick={() => {
                      setPivotError("");
                      setPivotSummary(project.pending_pivot_prompt?.detected_summary ?? "");
                      setShowPivotModal(true);
                    }}
                    type="button"
                  >
                    <GitBranch aria-hidden="true" size={15} />
                    <span>Update Idea</span>
                  </button>
                )}
                <button
                  aria-label="Play demo simulation"
                  className="demo-toggle-button"
                  onClick={() => setDemoMode(true)}
                  type="button"
                >
                  <Sparkles aria-hidden="true" size={15} />
                  <span>Play demo</span>
                </button>
                <button
                  aria-label="Refresh project tree"
                  className="refresh-button"
                  onClick={() => void refreshTree(true)}
                  title="Refresh now"
                  type="button"
                >
                  <RefreshCw aria-hidden="true" size={16} /> <span>Refresh</span>
                </button>
              </div>
            </div>

            {demoMode && (
              <DemoController
                isActive={demoMode}
                onClose={() => {
                  setDemoMode(false);
                  void refreshTree(true);
                }}
                onSelectNode={(node, nodeDetail) => {
                  setSelectedNode(node);
                  setDetail(nodeDetail);
                  selectedNodeId.current = node.id;
                }}
                onUpdateTree={(updatedTree) => {
                  setTree(updatedTree);
                }}
                projectId={projectId}
              />
            )}

            {project.pending_pivot_prompt && !isUserMentor && (
              <section aria-label="Detected project idea change" className="pivot-banner" role="region">
                <div className="pivot-banner-copy">
                  <p className="eyebrow">Idea shift detected</p>
                  <h2>{project.pending_pivot_prompt.question_for_user}</h2>
                  <p>{project.pending_pivot_prompt.detected_summary}</p>
                </div>
                <div className="pivot-banner-form">
                  <label className="sr-only" htmlFor="pivot-banner-summary">
                    Edit pivot summary
                  </label>
                  <input
                    id="pivot-banner-summary"
                    onChange={(event) => setPivotSummary(event.target.value)}
                    placeholder="Describe the updated project direction..."
                    type="text"
                    value={pivotSummary}
                  />
                  <div className="pivot-banner-actions">
                    <button
                      className="primary-button"
                      disabled={pivotBusy || !pivotSummary.trim()}
                      onClick={() => void handleConfirmPivot(true)}
                      type="button"
                    >
                      {pivotBusy ? "Updating tree..." : "Yes, Update Idea"}
                    </button>
                    <button
                      className="secondary-button"
                      disabled={pivotBusy}
                      onClick={() => void handleConfirmPivot(false)}
                      type="button"
                    >
                      No, Keep Current Plan
                    </button>
                  </div>
                  {pivotError && (
                    <p className="error-message" role="alert">{pivotError}</p>
                  )}
                </div>
              </section>
            )}

            <div className="tree-progress-card">
              <div className="tree-progress-copy">
                <span className="tree-progress-number">{tree.progress.percentage}%</span>
                <span><strong>{tree.progress.done} of {tree.progress.total}</strong> work items complete</span>
              </div>
              <div aria-label={`${tree.progress.percentage}% complete`} className="progress-track" role="progressbar" aria-valuenow={tree.progress.percentage} aria-valuemin={0} aria-valuemax={100}>
                <span style={{ width: `${Math.min(100, Math.max(0, tree.progress.percentage))}%` }} />
              </div>
              <span className="polling-label"><Clock3 aria-hidden="true" size={13} /> Live updates every 5 seconds</span>
            </div>

            {!useMockData && (
              <div className="ai-next-work-card">
                <div>
                  <p className="eyebrow">AI next step</p>
                  {nextWorkLoading ? (
                    <p>Asking AI what should happen next...</p>
                  ) : nextWork ? (
                    <>
                      <h2>{nextWork.node_key ? `Work on ${nextWork.node_key}` : "No node currently recommended"}</h2>
                      <p>{nextWork.reason}</p>
                      {nextWork.suggested_steps.length > 0 && (
                        <ul>
                          {nextWork.suggested_steps.map((step) => <li key={step}>{step}</li>)}
                        </ul>
                      )}
                    </>
                  ) : (
                    <p>AI could not produce a recommendation right now.</p>
                  )}
                </div>
              </div>
            )}

            {tree.nodes.length > 0 && tree.nodes.every((n) => n.status === "done") && (
              <div className="tree-complete-banner" role="status">
                <strong>All project goals complete!</strong> Every task on this tree is finished.
              </div>
            )}

            {!isUserMentor && (
              <div className="role-tasks-bar">
                <div className="role-filter-pills" role="group" aria-label="Filter flowchart tasks">
                  <button
                    className={`role-filter-pill ${taskFilter === "all" ? "active" : ""}`}
                    onClick={() => setTaskFilter("all")}
                    type="button"
                  >
                    All team tasks ({tree.nodes.filter((n) => n.status !== "archived").length})
                  </button>
                  <button
                    className={`role-filter-pill ${taskFilter === "mine" ? "active" : ""}`}
                    onClick={() => setTaskFilter("mine")}
                    type="button"
                  >
                    My assigned tasks ({myActiveTasks.length} active)
                  </button>
                </div>
                {myActiveTasks.length > 0 && (
                  <div className="my-task-quick-links">
                    <span>Your turn:</span>
                    {myActiveTasks.map((task) => (
                      <button
                        className="my-task-chip"
                        key={task.id}
                        onClick={() => selectNode(task)}
                        type="button"
                      >
                        {task.key}: {task.title}
                      </button>
                    ))}
                  </div>
                )}
              </div>
            )}

            <div className="tree-workspace">
              <TreeCanvas onSelectNode={selectNode} pollError={pollError} tree={filteredTree ?? tree} />
            </div>

            {selectedNode && (
              <>
                <button aria-label="Close work item details" className="detail-backdrop" onClick={closeDetails} type="button" />
                <aside
                  aria-label="Work item details"
                  aria-modal="true"
                  className="node-detail-panel"
                  ref={detailPanel}
                  role="dialog"
                >
                  <div className="detail-header">
                    <div>
                      <p className="eyebrow">{detail?.node.key ?? selectedNode.key} · {detail?.role ?? selectedNode.role.replace("_", " / ")}</p>
                      <h2>{detail?.title ?? selectedNode.title}</h2>
                    </div>
                    <button
                      aria-label="Close details"
                      className="icon-button"
                      onClick={closeDetails}
                      ref={closeButton}
                      type="button"
                    >
                      <X aria-hidden="true" size={19} />
                    </button>
                  </div>

                  {detailLoading ? (
                    <div aria-live="polite" className="detail-loading"><span className="spinner reading-spinner" /> Loading work item...</div>
                  ) : detail ? (
                    <div className="detail-body">
                      <span className={`detail-status detail-status-${detail.status}`}>{detail.status.replace("_", " ")}</span>
                      <section>
                        <h3>{detail.node.node_type === "pivot" ? "Pivot summary" : "Description"}</h3>
                        <p>{detail.node.description || "No description provided."}</p>
                      </section>
                      {detail.node.node_type === "pivot" ? (
                        <>
                          {detail.node.done_at && (
                            <section>
                              <h3>Pivot timestamp</h3>
                              <p>{new Date(detail.node.done_at).toLocaleString()}</p>
                            </section>
                          )}
                          {project.project_understanding && (
                            <section>
                              <h3>Updated project understanding</h3>
                              <p>{project.project_understanding.summary}</p>
                            </section>
                          )}
                        </>
                      ) : (
                        <section>
                          <h3>Done criteria</h3>
                          <p>{detail.done_criteria || "No done criteria provided."}</p>
                        </section>
                      )}
                      <section>
                        <h3>Owner</h3>
                        {canAssignOwner ? (
                          <>
                            <label className="sr-only" htmlFor="node-owner-select">
                              Work item owner
                            </label>
                            <select
                              aria-busy={assigningOwner}
                              className="form-control"
                              disabled={assigningOwner}
                              id="node-owner-select"
                              onChange={(event) => {
                                const raw = event.target.value;
                                void assignOwner(raw === "" ? null : Number(raw));
                              }}
                              value={detail.owner ? String(detail.owner.id) : detail.node.owner_id ? String(detail.node.owner_id) : ""}
                            >
                              <option value="">Unassigned</option>
                              {detail.owner && !members.some((member) => member.user_id === detail.owner?.id) && (
                                <option value={String(detail.owner.id)}>{detail.owner.username}</option>
                              )}
                              {members.map((member) => (
                                <option key={member.user_id} value={String(member.user_id)}>
                                  {member.username ?? `Member ${member.user_id}`} ({member.role.replace("_", " / ")})
                                </option>
                              ))}
                            </select>
                            {assigningOwner && <p className="confirm-owner-note">Updating owner...</p>}
                            {ownerError && (
                              <p className="error-message" role="alert">
                                {ownerError}
                              </p>
                            )}
                          </>
                        ) : (
                          <p>{detail.owner?.username ?? "Unassigned"}</p>
                        )}
                      </section>
                      <section>
                        <h3>Commits ({detail.commits.length})</h3>
                        {detail.commits.length ? (
                          <ul className="commit-list">
                            {detail.commits.map((commit) => (
                              <li key={commit.commit_id}>
                                <GitCommitHorizontal aria-hidden="true" size={15} />
                                <div>
                                  <p>{commit.message || "Commit"}</p>
                                  <span>{commit.author_login ?? "Unknown author"} · {commit.sha.slice(0, 7)} · {commit.method} ({formatConfidence(commit.confidence)})</span>
                                </div>
                              </li>
                            ))}
                          </ul>
                        ) : <p>No matched commits yet.</p>}
                      </section>
                      <section>
                        <h3>Code test &amp; AI verification</h3>
                        {aiDecision ? (
                          <div
                            className={`ai-decision${
                              codeTestPassed
                                ? " ai-decision-passed"
                                : aiNeedsConfirmation
                                  ? " ai-decision-prompt"
                                  : " ai-decision-failed"
                            }`}
                          >
                            <strong>
                              {codeTestPassed
                                ? `Tests passed (${formatConfidence(aiDecision.confidence)}) — Ready to confirm`
                                : `Needs fixes before confirming (${formatConfidence(aiDecision.confidence)})`}
                            </strong>
                            <p>{aiDecision.reason || "No explanation provided."}</p>
                            {aiDecision.ci_status?.conclusion && (
                              <p className="ci-status-line">
                                GitHub Actions ({aiDecision.ci_status.name || "CI"}):{" "}
                                <strong>{aiDecision.ci_status.conclusion}</strong>
                              </p>
                            )}
                            {aiDecision.checks && aiDecision.checks.length > 0 && (
                              <ul className="code-check-list">
                                {aiDecision.checks.map((chk, idx) => (
                                  <li className={`code-check-item check-${chk.status}`} key={`${chk.name}-${idx}`}>
                                    {chk.status === "pass" ? (
                                      <CheckCircle2 aria-hidden="true" size={14} />
                                    ) : chk.status === "fail" ? (
                                      <XCircle aria-hidden="true" size={14} />
                                    ) : (
                                      <AlertTriangle aria-hidden="true" size={14} />
                                    )}
                                    <div>
                                      <strong>{chk.name}</strong>
                                      {chk.detail && <span>{chk.detail}</span>}
                                    </div>
                                  </li>
                                ))}
                              </ul>
                            )}
                            {aiDecision.missing_items && aiDecision.missing_items.length > 0 && (
                              <div className="missing-items-box">
                                <strong>Still needed before confirming:</strong>
                                <ul>
                                  {aiDecision.missing_items.map((item) => (
                                    <li key={item}>{item}</li>
                                  ))}
                                </ul>
                              </div>
                            )}
                          </div>
                        ) : (
                          <p>Push your code to GitHub, then click below to test it before confirming.</p>
                        )}
                        {testPushError && (
                          <p className="error-message" role="alert" style={{ marginTop: "8px" }}>
                            {testPushError}
                          </p>
                        )}
                      </section>
                      {!isUserMentor && (detail.status === "ready" || detail.status === "in_progress") && (
                        <div className="node-workflow-actions">
                          <button
                            className={codeTestPassed ? "secondary-button confirm-button" : "primary-button confirm-button"}
                            disabled={testingPush || confirming}
                            onClick={() => void verifyPushedCode()}
                            type="button"
                          >
                            <FlaskConical aria-hidden="true" size={16} />
                            {testingPush
                              ? "Syncing GitHub push & testing code..."
                              : aiDecision
                                ? "Re-test Latest GitHub Push"
                                : "Check Push & Test Code"}
                          </button>

                          {canConfirm && (
                            <button
                              className={codeTestPassed ? "primary-button confirm-button" : "secondary-button confirm-button"}
                              disabled={confirming || testingPush}
                              onClick={confirmCompletion}
                              type="button"
                            >
                              <Check aria-hidden="true" size={17} />
                              {useMockData
                                ? confirming ? "Confirming..." : "Confirm completion"
                                : confirming
                                  ? "Running next flowchart step..."
                                  : codeTestPassed
                                    ? "Confirm & Run Next Step"
                                    : "Confirm & Run Next Anyway"}
                            </button>
                          )}
                        </div>
                      )}
                      {!canConfirm && !isUserMentor && aiNeedsConfirmation && (
                        <p className="confirm-owner-note">Only this work item&apos;s owner or the project owner can confirm completion.</p>
                      )}
                      {isUserMentor && (
                        <p className="confirm-owner-note">Viewing as mentor (view-only mode).</p>
                      )}
                    </div>
                  ) : (
                    <p className="error-message" role="alert">{pollError || "Could not load work item details."}</p>
                  )}
                </aside>
              </>
            )}
            {showPivotModal && !isUserMentor && (
              <>
                <button
                  aria-label="Close update idea modal"
                  className="pivot-modal-backdrop"
                  onClick={() => setShowPivotModal(false)}
                  type="button"
                />
                <section
                  aria-label="Update project idea"
                  aria-modal="true"
                  className="pivot-modal"
                  role="dialog"
                >
                  <header className="detail-header">
                    <div>
                      <p className="eyebrow">Pivot checkpoint</p>
                      <h2>Update project idea</h2>
                    </div>
                    <button
                      aria-label="Close modal"
                      className="icon-button"
                      onClick={() => setShowPivotModal(false)}
                      type="button"
                    >
                      <X aria-hidden="true" size={19} />
                    </button>
                  </header>
                  <p className="understanding-hint">
                    Completed tasks stay preserved. Active unfinished tasks will be archived, a circular pivot checkpoint will be added, and the AI will generate the first new step.
                  </p>
                  <div className="understanding-feedback">
                    <label htmlFor="manual-pivot-summary">What changed in your project idea?</label>
                    <textarea
                      id="manual-pivot-summary"
                      onChange={(event) => setPivotSummary(event.target.value)}
                      placeholder="Example: Pivoting from REST API to real-time WebSocket chat with Redis pub/sub..."
                      rows={3}
                      value={pivotSummary}
                    />
                  </div>
                  {pivotError && (
                    <p className="error-message" role="alert">{pivotError}</p>
                  )}
                  <footer className="pivot-modal-actions">
                    <button
                      className="secondary-button"
                      disabled={checkingIdea || pivotBusy}
                      onClick={() => void handleCheckIdeaChange()}
                      type="button"
                    >
                      {checkingIdea ? "Checking README..." : "Detect from README"}
                    </button>
                    <button
                      className="primary-button"
                      disabled={pivotBusy || !pivotSummary.trim()}
                      onClick={() => void handleConfirmPivot(true)}
                      type="button"
                    >
                      {pivotBusy ? "Updating tree..." : "Yes, Update Idea"}
                    </button>
                  </footer>
                </section>
              </>
            )}
          </>
        ) : null}
      </section>
    </main>
  );
}
