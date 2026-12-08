"use client";

import { FormEvent, useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowUpRight, CheckCircle2, Eye, LogOut, Plus, Sprout, Trash2, UsersRound } from "lucide-react";
import { Brand } from "@/components/Brand";
import { ApiError, api, useMockData } from "@/lib/api";
import { getCurrentUser, signOut, type CurrentUser } from "@/lib/auth";
import { clearSession } from "@/lib/session";
import type { MentorProjectCard } from "@/lib/types";

function formatRoleLabel(role: string) {
  return role === "ai_ml" ? "AI / ML" : role.replace("_", " ");
}

export default function MentorDashboardPage() {
  const router = useRouter();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [projects, setProjects] = useState<MentorProjectCard[]>([]);
  const [loading, setLoading] = useState(true);
  const [tokenInput, setTokenInput] = useState("");
  const [adding, setAdding] = useState(false);
  const [error, setError] = useState("");
  const [watchError, setWatchError] = useState("");

  const loadWatchedProjects = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setProjects(await api.getMentorProjects());
    } catch (loadErr: unknown) {
      if (loadErr instanceof ApiError && loadErr.status === 401) {
        if (useMockData) window.localStorage.removeItem("codecanopy.mock-user");
        else clearSession();
        router.replace("/login");
        return;
      }
      setError(loadErr instanceof Error ? loadErr.message : "Could not load watched projects.");
    } finally {
      setLoading(false);
    }
  }, [router]);

  useEffect(() => {
    const current = getCurrentUser();
    if (!current) {
      router.replace("/login");
      return;
    }
    if (current.role !== "mentor") {
      router.replace("/dashboard");
      return;
    }
    setUser(current);
    void loadWatchedProjects();
  }, [loadWatchedProjects, router]);

  async function handleAddWatch(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    const trimmed = tokenInput.trim();
    if (!trimmed) {
      setWatchError("Paste a team's mentor invite link, /view/ link, or viewer token.");
      return;
    }
    setAdding(true);
    setWatchError("");
    try {
      const added = await api.addMentorProject(trimmed);
      setProjects((prev) => {
        const filtered = prev.filter((item) => item.project_id !== added.project_id);
        return [added, ...filtered];
      });
      setTokenInput("");
    } catch (addErr: unknown) {
      setWatchError(addErr instanceof Error ? addErr.message : "Could not add that project.");
    } finally {
      setAdding(false);
    }
  }

  async function handleRemoveWatch(projectId: number) {
    try {
      await api.removeMentorProject(projectId);
      setProjects((prev) => prev.filter((item) => item.project_id !== projectId));
    } catch (removeErr: unknown) {
      setWatchError(removeErr instanceof Error ? removeErr.message : "Could not remove project from list.");
    }
  }

  return (
    <main className="dashboard-page mentor-dashboard">
      <header className="dashboard-header">
        <Brand />
        {user && (
          <div className="account-menu">
            <span className="view-only-badge" title="Mentor view-only workspace">
              <Eye aria-hidden="true" size={12} />
              Mentor · View only
            </span>
            {user.avatar ? (
              // eslint-disable-next-line @next/next/no-img-element
              <img alt={`${user.name}'s avatar`} className="avatar" src={user.avatar} />
            ) : (
              <span aria-hidden="true" className="avatar avatar-fallback">
                {user.name[0]?.toUpperCase() ?? "M"}
              </span>
            )}
            <span className="account-name">{user.name}</span>
            <button aria-label="Log out" className="icon-button" onClick={signOut} title="Log out" type="button">
              <LogOut aria-hidden="true" size={18} />
            </button>
          </div>
        )}
      </header>

      <section className="dashboard-content">
        <div className="dashboard-heading">
          <div>
            <p className="eyebrow">Mentor workspace · Read-only</p>
            <h1>Teams you&apos;re guiding.</h1>
            <p className="dashboard-subtitle">
              Track progress, see what has been completed, and hover any task node to see who is working on what — with zero edit access.
            </p>
          </div>
        </div>

        <form className="mentor-watch-form" onSubmit={handleAddWatch}>
          <label className="sr-only" htmlFor="mentor-watch-token">
            Mentor invite link or viewer token
          </label>
          <input
            id="mentor-watch-token"
            onChange={(e) => setTokenInput(e.target.value)}
            placeholder="Paste a student's mentor invite link, /view/... URL, or token"
            type="text"
            value={tokenInput}
          />
          <button className="primary-button" disabled={adding} type="submit">
            <Plus aria-hidden="true" size={16} />
            {adding ? "Adding..." : "Watch project"}
          </button>
        </form>
        {watchError && (
          <p className="error-message" role="alert">{watchError}</p>
        )}

        <div className="section-heading">
          <h2>Watched projects</h2>
          {!loading && (
            <span className="project-count">
              {projects.length} {projects.length === 1 ? "project" : "projects"}
            </span>
          )}
        </div>

        {loading ? (
          <div aria-busy="true" aria-label="Loading watched projects" className="project-grid" role="status">
            <div className="project-skeleton" />
            <div className="project-skeleton" />
          </div>
        ) : error ? (
          <div className="dashboard-error-state">
            <p role="alert">{error}</p>
            <button className="secondary-button" onClick={() => void loadWatchedProjects()} type="button">
              Try again
            </button>
          </div>
        ) : projects.length === 0 ? (
          <div className="empty-projects">
            <span className="empty-icon"><Eye aria-hidden="true" size={24} /></span>
            <h2>No watched projects yet</h2>
            <p>
              Ask a student team for their mentor invite link or read-only share link, then paste it above to add their project here.
            </p>
          </div>
        ) : (
          <div className="mentor-project-grid">
            {projects.map((project) => (
              <article className="mentor-project-card" key={project.project_id}>
                <header className="mentor-card-header">
                  <div>
                    <p className="repo-owner">{project.repo_owner}</p>
                    <h2>{project.repo_name}</h2>
                  </div>
                  <div className="mentor-card-badges">
                    <span className={`status-pill status-${project.status}`}>
                      {project.status.replace("_", " ")}
                    </span>
                    <button
                      aria-label={`Remove ${project.repo_owner}/${project.repo_name} from watch list`}
                      className="icon-button"
                      onClick={() => void handleRemoveWatch(project.project_id)}
                      title="Remove from watch list"
                      type="button"
                    >
                      <Trash2 aria-hidden="true" size={15} />
                    </button>
                  </div>
                </header>

                <div className="mentor-progress-row">
                  <div className="mentor-progress-label">
                    <strong>{project.progress.percentage}%</strong>
                    <span>
                      {project.progress.done} of {project.progress.total} nodes done
                    </span>
                  </div>
                  <div
                    aria-label={`${project.progress.percentage}% complete`}
                    className="progress-track"
                    role="progressbar"
                    aria-valuenow={project.progress.percentage}
                    aria-valuemin={0}
                    aria-valuemax={100}
                  >
                    <span style={{ width: `${Math.min(100, Math.max(0, project.progress.percentage))}%` }} />
                  </div>
                </div>

                <section aria-label="Team members" className="mentor-card-section">
                  <p className="mentor-section-title">
                    <UsersRound aria-hidden="true" size={13} /> Team ({project.members.length})
                  </p>
                  {project.members.length > 0 ? (
                    <ul className="mentor-roster-chips">
                      {project.members.map((m) => (
                        <li key={m.user_id}>
                          <span>@{m.username}</span>
                          <small>{formatRoleLabel(m.role)}</small>
                        </li>
                      ))}
                    </ul>
                  ) : (
                    <p className="mentor-empty-note">No members listed yet.</p>
                  )}
                </section>

                <section aria-label="Current work" className="mentor-card-section">
                  <p className="mentor-section-title">
                    <Sprout aria-hidden="true" size={13} /> Who is doing what
                  </p>
                  {project.active_tasks.length > 0 ? (
                    <ul className="mentor-task-list">
                      {project.active_tasks.map((task) => (
                        <li key={task.id}>
                          <span className={`mentor-task-dot mentor-task-${task.status}`} />
                          <div>
                            <strong>{task.key.toUpperCase()}: {task.title}</strong>
                            <span>
                              {task.owner_username ? `@${task.owner_username}` : "Unassigned"} · {formatRoleLabel(task.role)} · {task.status.replace("_", " ")}
                            </span>
                          </div>
                        </li>
                      ))}
                    </ul>
                  ) : project.recent_completed.length > 0 ? (
                    <p className="mentor-empty-note">
                      <CheckCircle2 aria-hidden="true" size={13} /> {project.recent_completed.length} task(s) completed.
                    </p>
                  ) : (
                    <p className="mentor-empty-note">Waiting for the team to start their first task.</p>
                  )}
                </section>

                <footer className="mentor-card-footer">
                  <Link className="primary-button" href={`/mentor/projects/${project.project_id}`}>
                    <Eye aria-hidden="true" size={16} />
                    <span>View tree (read-only)</span>
                    <ArrowUpRight aria-hidden="true" size={15} />
                  </Link>
                </footer>
              </article>
            ))}
          </div>
        )}
      </section>
    </main>
  );
}
