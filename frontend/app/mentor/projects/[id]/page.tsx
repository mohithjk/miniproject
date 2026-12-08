"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { ArrowLeft, Clock3, Eye, GitCommitHorizontal, RefreshCw, UsersRound, X } from "lucide-react";
import { Brand } from "@/components/Brand";
import { TreeCanvas } from "@/components/TreeCanvas";
import { ApiError, api, useMockData } from "@/lib/api";
import { getCurrentUser } from "@/lib/auth";
import { clearSession } from "@/lib/session";
import type { MentorProjectTree, TreeNode } from "@/lib/types";

function formatRoleLabel(role: string) {
  return role === "ai_ml" ? "AI / ML" : role.replace("_", " ");
}

export default function MentorProjectViewPage() {
  const params = useParams<{ id: string }>();
  const projectId = Number(params.id);
  const router = useRouter();

  const [data, setData] = useState<MentorProjectTree | null>(null);
  const [selectedNode, setSelectedNode] = useState<TreeNode | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [pollError, setPollError] = useState("");

  const polling = useRef(false);
  const returnFocus = useRef<HTMLElement | null>(null);
  const detailPanel = useRef<HTMLElement | null>(null);
  const closeButton = useRef<HTMLButtonElement | null>(null);

  const closeDetails = useCallback(() => setSelectedNode(null), []);

  const loadMentorTree = useCallback(async (isPoll = false) => {
    if (!Number.isInteger(projectId) || projectId < 1) {
      setError("Invalid project link.");
      setLoading(false);
      return;
    }
    if (polling.current) return;
    polling.current = true;
    try {
      const response = await api.getMentorProjectTree(projectId);
      setData(response);
      setSelectedNode((prev) =>
        prev ? response.tree.nodes.find((n) => n.id === prev.id) ?? null : null,
      );
      setError("");
      setPollError("");
    } catch (loadErr: unknown) {
      if (loadErr instanceof ApiError && loadErr.status === 401) {
        if (useMockData) window.localStorage.removeItem("codecanopy.mock-user");
        else clearSession();
        router.replace("/login");
        return;
      }
      const message = loadErr instanceof Error ? loadErr.message : "Could not load project tree.";
      if (isPoll) setPollError(message);
      else setError(message);
    } finally {
      setLoading(false);
      polling.current = false;
    }
  }, [projectId, router]);

  useEffect(() => {
    const current = getCurrentUser();
    if (!current) {
      router.replace("/login");
      return;
    }
    if (current.role !== "mentor") {
      router.replace(`/projects/${projectId}/tree`);
      return;
    }
    void loadMentorTree(false);
    const interval = window.setInterval(() => void loadMentorTree(true), 5000);
    return () => window.clearInterval(interval);
  }, [loadMentorTree, projectId, router]);

  useEffect(() => {
    if (!selectedNode) return;
    closeButton.current?.focus();
    function handleKey(event: KeyboardEvent) {
      if (event.key === "Escape") {
        event.preventDefault();
        closeDetails();
      }
    }
    document.addEventListener("keydown", handleKey);
    return () => {
      document.removeEventListener("keydown", handleKey);
      returnFocus.current?.focus();
      returnFocus.current = null;
    };
  }, [closeDetails, selectedNode]);

  const selectNode = useCallback((node: TreeNode) => {
    if (document.activeElement instanceof HTMLElement) {
      returnFocus.current = document.activeElement;
    }
    setSelectedNode(node);
  }, []);

  const selectedDetail = selectedNode && data ? data.node_details[String(selectedNode.id)] : undefined;

  return (
    <main className="tree-page viewer-page">
      <header className="dashboard-header">
        <div style={{ display: "flex", alignItems: "center", gap: "12px" }}>
          <Brand />
          <span className="view-only-badge">
            <Eye aria-hidden="true" size={12} />
            Mentor · View only
          </span>
        </div>
        <nav aria-label="Mentor navigation" className="tree-nav">
          <Link className="back-link" href="/mentor">
            <ArrowLeft aria-hidden="true" size={16} /> Watched projects
          </Link>
        </nav>
      </header>

      <section className="tree-content">
        {loading ? (
          <div aria-live="polite" className="tree-loading">
            <span className="spinner reading-spinner" />
            <p>Loading read-only project view...</p>
          </div>
        ) : error && !data ? (
          <div className="tree-load-error" role="alert">
            <h1>Could not open this project.</h1>
            <p>{error}</p>
            <Link className="primary-button" href="/mentor">Back to Mentor Dashboard</Link>
          </div>
        ) : data ? (
          <>
            <div className="tree-heading">
              <div>
                <p className="eyebrow">{data.project.repo_owner}/{data.project.repo_name}</p>
                <h1>Team canopy (view only).</h1>
                <p>Hover over any node to see what has been done and who is working on each task.</p>
              </div>
              <div className="tree-heading-actions">
                <span className="viewer-mode viewer-heading-mode">
                  <Eye aria-hidden="true" size={15} /> Read-only
                </span>
                <button
                  aria-label="Refresh read-only tree"
                  className="refresh-button"
                  onClick={() => void loadMentorTree(true)}
                  type="button"
                >
                  <RefreshCw aria-hidden="true" size={16} /> <span>Refresh</span>
                </button>
              </div>
            </div>

            <div className="tree-progress-card">
              <div className="tree-progress-copy">
                <span className="tree-progress-number">{data.tree.progress.percentage}%</span>
                <span><strong>{data.tree.progress.done} of {data.tree.progress.total}</strong> work items complete</span>
              </div>
              <div
                aria-label={`${data.tree.progress.percentage}% complete`}
                className="progress-track"
                role="progressbar"
                aria-valuenow={data.tree.progress.percentage}
                aria-valuemin={0}
                aria-valuemax={100}
              >
                <span style={{ width: `${Math.min(100, Math.max(0, data.tree.progress.percentage))}%` }} />
              </div>
              <span className="polling-label"><Clock3 aria-hidden="true" size={13} /> Live updates every 5 seconds</span>
            </div>

            {data.members.length > 0 && (
              <section aria-label="Project team roster" className="mentor-roster-bar">
                <span className="mentor-section-title">
                  <UsersRound aria-hidden="true" size={14} /> Team roles:
                </span>
                <ul className="mentor-roster-chips">
                  {data.members.map((member) => (
                    <li key={member.user_id}>
                      <span>@{member.username}</span>
                      <small>{formatRoleLabel(member.role)}</small>
                    </li>
                  ))}
                </ul>
              </section>
            )}

            <div className="tree-workspace viewer-workspace">
              <TreeCanvas onSelectNode={selectNode} pollError={pollError} tree={data.tree} />
            </div>

            {selectedNode && (
              <>
                <button aria-label="Close work item details" className="detail-backdrop" onClick={closeDetails} type="button" />
                <aside
                  aria-label="Read-only work item details"
                  aria-modal="true"
                  className="node-detail-panel"
                  ref={detailPanel}
                  role="dialog"
                >
                  <div className="detail-header">
                    <div>
                      <p className="eyebrow">{selectedNode.key} · {formatRoleLabel(selectedNode.role)}</p>
                      <h2>{selectedNode.title}</h2>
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

                  <div className="detail-body">
                    <span className={`detail-status detail-status-${selectedNode.status}`}>
                      {selectedNode.status.replace("_", " ")}
                    </span>

                    <section>
                      <h3>Assigned to</h3>
                      <p>
                        {selectedNode.owner_username
                          ? `@${selectedNode.owner_username} (${formatRoleLabel(selectedNode.role)})`
                          : `Unassigned (${formatRoleLabel(selectedNode.role)} team)`}
                      </p>
                    </section>

                    <section>
                      <h3>{selectedNode.node_type === "pivot" ? "Pivot summary" : "Description"}</h3>
                      <p>{selectedNode.description || "No description provided."}</p>
                    </section>

                    {selectedNode.node_type === "pivot" ? (
                      selectedNode.done_at ? (
                        <section>
                          <h3>Pivot timestamp</h3>
                          <p>{new Date(selectedNode.done_at).toLocaleString()}</p>
                        </section>
                      ) : null
                    ) : (
                      <section>
                        <h3>Done criteria</h3>
                        <p>{selectedNode.done_criteria || "No done criteria provided."}</p>
                      </section>
                    )}

                    {selectedDetail && (
                      <>
                        <section>
                          <h3>Commit activity ({selectedDetail.commits_count})</h3>
                          {selectedDetail.latest_commit_message ? (
                            <p className="mentor-commit-preview">
                              <GitCommitHorizontal aria-hidden="true" size={14} />{" "}
                              {selectedDetail.latest_commit_sha?.slice(0, 7)} · {selectedDetail.latest_commit_message}
                            </p>
                          ) : (
                            <p>No matched commits yet.</p>
                          )}
                        </section>

                        {selectedDetail.latest_ai_decision && (
                          <section>
                            <h3>AI assessment</h3>
                            <div className="ai-decision">
                              <strong>
                                {selectedDetail.latest_ai_decision.verdict.replace("_", " ")} ·{" "}
                                {Math.round(selectedDetail.latest_ai_decision.confidence * 100)}%
                              </strong>
                              <p>{selectedDetail.latest_ai_decision.reason}</p>
                            </div>
                          </section>
                        )}
                      </>
                    )}

                    <p className="confirm-owner-note">Mentor view-only mode. No changes can be made here.</p>
                  </div>
                </aside>
              </>
            )}
          </>
        ) : null}
      </section>
    </main>
  );
}
