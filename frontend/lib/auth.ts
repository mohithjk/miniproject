import { api, useMockData } from "@/lib/api";
import { isSafeInternalRedirect } from "@/lib/safety";
import { clearSession, getSessionUser } from "@/lib/session";
import { mockUser } from "@/lib/mocks";
import type { User } from "@/lib/types";

const MOCK_USER_KEY = "codecanopy.mock-user";
const LAST_ROLE_KEY = "codecanopy.last-role";
const OAUTH_PROVIDER_KEY = "codecanopy.oauth-provider";

export type UserRole = "student" | "mentor";
export type OAuthProvider = "github" | "google";

export type CurrentUser = {
  name: string;
  avatar: string | null;
  githubUsername: string;
  role: UserRole;
  authProvider?: OAuthProvider;
};

export function getLastChosenRole(): UserRole {
  if (typeof window === "undefined") return "student";
  const saved = window.localStorage.getItem(LAST_ROLE_KEY);
  return saved === "mentor" ? "mentor" : "student";
}

export function saveChosenRole(role: UserRole) {
  if (typeof window !== "undefined") {
    window.localStorage.setItem(LAST_ROLE_KEY, role);
  }
}

export function saveOAuthProvider(provider: OAuthProvider) {
  if (typeof window !== "undefined") {
    window.sessionStorage?.setItem(OAUTH_PROVIDER_KEY, provider);
    window.localStorage?.setItem(OAUTH_PROVIDER_KEY, provider);
  }
}

export function consumeOAuthProvider(): OAuthProvider {
  if (typeof window === "undefined") return "github";
  const fromSession = window.sessionStorage?.getItem(OAUTH_PROVIDER_KEY);
  const fromLocal = window.localStorage?.getItem(OAUTH_PROVIDER_KEY);
  window.sessionStorage?.removeItem(OAUTH_PROVIDER_KEY);
  window.localStorage?.removeItem(OAUTH_PROVIDER_KEY);
  return (fromSession || fromLocal) === "google" ? "google" : "github";
}

export async function signInWithGitHub(
  role: UserRole = "student",
  redirectTo?: string,
  customUsername?: string
) {
  saveChosenRole(role);
  saveOAuthProvider("github");
  const safeRedirect = isSafeInternalRedirect(redirectTo) ? redirectTo.trim() : undefined;

  if (useMockData) {
    // Wait long enough for the login button's Connecting state to be visible.
    await new Promise<void>((resolve) => window.setTimeout(resolve, 1000));

    const username = customUsername || (role === "mentor" ? "demo-mentor" : "demo-student");
    const fakeUser: CurrentUser = {
      name: role === "mentor" ? "Demo Mentor" : username,
      avatar: mockUser.avatar,
      githubUsername: username,
      role,
      authProvider: "github",
    };
    window.localStorage.setItem(MOCK_USER_KEY, JSON.stringify(fakeUser));
    window.location.assign(safeRedirect || (role === "mentor" ? "/mentor" : "/dashboard"));
    return;
  }

  // Real GitHub OAuth remains available when NEXT_PUBLIC_USE_MOCK is false.
  // Pass chosen role and validated redirect so backend preserves them in signed OAuth state.
  window.location.assign(api.githubLoginUrl(role, safeRedirect));
}

export async function signInWithGoogle(
  role: UserRole = "mentor",
  redirectTo?: string
) {
  saveChosenRole(role);
  saveOAuthProvider("google");
  const safeRedirect = isSafeInternalRedirect(redirectTo) ? redirectTo.trim() : undefined;

  if (useMockData) {
    await new Promise<void>((resolve) => window.setTimeout(resolve, 900));

    const fakeUser: CurrentUser = {
      name: "Dr. Ananya Rao (Mentor)",
      avatar: null,
      githubUsername: "mentor.google",
      role: "mentor",
      authProvider: "google",
    };
    window.localStorage.setItem(MOCK_USER_KEY, JSON.stringify(fakeUser));
    window.location.assign(safeRedirect || "/mentor");
    return;
  }

  window.location.assign(api.googleLoginUrl(role, safeRedirect));
}

export function getCurrentUser(): CurrentUser | null {
  if (useMockData) {
    const savedUser = typeof window !== "undefined" ? window.localStorage.getItem(MOCK_USER_KEY) : null;
    if (!savedUser) return null;

    try {
      const parsed = JSON.parse(savedUser) as Partial<CurrentUser>;
      const role: UserRole = parsed.role === "mentor" ? "mentor" : "student";
      return {
        name: parsed.name || (role === "mentor" ? "Demo Mentor" : "Demo Student"),
        avatar: parsed.avatar ?? mockUser.avatar,
        githubUsername: parsed.githubUsername || (role === "mentor" ? "demo-mentor" : "demo-student"),
        role,
        authProvider: parsed.authProvider === "google" ? "google" : "github",
      };
    } catch {
      window.localStorage.removeItem(MOCK_USER_KEY);
      return null;
    }
  }

  const user: User | null = getSessionUser();
  if (!user) return null;

  const role: UserRole = user.account_role === "mentor" ? "mentor" : getLastChosenRole();
  return {
    name: user.username,
    avatar: user.avatar_url,
    githubUsername: user.username,
    role,
    authProvider: user.auth_provider === "google" ? "google" : "github",
  };
}

export function signOut() {
  if (typeof window !== "undefined") {
    window.localStorage.removeItem(MOCK_USER_KEY);
  }
  clearSession();
  window.location.assign("/login");
}
