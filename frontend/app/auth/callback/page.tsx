"use client";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { useRouter } from "next/navigation";
import { Brand } from "@/components/Brand";
import { api } from "@/lib/api";
import { consumeOAuthProvider, getLastChosenRole, saveChosenRole } from "@/lib/auth";
import { isSafeInternalRedirect } from "@/lib/safety";
import { saveSession } from "@/lib/session";

export default function AuthCallbackPage() {
  const router = useRouter();
  const started = useRef(false);
  const [error, setError] = useState("");
  const [providerLabel, setProviderLabel] = useState("GitHub");

  useEffect(() => {
    if (started.current) return;
    started.current = true;

    const searchParams = new URLSearchParams(window.location.search);
    const code = searchParams.get("code");
    const state = searchParams.get("state");
    const oauthScope = searchParams.get("scope") || "";
    const storedProvider = consumeOAuthProvider();
    const isGoogle =
      storedProvider === "google"
      || oauthScope.includes("googleapis.com")
      || searchParams.has("authuser");

    setProviderLabel(isGoogle ? "Google" : "GitHub");
    window.history.replaceState({}, document.title, window.location.pathname);

    if (!code) {
      setError(
        searchParams.get("error_description")
        || searchParams.get("error")
        || `${isGoogle ? "Google" : "GitHub"} did not return a sign-in code.`,
      );
      return;
    }

    const exchangePromise = isGoogle
      ? api.exchangeGoogleCode(code, state)
      : api.exchangeGithubCode(code, state);

    exchangePromise
      .then(({ access_token, user, redirect_to, role }) => {
        saveSession(access_token, user);
        const resolvedRole =
          role === "student" || role === "mentor"
            ? role
            : user.account_role === "mentor"
              ? "mentor"
              : getLastChosenRole();
        saveChosenRole(resolvedRole);

        const defaultRoute = resolvedRole === "mentor" ? "/mentor" : "/dashboard";
        const target = isSafeInternalRedirect(redirect_to) ? redirect_to.trim() : defaultRoute;
        router.replace(target);
      })
      .catch((callbackError: unknown) => {
        setError(
          callbackError instanceof Error
            ? callbackError.message
            : `Could not finish ${isGoogle ? "Google" : "GitHub"} sign-in.`,
        );
      });
  }, [router]);

  return (
    <main className="callback-page">
      <div className="callback-card">
        <Brand />
        {error ? (
          <>
            <h1>We couldn&apos;t connect your {providerLabel}.</h1>
            <p className="error-message" role="alert">{error}</p>
            <Link className="text-link" href="/login">Back to login</Link>
          </>
        ) : (
          <>
            <span className="spinner callback-spinner" />
            <h1>Connecting your {providerLabel}...</h1>
            <p>Just a moment while we set up your workspace.</p>
          </>
        )}
      </div>
    </main>
  );
}
