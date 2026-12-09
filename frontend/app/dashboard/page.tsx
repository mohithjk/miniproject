"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowUpRight,
  Eye,
  FolderGit2,
  FolderPlus,
  Globe,
  Lock,
  LogOut,
  Plus,
  RefreshCw,
  Search,
} from "lucide-react";
import { Brand } from "@/components/Brand";
import { NotificationBell } from "@/components/NotificationBell";
import { ProjectList } from "@/components/ProjectList";
import { ApiError, api, useMockData } from "@/lib/api";
import { getCurrentUser, signOut, type CurrentUser } from "@/lib/auth";
import { clearSession } from "@/lib/session";
import type { GithubRepo, Project } from "@/lib/types";

function formatShortDate(iso?: string | null): string {
  if (!iso) return "";
  try {
    return new Date(iso).toLocaleDateString("en-US", {
      month: "short",
      day: "numeric",
    });
  } catch {
    return "";
  }
}

export default function DashboardPage() {
  const router = useRouter();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [projects, setProjects] = useState<Project[]>([]);
  const [repos, setRepos] = useState<GithubRepo[]>([]);
  const [repoQuery, setRepoQuery] = useState("");
  const [loading, setLoading] = useState(true);
  const [reposLoading, setReposLoading] = useState(false);
  const [error, setError] = useState("");
  const [reposError, setReposError] = useState("");

  const handleUnauthorized = useCallback(() => {
    if (useMockData) window.localStorage.removeItem("codecanopy.mock-user");
    else clearSession();
    router.replace("/login");
  }, [router]);

  const loadGithubRepos = useCallback(async () => {
    setReposLoading(true);
    setReposError("");
    try {
      setRepos(await api.getGithubRepos());
    } catch (loadError: unknown) {
      if (loadError instanceof ApiError && loadError.status === 401) {
        handleUnauthorized();
        return;
      }
      setReposError(
        loadError instanceof Error ? loadError.message : "Could not load your GitHub repositories.",
      );
    } finally {
      setReposLoading(false);
    }
  }, [handleUnauthorized]);

  const loadProjects = useCallback(async () => {
    setLoading(true);
    setError("");
    try {
      setProjects(await api.getProjects());
    } catch (loadError: unknown) {
      if (loadError instanceof ApiError && loadError.status === 401) {
        handleUnauthorized();
        return;
      }
      setError(loadError instanceof Error ? loadError.message : "Could not load your projects.");
    } finally {
      setLoading(false);
    }
  }, [handleUnauthorized]);

  useEffect(() => {
    const sessionUser = getCurrentUser();
    if (!sessionUser) {
      router.replace("/login");
      return;
    }
    if (sessionUser.role === "mentor") {
      router.replace("/mentor");
      return;
    }
    setUser(sessionUser);
    void loadProjects();
    void loadGithubRepos();
  }, [loadGithubRepos, loadProjects, router]);

  const filteredRepos = useMemo(() => {
    const query = repoQuery.trim().toLowerCase();
    if (!query) return repos;
    return repos.filter(
      (repo) =>
        repo.full_name.toLowerCase().includes(query) ||
        repo.description.toLowerCase().includes(query) ||
        (repo.language ?? "").toLowerCase().includes(query),
    );
  }, [repoQuery, repos]);

  function getConnectedProjectHref(projectId: number): string {
    const matched = projects.find((project) => project.id === projectId);
    const isSummaryPending = useMockData
      ? matched?.summary_confirmed === false
      : matched?.understanding_confirmed === false;
    if (!matched || isSummaryPending) {
      return `/projects/${projectId}/summary`;
    }
    return !useMockData || matched.plan_status === "approved"
      ? `/projects/${projectId}/tree`
      : `/projects/${projectId}/plan`;
  }

  function logOut() {
    signOut();
  }

  return (
    <main className="dashboard-page">
      <header className="dashboard-header">
        <Brand />
        {user && (
          <div className="account-menu">
            {user.role === "mentor" && (
              <span className="view-only-badge" title="Logged in as Mentor">
                <Eye aria-hidden="true" size={12} />
                View only
              </span>
            )}
            <NotificationBell />
            {user.avatar ? (
              // GitHub provides a remote avatar; a plain img avoids extra domain setup.
              // eslint-disable-next-line @next/next/no-img-element
              <img alt={`${user.name}'s avatar`} className="avatar" src={user.avatar} />
            ) : <span aria-hidden="true" className="avatar avatar-fallback">{user.name[0]?.toUpperCase()}</span>}
            <span className="account-name">{user.name}</span>
            <button aria-label="Log out" className="icon-button" onClick={logOut} title="Log out" type="button">
              <LogOut aria-hidden="true" size={18} />
            </button>
          </div>
        )}
      </header>

      <section className="dashboard-content">
        <div className="dashboard-heading">
          <div>
            <p className="eyebrow">Your workspace</p>
            <h1>Good things are growing.</h1>
            <p className="dashboard-subtitle">
              {user?.role === "mentor"
                ? "Here is what your teams are building. View only mode."
                : "Pick an existing GitHub repository or create a new one with a README to generate your plan."}
            </p>
          </div>
          {user?.role !== "mentor" && (
            <div className="dashboard-actions">
              <button
                className="secondary-button"
                onClick={() => router.push("/projects/new?mode=existing")}
                type="button"
              >
                <Plus aria-hidden="true" size={17} />
                Connect existing repo
              </button>
              <button
                aria-describedby="connect-help"
                className="connect-button"
                onClick={() => router.push("/projects/new?mode=create")}
                type="button"
              >
                <FolderPlus aria-hidden="true" size={18} />
                Create new repository
              </button>
            </div>
          )}
        </div>
        {user?.role !== "mentor" && (
          <p className="connect-help" id="connect-help">
            Start from an existing repo on GitHub, or create a brand-new repo and write its README for the plan.
          </p>
        )}

        {user?.role !== "mentor" && (
          <>
            <div className="section-heading repo-section-heading">
              <div>
                <h2>Your GitHub repositories</h2>
              </div>
              <div className="repo-toolbar">
                <div className="repo-search-wrap">
                  <Search aria-hidden="true" className="repo-search-icon" size={15} />
                  <input
                    aria-label="Filter GitHub repositories"
                    className="form-control repo-search-input"
                    onChange={(event) => setRepoQuery(event.target.value)}
                    placeholder="Filter repositories..."
                    type="search"
                    value={repoQuery}
                  />
                </div>
                <button
                  className="secondary-button repo-refresh-btn"
                  disabled={reposLoading}
                  onClick={() => void loadGithubRepos()}
                  type="button"
                >
                  <RefreshCw aria-hidden="true" className={reposLoading ? "spin" : ""} size={15} />
                  Refresh
                </button>
              </div>
            </div>

            {reposLoading ? (
              <div aria-busy="true" aria-label="Loading GitHub repositories" className="project-grid" role="status">
                <div className="project-skeleton" />
                <div className="project-skeleton" />
                <div className="project-skeleton" />
              </div>
            ) : reposError ? (
              <div className="dashboard-error-state">
                <p role="alert">{reposError}</p>
                <div className="repo-error-actions">
                  <button className="secondary-button" onClick={() => void loadGithubRepos()} type="button">
                    Retry loading repos
                  </button>
                  <button
                    className="primary-button"
                    onClick={() => router.push("/projects/new?mode=create")}
                    type="button"
                  >
                    <FolderPlus aria-hidden="true" size={16} />
                    Create new repository
                  </button>
                </div>
              </div>
            ) : (
              <div className="project-grid">
                <Link className="project-card create-repo-card" href="/projects/new?mode=create">
                  <div className="project-card-top">
                    <span className="repo-icon create-repo-icon">
                      <FolderPlus aria-hidden="true" size={19} />
                    </span>
                    <ArrowUpRight aria-hidden="true" className="project-arrow" size={18} />
                  </div>
                  <p className="repo-owner">New GitHub repository</p>
                  <h2>Create a new repo</h2>
                  <p className="repo-card-desc">
                    Create a repository on GitHub and write its README.md to build your AI project plan.
                  </p>
                  <div className="project-meta">
                    <span className="status-pill status-summary-pending">Repo + README</span>
                    <span>Build plan</span>
                  </div>
                </Link>

                {filteredRepos.map((repo) => {
                  const isConnected = repo.connected_project_id !== null;
                  const href = isConnected
                    ? getConnectedProjectHref(repo.connected_project_id as number)
                    : `/projects/new?mode=existing&repo=${encodeURIComponent(repo.full_name)}`;

                  return (
                    <Link className="project-card repo-card" href={href} key={repo.id}>
                      <div className="project-card-top">
                        <span className="repo-icon">
                          <FolderGit2 aria-hidden="true" size={18} />
                        </span>
                        <span className="repo-visibility-badge">
                          {repo.private ? (
                            <>
                              <Lock aria-hidden="true" size={12} /> Private
                            </>
                          ) : (
                            <>
                              <Globe aria-hidden="true" size={12} /> Public
                            </>
                          )}
                        </span>
                      </div>
                      <p className="repo-owner">{repo.owner}</p>
                      <h2>{repo.name}</h2>
                      <p className="repo-card-desc">
                        {repo.description || "No description provided on GitHub."}
                      </p>
                      <div className="project-meta">
                        {isConnected ? (
                          <span className="status-pill status-active">Connected</span>
                        ) : (
                          <span className="status-pill">Connect &amp; plan</span>
                        )}
                        {repo.language && <span>{repo.language}</span>}
                        {repo.updated_at && <span>Updated {formatShortDate(repo.updated_at)}</span>}
                      </div>
                    </Link>
                  );
                })}
              </div>
            )}
          </>
        )}

        <div className="section-heading">
          <h2>Connected projects</h2>
          {!loading && <span className="project-count">{projects.length} {projects.length === 1 ? "project" : "projects"}</span>}
        </div>
        {loading ? (
          <div aria-busy="true" aria-label="Loading projects" className="project-grid" role="status">
            <div className="project-skeleton" />
            <div className="project-skeleton" />
          </div>
        ) : error ? (
          <div className="dashboard-error-state">
            <p role="alert">{error}</p>
            <button className="secondary-button" onClick={() => void loadProjects()} type="button">Try again</button>
          </div>
        ) : (
          <ProjectList projects={projects} />
        )}
      </section>
    </main>
  );
}
