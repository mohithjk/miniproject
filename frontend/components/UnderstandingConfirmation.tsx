"use client";

import { useCallback, useEffect, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { ArrowLeft, Check, RefreshCw, Sparkles, Sprout } from "lucide-react";
import { Brand } from "@/components/Brand";
import { ConnectStepper } from "@/components/ConnectStepper";
import { ApiError, api } from "@/lib/api";
import { getCurrentUser } from "@/lib/auth";
import { clearSession } from "@/lib/session";
import type { Project, ProjectUnderstanding, Role } from "@/lib/types";

const ALL_ROLES: { value: Role; label: string }[] = [
  { value: "backend", label: "Backend" },
  { value: "frontend", label: "Frontend" },
  { value: "ai_ml", label: "AI / ML" },
  { value: "security", label: "Security" },
  { value: "devops", label: "DevOps" },
];

export function UnderstandingConfirmation({ projectId }: { projectId: number }) {
  const router = useRouter();
  const [project, setProject] = useState<Project | null>(null);
  const [understanding, setUnderstanding] = useState<ProjectUnderstanding | null>(null);
  const [selectedRoles, setSelectedRoles] = useState<Role[]>(["backend", "frontend"]);
  const [feedback, setFeedback] = useState("");
  const [loading, setLoading] = useState(true);
  const [refining, setRefining] = useState(false);
  const [starting, setStarting] = useState(false);
  const [error, setError] = useState("");

  const loadUnderstanding = useCallback(async () => {
    if (!Number.isInteger(projectId) || projectId < 1) {
      setError("Invalid project ID.");
      setLoading(false);
      return;
    }

    try {
      setLoading(true);
      setError("");
      const proj = await api.getProject(projectId);
      if (proj.understanding_confirmed) {
        router.replace(`/projects/${projectId}/tree`);
        return;
      }
      setProject(proj);

      const brief = proj.project_understanding ?? (await api.getProjectUnderstanding(projectId));
      setUnderstanding(brief);
      if (brief.suggested_roles.length > 0) {
        setSelectedRoles(brief.suggested_roles);
      }
    } catch (loadErr: unknown) {
      if (loadErr instanceof ApiError && loadErr.status === 401) {
        clearSession();
        router.replace("/login");
        return;
      }
      setError(loadErr instanceof Error ? loadErr.message : "Could not load project understanding.");
    } finally {
      setLoading(false);
    }
  }, [projectId, router]);

  useEffect(() => {
    const user = getCurrentUser();
    if (!user) {
      router.replace("/login");
      return;
    }
    if (user.role === "mentor") {
      router.replace(`/projects/${projectId}/tree`);
      return;
    }
    void loadUnderstanding();
  }, [loadUnderstanding, projectId, router]);

  function toggleRole(role: Role) {
    setSelectedRoles((prev) => {
      if (prev.includes(role)) {
        return prev.length > 1 ? prev.filter((item) => item !== role) : prev;
      }
      return [...prev, role];
    });
  }

  async function handleRefine() {
    if (!feedback.trim()) return;
    setRefining(true);
    setError("");
    try {
      const updated = await api.refineProjectUnderstanding(projectId, feedback.trim());
      setUnderstanding(updated);
      if (updated.suggested_roles.length > 0) {
        setSelectedRoles(updated.suggested_roles);
      }
      setFeedback("");
    } catch (refineErr: unknown) {
      setError(refineErr instanceof Error ? refineErr.message : "Could not update understanding.");
    } finally {
      setRefining(false);
    }
  }

  async function handleStartTree(event: React.FormEvent<HTMLFormElement>) {
    event.preventDefault();
    setStarting(true);
    setError("");
    try {
      await api.confirmUnderstanding(projectId, {
        user_feedback: feedback.trim() || undefined,
        roles: selectedRoles,
      });
      router.push(`/projects/${projectId}/tree`);
    } catch (startErr: unknown) {
      setStarting(false);
      setError(startErr instanceof Error ? startErr.message : "Could not start the project tree.");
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
        <ConnectStepper currentStep="summary" />
      </div>

      <section className="understanding-section">
        <div className="onboarding-step">
          <span>02</span> Confirm project understanding
        </div>

        <article className="understanding-card">
          {loading ? (
            <div aria-live="polite" className="reading-state">
              <span className="reading-icon"><Sprout aria-hidden="true" size={26} /></span>
              <span className="spinner reading-spinner" />
              <h1>Reading your repository...</h1>
              <p>AI is summarizing your README, file tree, and existing code before creating your first task.</p>
            </div>
          ) : error && !understanding ? (
            <div className="reading-state" role="alert">
              <h1>Could not load project understanding</h1>
              <p className="error-message">{error}</p>
              <button className="primary-button" onClick={() => void loadUnderstanding()} type="button">
                <RefreshCw aria-hidden="true" size={16} /> Try again
              </button>
            </div>
          ) : understanding ? (
            <form className="understanding-form" onSubmit={handleStartTree}>
              <header className="understanding-header">
                <p className="eyebrow">
                  {project ? `${project.repo_owner}/${project.repo_name}` : "Repository brief"}
                </p>
                <h1>Here is what the AI understood</h1>
                <p className="understanding-summary">{understanding.summary}</p>
              </header>

              <div className="understanding-columns">
                <section aria-label="Already built" className="understanding-panel">
                  <h2>Already built</h2>
                  {understanding.already_built.length > 0 ? (
                    <ul>
                      {understanding.already_built.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="understanding-empty">No completed components detected yet.</p>
                  )}
                </section>

                <section aria-label="Remaining goals" className="understanding-panel">
                  <h2>Remaining goals</h2>
                  {understanding.remaining_goals.length > 0 ? (
                    <ul>
                      {understanding.remaining_goals.map((item) => (
                        <li key={item}>{item}</li>
                      ))}
                    </ul>
                  ) : (
                    <p className="understanding-empty">No remaining goals listed.</p>
                  )}
                </section>
              </div>

              <fieldset className="understanding-roles">
                <legend>Active team roles</legend>
                <p className="understanding-hint">
                  Select the roles working on this repository. The AI will start with only the first actionable task.
                </p>
                <div className="role-chip-group">
                  {ALL_ROLES.map((roleOption) => {
                    const active = selectedRoles.includes(roleOption.value);
                    return (
                      <button
                        aria-pressed={active}
                        className={`role-chip ${active ? "role-chip-active" : ""}`}
                        key={roleOption.value}
                        onClick={() => toggleRole(roleOption.value)}
                        type="button"
                      >
                        {active && <Check aria-hidden="true" size={14} />}
                        <span>{roleOption.label}</span>
                      </button>
                    );
                  })}
                </div>
              </fieldset>

              <div className="understanding-feedback">
                <label htmlFor="understanding-feedback-input">
                  Anything to correct, clarify, or add?
                </label>
                <textarea
                  id="understanding-feedback-input"
                  onChange={(e) => setFeedback(e.target.value)}
                  placeholder="Optional: e.g. Focus on the backend dataset pipeline first, skip mobile for now..."
                  rows={3}
                  value={feedback}
                />
                {feedback.trim().length > 0 && (
                  <button
                    className="secondary-button"
                    disabled={refining || starting}
                    onClick={() => void handleRefine()}
                    type="button"
                  >
                    <Sparkles aria-hidden="true" size={15} />
                    {refining ? "Updating AI understanding..." : "Update AI understanding"}
                  </button>
                )}
              </div>

              {error && (
                <p className="error-message" role="alert">{error}</p>
              )}

              <footer className="understanding-actions">
                <button
                  className="primary-button"
                  disabled={starting || refining}
                  type="submit"
                >
                  {starting ? "Creating first task..." : "Start Project Tree"}
                </button>
              </footer>
            </form>
          ) : null}
        </article>
      </section>
    </main>
  );
}
