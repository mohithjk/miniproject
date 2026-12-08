"use client";

import { useEffect, useRef, useState } from "react";
import { Check, Eye, Github, GraduationCap } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion, type Variants } from "framer-motion";
import { Brand } from "@/components/Brand";
import { TreeIllustration } from "@/components/TreeIllustration";
import {
  getLastChosenRole,
  saveChosenRole,
  signInWithGitHub,
  signInWithGoogle,
  type UserRole,
} from "@/lib/auth";

export function LoginScreen() {
  const [selectedRole, setSelectedRole] = useState<UserRole>("student");
  const [step, setStep] = useState<1 | 2>(1);
  const [connecting, setConnecting] = useState(false);
  const [error, setError] = useState("");
  const autoAdvanceTimer = useRef<ReturnType<typeof setTimeout> | null>(null);
  const shouldReduceMotion = useReducedMotion();

  // Load preselected role from localStorage on mount
  useEffect(() => {
    const saved = getLastChosenRole();
    if (saved) setSelectedRole(saved);
  }, []);

  // Clean up timer on unmount
  useEffect(() => {
    return () => {
      if (autoAdvanceTimer.current) clearTimeout(autoAdvanceTimer.current);
    };
  }, []);

  function handleSelectRole(role: UserRole) {
    setSelectedRole(role);
    saveChosenRole(role);
    setError("");

    // Auto-advance after 300ms for a smooth one-click flow
    if (autoAdvanceTimer.current) clearTimeout(autoAdvanceTimer.current);
    autoAdvanceTimer.current = setTimeout(() => {
      setStep(2);
    }, 300);
  }

  function handleContinue() {
    if (autoAdvanceTimer.current) clearTimeout(autoAdvanceTimer.current);
    if (selectedRole) {
      saveChosenRole(selectedRole);
      setStep(2);
    }
  }

  function handleBackToStep1() {
    if (autoAdvanceTimer.current) clearTimeout(autoAdvanceTimer.current);
    setError("");
    setStep(1);
  }

  function handleKeyDown(e: React.KeyboardEvent, role: UserRole) {
    if (e.key === "Enter" || e.key === " ") {
      e.preventDefault();
      handleSelectRole(role);
    } else if (e.key === "ArrowDown" || e.key === "ArrowRight") {
      e.preventDefault();
      handleSelectRole("mentor");
    } else if (e.key === "ArrowUp" || e.key === "ArrowLeft") {
      e.preventDefault();
      handleSelectRole("student");
    }
  }

  async function startLogin(provider: "github" | "google" = "github") {
    setConnecting(true);
    setError("");

    try {
      const redirectUrl =
        typeof window !== "undefined"
          ? new URLSearchParams(window.location.search).get("redirect") || undefined
          : undefined;
      if (provider === "google") {
        await signInWithGoogle(selectedRole, redirectUrl);
      } else {
        await signInWithGitHub(selectedRole, redirectUrl);
      }
    } catch (loginError) {
      setConnecting(false);
      setError(
        loginError instanceof Error
          ? loginError.message
          : `Could not start ${provider === "google" ? "Google" : "GitHub"} login.`
      );
    }
  }

  const slideVariants: Variants = {
    enter: (direction: number) => ({
      x: shouldReduceMotion ? 0 : direction > 0 ? 25 : -25,
      opacity: 0,
    }),
    center: {
      x: 0,
      opacity: 1,
      transition: { duration: 0.25, ease: "easeInOut" },
    },
    exit: (direction: number) => ({
      x: shouldReduceMotion ? 0 : direction > 0 ? -25 : 25,
      opacity: 0,
      transition: { duration: 0.2, ease: "easeInOut" },
    }),
  };

  return (
    <main className="login-layout">
      {/* Left side remains completely unchanged */}
      <section className="login-story">
        <div className="story-content">
          <Brand />
          <div className="story-copy">
            <p className="eyebrow">A calmer way to build together</p>
            <h1>Watch your project&apos;s canopy grow.</h1>
            <p>
              Your project, branch by branch. Connect your GitHub repo and our AI builds the plan,
              tracks every commit, and tells your team when it&apos;s their turn.
            </p>
          </div>
          <TreeIllustration />
          <p className="story-footnote">Small steps. Shared progress. Room to grow.</p>
        </div>
      </section>

      {/* Right side: 2-step card */}
      <section className="login-panel">
        <div className="login-card">
          <AnimatePresence custom={step === 2 ? 1 : -1} mode="wait">
            {step === 1 ? (
              <motion.div
                key="step-1"
                animate="center"
                custom={1}
                exit="exit"
                initial="enter"
                variants={slideVariants}
              >
                <p className="eyebrow">Who are you?</p>
                <h2>Welcome to CodeCanopy</h2>
                <p className="login-description" style={{ marginBottom: "20px" }}>
                  First, tell us who you are.
                </p>

                <div
                  aria-label="Select your role"
                  className="role-radiogroup"
                  role="radiogroup"
                >
                  {/* Student Card */}
                  <div
                    aria-checked={selectedRole === "student"}
                    aria-label="I'm a student"
                    className={`role-card ${selectedRole === "student" ? "selected" : ""}`}
                    onClick={() => handleSelectRole("student")}
                    onKeyDown={(e) => handleKeyDown(e, "student")}
                    role="radio"
                    tabIndex={0}
                  >
                    <span aria-hidden="true" className="role-card-icon">
                      <GraduationCap size={22} />
                    </span>
                    <div className="role-card-content">
                      <div className="role-card-title">I&apos;m a student</div>
                      <p className="role-card-desc">
                        Build your project and see your team&apos;s tree grow.
                      </p>
                    </div>
                    {selectedRole === "student" ? (
                      <span aria-hidden="true" className="role-card-check">
                        <Check size={14} strokeWidth={3} />
                      </span>
                    ) : (
                      <span aria-hidden="true" className="role-card-circle" />
                    )}
                  </div>

                  {/* Mentor Card */}
                  <div
                    aria-checked={selectedRole === "mentor"}
                    aria-label="I'm a mentor"
                    className={`role-card ${selectedRole === "mentor" ? "selected" : ""}`}
                    onClick={() => handleSelectRole("mentor")}
                    onKeyDown={(e) => handleKeyDown(e, "mentor")}
                    role="radio"
                    tabIndex={0}
                  >
                    <span aria-hidden="true" className="role-card-icon">
                      <Eye size={22} />
                    </span>
                    <div className="role-card-content">
                      <div className="role-card-title">I&apos;m a mentor</div>
                      <p className="role-card-desc">
                        Watch your team&apos;s progress. View only, no changes.
                      </p>
                    </div>
                    {selectedRole === "mentor" ? (
                      <span aria-hidden="true" className="role-card-check">
                        <Check size={14} strokeWidth={3} />
                      </span>
                    ) : (
                      <span aria-hidden="true" className="role-card-circle" />
                    )}
                  </div>
                </div>

                <button
                  className="continue-role-button"
                  disabled={!selectedRole}
                  onClick={handleContinue}
                  type="button"
                >
                  Continue
                </button>
              </motion.div>
            ) : (
              <motion.div
                key="step-2"
                animate="center"
                custom={-1}
                exit="exit"
                initial="enter"
                variants={slideVariants}
              >
                {/* Role Chip */}
                <div className="role-chip-container">
                  <span className="role-chip">
                    {selectedRole === "mentor" ? (
                      <Eye aria-hidden="true" size={13} />
                    ) : (
                      <GraduationCap aria-hidden="true" size={13} />
                    )}
                    Signing in as a {selectedRole === "mentor" ? "Mentor" : "Student"}
                  </span>
                  <button
                    className="role-chip-change"
                    onClick={handleBackToStep1}
                    type="button"
                  >
                    Change
                  </button>
                </div>

                <h2>{selectedRole === "mentor" ? "Sign in with Google" : "Sign in with GitHub"}</h2>
                <p className="login-description">
                  {selectedRole === "mentor"
                    ? "Sign in with your Google account to open your view-only Mentor Dashboard and watch your teams' progress."
                    : "We only read your repository to build your project plan. We never change your code."}
                </p>

                {selectedRole === "mentor" ? (
                  <>
                    <button
                      className="google-button"
                      disabled={connecting}
                      onClick={() => void startLogin("google")}
                      type="button"
                    >
                      {connecting ? (
                        <span className="spinner" />
                      ) : (
                        <svg aria-hidden="true" height="20" viewBox="0 0 24 24" width="20">
                          <path
                            d="M22.56 12.25c0-.78-.07-1.53-.2-2.25H12v4.26h5.92c-.26 1.37-1.04 2.53-2.21 3.31v2.77h3.57c2.08-1.92 3.28-4.74 3.28-8.09z"
                            fill="#4285F4"
                          />
                          <path
                            d="M12 23c2.97 0 5.46-.98 7.28-2.66l-3.57-2.77c-.98.66-2.23 1.06-3.71 1.06-2.86 0-5.29-1.93-6.16-4.53H2.18v2.84C3.99 20.53 7.7 23 12 23z"
                            fill="#34A853"
                          />
                          <path
                            d="M5.84 14.09c-.22-.66-.35-1.36-.35-2.09s.13-1.43.35-2.09V7.07H2.18C1.43 8.55 1 10.22 1 12s.43 3.45 1.18 4.93l2.85-2.22.81-.62z"
                            fill="#FBBC05"
                          />
                          <path
                            d="M12 5.38c1.62 0 3.06.56 4.21 1.64l3.15-3.15C17.45 2.09 14.97 1 12 1 7.7 1 3.99 3.47 2.18 7.07l3.66 2.84c.87-2.6 3.3-4.53 6.16-4.53z"
                            fill="#EA4335"
                          />
                        </svg>
                      )}
                      {connecting ? "Connecting..." : "Continue with Google"}
                    </button>

                    <button
                      className="secondary-oauth-link"
                      disabled={connecting}
                      onClick={() => void startLogin("github")}
                      type="button"
                    >
                      <Github aria-hidden="true" size={16} />
                      <span>Or sign in with GitHub</span>
                    </button>
                  </>
                ) : (
                  <button
                    className="github-button"
                    disabled={connecting}
                    onClick={() => void startLogin("github")}
                    type="button"
                  >
                    {connecting ? <span className="spinner" /> : <Github aria-hidden="true" size={20} />}
                    {connecting ? "Connecting..." : "Continue with GitHub"}
                  </button>
                )}

                {error && (
                  <p aria-live="polite" className="error-message">
                    {error}
                  </p>
                )}

                <p className="login-footer">Made for teams that grow better together.</p>
              </motion.div>
            )}
          </AnimatePresence>
        </div>
      </section>
    </main>
  );
}
