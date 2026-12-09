"use client";

import { FormEvent, useCallback, useEffect, useMemo, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import {
  ArrowLeft,
  ArrowRight,
  Check,
  FileText,
  FolderGit2,
  FolderPlus,
  Github,
  Globe,
  Lock,
  RotateCcw,
  Search,
  Sprout,
} from "lucide-react";
import { Brand } from "@/components/Brand";
import { ConnectStepper } from "@/components/ConnectStepper";
import { RoleSelect } from "@/components/RoleSelect";
import { ApiError, api } from "@/lib/api";
import { getCurrentUser, type CurrentUser } from "@/lib/auth";
import { clearSession } from "@/lib/session";
import type { GithubRepo, Role } from "@/lib/types";

type FlowMode = "existing" | "create";
type CreateStep = "repo" | "readme";

function buildStarterReadme(repoName: string, description: string): string {
  const title = repoName.trim() || "my-project";
  const overview =
    description.trim() ||
    "Describe what this project does and who it is built for.";

  return `# ${title}

## Overview
${overview}

## Problem Solved
Explain the core problem this project solves for users.

## Key Features
- User authentication and role-based access
- Core workflow and interactive UI
- REST API and persistent database storage
- Automated testing and deployment setup

## Tech Stack
- **Frontend:** Next.js, React, TypeScript
- **Backend:** FastAPI, Python
- **Database:** PostgreSQL

## Team Roles & Plan Scope
- **Frontend:** UI pages, state management, and API integration
- **Backend:** API routes, database schema, and business logic
- **AI / ML:** Smart automation or recommendation modules (if applicable)
- **Security & DevOps:** Auth checks, environment config, and CI/CD
`;
}

export default function ConnectRepositoryPage() {
  const router = useRouter();
  const [user, setUser] = useState<CurrentUser | null>(null);
  const [mode, setMode] = useState<FlowMode>("existing");

  // Existing repo flow state
  const [repo, setRepo] = useState("");
  const [repos, setRepos] = useState<GithubRepo[]>([]);
  const [reposLoading, setReposLoading] = useState(false);
  const [reposError, setReposError] = useState("");
  const [repoSearch, setRepoSearch] = useState("");

  // Create new repo + README flow state
  const [createStep, setCreateStep] = useState<CreateStep>("repo");
  const [newRepoName, setNewRepoName] = useState("");
  const [newRepoDescription, setNewRepoDescription] = useState("");
  const [newRepoPrivate, setNewRepoPrivate] = useState(false);
  const [readmeContent, setReadmeContent] = useState("");
  const [readmeTouched, setReadmeTouched] = useState(false);

  // Shared state
  const [role, setRole] = useState<Role>("frontend");
  const [submitting, setSubmitting] = useState(false);
  const [submittingStatus, setSubmittingStatus] = useState("");
  const [error, setError] = useState("");

  const loadGithubRepos = useCallback(async () => {
    setReposLoading(true);
    setReposError("");
    try {
      setRepos(await api.getGithubRepos());
    } catch (loadError: unknown) {
      if (loadError instanceof ApiError && loadError.status === 401) {
        clearSession();
        router.replace("/login");
        return;
      }
      setReposError(
        loadError instanceof Error ? loadError.message : "Could not load your GitHub repositories.",
      );
    } finally {
      setReposLoading(false);
    }
  }, [router]);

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

    if (typeof window !== "undefined") {
      const params = new URLSearchParams(window.location.search);
      const requestedMode = params.get("mode");
      const requestedRepo = params.get("repo");
      if (requestedMode === "create") {
        setMode("create");
      }
      if (requestedRepo) {
        setRepo(requestedRepo);
        setMode("existing");
      }
    }

    void loadGithubRepos();
  }, [loadGithubRepos, router]);

  const filteredRepos = useMemo(() => {
    const query = repoSearch.trim().toLowerCase();
    if (!query) return repos;
    return repos.filter(
      (item) =>
        item.full_name.toLowerCase().includes(query) ||
        item.description.toLowerCase().includes(query) ||
        (item.language ?? "").toLowerCase().includes(query),
    );
  }, [repoSearch, repos]);

  function switchMode(nextMode: FlowMode) {
    setMode(nextMode);
    setError("");
  }

  function handleProceedToReadme(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    const cleanedName = newRepoName.trim();
    if (!/^[A-Za-z0-9._-]{1,100}$/.test(cleanedName) || cleanedName === "." || cleanedName === "..") {
      setError("Repository name may only contain letters, numbers, hyphens, underscores, and dots.");
      return;
    }

    if (!readmeTouched || !readmeContent.trim()) {
      setReadmeContent(buildStarterReadme(cleanedName, newRepoDescription));
    }
    setCreateStep("readme");
  }

  async function connectExistingRepository(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    const parts = repo
      .trim()
      .replace(/^https?:\/\/github\.com\//i, "")
      .replace(/\.git$/i, "")
      .replace(/\/$/, "")
      .split("/");

    if (parts.length !== 2 || parts.some((part) => !part)) {
      setError("Select a repository above, or enter owner/name (or its github.com URL).");
      return;
    }

    setSubmitting(true);
    setSubmittingStatus("AI is reading your README...");
    try {
      const project = await api.createProject(parts[0], parts[1], role);
      router.push(`/projects/${project.id}/summary`);
    } catch (connectError: unknown) {
      setSubmitting(false);
      setError(connectError instanceof Error ? connectError.message : "Could not connect this repository.");
    }
  }

  async function createNewRepositoryWithReadme(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setError("");

    const cleanedName = newRepoName.trim();
    const cleanedReadme = readmeContent.trim();
    if (!cleanedName) {
      setError("Please enter a repository name.");
      setCreateStep("repo");
      return;
    }
    if (!cleanedReadme) {
      setError("Write a README so CodeCanopy can build your project plan.");
      return;
    }

    setSubmitting(true);
    setSubmittingStatus("Creating your GitHub repo, committing README.md, and drafting your plan...");
    try {
      const project = await api.createGithubRepoProject({
        repoName: cleanedName,
        description: newRepoDescription.trim(),
        isPrivate: newRepoPrivate,
        ownerRole: role,
        readmeContent: cleanedReadme,
      });
      router.push(`/projects/${project.id}/summary`);
    } catch (createError: unknown) {
      setSubmitting(false);
      setError(
        createError instanceof Error
          ? createError.message
          : "Could not create repository and README on GitHub.",
      );
    }
  }

  return (
    <main className="onboarding-page">
      <header className="dashboard-header">
        <Brand />
        <Link className="back-link" href="/dashboard">
          <ArrowLeft aria-hidden="true" size={16} /> Dashboard
        </Link>
      </header>

      <div className="stepper-wrapper">
        <ConnectStepper currentStep="connect" />
      </div>

      <section className="onboarding-content">
        <div className="onboarding-step">
          <span>01</span>{" "}
          {mode === "existing"
            ? "Connect an existing repository"
            : createStep === "repo"
              ? "Create a new GitHub repository"
              : "Write README.md for your plan"}
        </div>

        <div className={`onboarding-card ${mode === "create" && createStep === "readme" ? "onboarding-card-wide" : ""}`}>
          {submitting ? (
            <div aria-live="polite" className="reading-state">
              <span className="reading-icon">
                <Sprout aria-hidden="true" size={26} />
              </span>
              <span className="spinner reading-spinner" />
              <h1>{submittingStatus || "AI is reading your README..."}</h1>
              <p>We&apos;re setting up your repository and preparing the README understanding for your work tree.</p>
            </div>
          ) : (
            <>
              <div aria-label="Repository setup mode" className="mode-tabs" role="tablist">
                <button
                  aria-selected={mode === "existing"}
                  className={`mode-tab ${mode === "existing" ? "active" : ""}`}
                  onClick={() => switchMode("existing")}
                  role="tab"
                  type="button"
                >
                  <FolderGit2 aria-hidden="true" size={16} />
                  Existing repository
                </button>
                <button
                  aria-selected={mode === "create"}
                  className={`mode-tab ${mode === "create" ? "active" : ""}`}
                  onClick={() => switchMode("create")}
                  role="tab"
                  type="button"
                >
                  <FolderPlus aria-hidden="true" size={16} />
                  Create new repository
                </button>
              </div>

              {mode === "existing" ? (
                <>
                  <span className="onboarding-icon">
                    <Github aria-hidden="true" size={23} />
                  </span>
                  <p className="eyebrow">Start with your code</p>
                  <h1>Which repo are we growing?</h1>
                  <p className="onboarding-intro">
                    Choose one of your GitHub repositories below or paste any repository URL. We&apos;ll read its README and build your plan.
                  </p>

                  <div className="repo-picker-box">
                    <div className="repo-picker-header">
                      <span className="field-label" style={{ margin: 0 }}>
                        Your GitHub repositories
                      </span>
                      <div className="repo-search-wrap">
                        <Search aria-hidden="true" className="repo-search-icon" size={14} />
                        <input
                          aria-label="Search your GitHub repositories"
                          className="form-control repo-search-input compact"
                          onChange={(event) => setRepoSearch(event.target.value)}
                          placeholder="Search repos..."
                          type="search"
                          value={repoSearch}
                        />
                      </div>
                    </div>

                    {reposLoading ? (
                      <p className="repo-picker-status">Loading your GitHub repositories...</p>
                    ) : reposError ? (
                      <p className="repo-picker-status error">{reposError}</p>
                    ) : filteredRepos.length === 0 ? (
                      <p className="repo-picker-status">
                        {repos.length === 0
                          ? "No GitHub repositories found yet. Switch to 'Create new repository' to make one."
                          : "No repositories match your search."}
                      </p>
                    ) : (
                      <div className="repo-picker-list" role="listbox" aria-label="GitHub repositories">
                        {filteredRepos.map((item) => {
                          const isSelected = repo.trim().toLowerCase() === item.full_name.toLowerCase();
                          const isConnected = item.connected_project_id !== null;
                          return (
                            <button
                              aria-selected={isSelected}
                              className={`repo-picker-item ${isSelected ? "selected" : ""}`}
                              key={item.id}
                              onClick={() => {
                                if (isConnected) {
                                  router.push(`/projects/${item.connected_project_id}/summary`);
                                  return;
                                }
                                setRepo(item.full_name);
                                setError("");
                              }}
                              role="option"
                              type="button"
                            >
                              <div className="repo-picker-item-main">
                                <span className="repo-picker-name">{item.full_name}</span>
                                <span className="repo-picker-desc">
                                  {item.description || "No description"}
                                </span>
                              </div>
                              <div className="repo-picker-item-meta">
                                {isConnected ? (
                                  <span className="status-pill status-active">Open</span>
                                ) : isSelected ? (
                                  <span className="repo-selected-check">
                                    <Check aria-hidden="true" size={14} />
                                  </span>
                                ) : (
                                  <span className="repo-visibility-badge">
                                    {item.private ? <Lock size={11} /> : <Globe size={11} />}
                                    {item.private ? "Private" : "Public"}
                                  </span>
                                )}
                              </div>
                            </button>
                          );
                        })}
                      </div>
                    )}
                  </div>

                  <form className="onboarding-form" onSubmit={connectExistingRepository}>
                    <label htmlFor="repository">Selected or custom GitHub repository</label>
                    <input
                      autoComplete="url"
                      className="form-control"
                      id="repository"
                      onChange={(event) => setRepo(event.target.value)}
                      placeholder="octocat/hello-world"
                      required
                      value={repo}
                    />
                    <p className="field-hint">Click a repository above, or enter owner/repo / a github.com URL.</p>

                    <label htmlFor="your-role">Your role on this project</label>
                    <RoleSelect id="your-role" onChange={setRole} value={role} />

                    {error && (
                      <p aria-live="polite" className="error-message">
                        {error}
                      </p>
                    )}

                    <button className="primary-button form-submit" type="submit">
                      Connect repository
                      <ArrowLeft aria-hidden="true" className="button-arrow" size={17} />
                    </button>
                  </form>
                  <p className="privacy-note">
                    CodeCanopy reads your repository to build a plan. It never changes your existing code.
                  </p>
                </>
              ) : createStep === "repo" ? (
                <>
                  <span className="onboarding-icon">
                    <FolderPlus aria-hidden="true" size={23} />
                  </span>
                  <p className="eyebrow">Step 1 of 2 · New repository</p>
                  <h1>Create a new GitHub repo</h1>
                  <p className="onboarding-intro">
                    Name your new repository first. In the next step, you&apos;ll write its <code>README.md</code> so CodeCanopy AI can build your project plan.
                  </p>

                  <form className="onboarding-form" onSubmit={handleProceedToReadme}>
                    <label htmlFor="new-repo-name">Repository name</label>
                    <div className="repo-name-preview-row">
                      {user?.githubUsername && (
                        <span className="repo-owner-prefix">{user.githubUsername} /</span>
                      )}
                      <input
                        className="form-control"
                        id="new-repo-name"
                        maxLength={100}
                        onChange={(event) => setNewRepoName(event.target.value)}
                        placeholder="my-awesome-project"
                        required
                        value={newRepoName}
                      />
                    </div>
                    <p className="field-hint">Letters, numbers, hyphens (-), underscores (_), and dots (.) only.</p>

                    <label htmlFor="new-repo-desc">Short description (optional)</label>
                    <input
                      className="form-control"
                      id="new-repo-desc"
                      maxLength={350}
                      onChange={(event) => setNewRepoDescription(event.target.value)}
                      placeholder="What are you and your team building?"
                      value={newRepoDescription}
                    />

                    <label htmlFor="new-repo-visibility">Repository visibility</label>
                    <div className="visibility-options" id="new-repo-visibility" role="radiogroup">
                      <button
                        aria-checked={!newRepoPrivate}
                        className={`visibility-option ${!newRepoPrivate ? "selected" : ""}`}
                        onClick={() => setNewRepoPrivate(false)}
                        role="radio"
                        type="button"
                      >
                        <Globe aria-hidden="true" size={16} />
                        <div>
                          <strong>Public</strong>
                          <span>Recommended — works immediately with GitHub OAuth.</span>
                        </div>
                      </button>
                      <button
                        aria-checked={newRepoPrivate}
                        className={`visibility-option ${newRepoPrivate ? "selected" : ""}`}
                        onClick={() => setNewRepoPrivate(true)}
                        role="radio"
                        type="button"
                      >
                        <Lock aria-hidden="true" size={16} />
                        <div>
                          <strong>Private</strong>
                          <span>Requires private repo scope on your GitHub token.</span>
                        </div>
                      </button>
                    </div>

                    <label htmlFor="create-your-role">Your role on this project</label>
                    <RoleSelect id="create-your-role" onChange={setRole} value={role} />

                    {error && (
                      <p aria-live="polite" className="error-message">
                        {error}
                      </p>
                    )}

                    <button className="primary-button form-submit" type="submit">
                      Next: Write README for plan
                      <ArrowRight aria-hidden="true" size={17} />
                    </button>
                  </form>
                </>
              ) : (
                <>
                  <div className="readme-step-header">
                    <span className="onboarding-icon" style={{ marginBottom: 0 }}>
                      <FileText aria-hidden="true" size={23} />
                    </span>
                    <button
                      className="secondary-button"
                      onClick={() => {
                        setError("");
                        setCreateStep("repo");
                      }}
                      type="button"
                    >
                      <ArrowLeft aria-hidden="true" size={15} />
                      Edit repo details
                    </button>
                  </div>

                  <p className="eyebrow" style={{ marginTop: "20px" }}>
                    Step 2 of 2 · README for the plan
                  </p>
                  <h1>Write your README.md</h1>
                  <p className="onboarding-intro">
                    Creating{" "}
                    <strong>
                      {user?.githubUsername ? `${user.githubUsername}/` : ""}
                      {newRepoName.trim()}
                    </strong>
                    . This <code>README.md</code> will be committed to your new GitHub repo and read by CodeCanopy AI to generate your summary and task tree.
                  </p>

                  <form className="onboarding-form" onSubmit={createNewRepositoryWithReadme}>
                    <div className="readme-editor-toolbar">
                      <label className="field-label" htmlFor="readme-editor" style={{ margin: 0 }}>
                        README.md content (Markdown)
                      </label>
                      <button
                        className="text-action-button"
                        onClick={() => {
                          setReadmeContent(buildStarterReadme(newRepoName, newRepoDescription));
                          setReadmeTouched(true);
                        }}
                        type="button"
                      >
                        <RotateCcw aria-hidden="true" size={13} />
                        Reset starter template
                      </button>
                    </div>
                    <textarea
                      className="form-control readme-editor-textarea"
                      id="readme-editor"
                      onChange={(event) => {
                        setReadmeContent(event.target.value);
                        setReadmeTouched(true);
                      }}
                      placeholder="# Project Name&#10;&#10;Describe your project goals, features, and tech stack..."
                      required
                      rows={16}
                      value={readmeContent}
                    />
                    <p className="field-hint">
                      Tip: Include your project goal, key features, tech stack, and role breakdown for the most accurate AI plan.
                    </p>

                    {error && (
                      <p aria-live="polite" className="error-message">
                        {error}
                      </p>
                    )}

                    <button className="primary-button form-submit" type="submit">
                      Create repository &amp; generate plan
                      <ArrowRight aria-hidden="true" size={17} />
                    </button>
                  </form>
                </>
              )}
            </>
          )}
        </div>
      </section>
    </main>
  );
}
