import type { User } from "@/lib/types";

const TOKEN_KEY = "codecanopy.access_token";
const USER_KEY = "codecanopy.user";

function getSessionStorage(): Storage | null {
  if (typeof window === "undefined") return null;
  if (typeof window.sessionStorage !== "undefined") return window.sessionStorage;
  if (typeof sessionStorage !== "undefined") return sessionStorage;
  return null;
}

function getLocalStorage(): Storage | null {
  if (typeof window === "undefined") return null;
  if (typeof window.localStorage !== "undefined") return window.localStorage;
  if (typeof localStorage !== "undefined") return localStorage;
  return null;
}

export function saveSession(token: string, user: User) {
  // Persist the bearer token and user across tabs so direct route navigation keeps the active session.
  const serializedUser = JSON.stringify(user);
  const session = getSessionStorage();
  session?.setItem(TOKEN_KEY, token);
  session?.setItem(USER_KEY, serializedUser);

  const local = getLocalStorage();
  local?.setItem(TOKEN_KEY, token);
  local?.setItem(USER_KEY, serializedUser);
}

export function getAccessToken(): string | null {
  const session = getSessionStorage();
  const sessionToken = session?.getItem(TOKEN_KEY);
  if (sessionToken) return sessionToken;

  const local = getLocalStorage();
  const localToken = local?.getItem(TOKEN_KEY);
  return localToken || null;
}

export function getSessionUser(): User | null {
  // In mock mode, fall back to the mock user saved in localStorage
  if (process.env.NEXT_PUBLIC_USE_MOCK === "true") {
    const local = getLocalStorage();
    const savedMock = local?.getItem("codecanopy.mock-user");
    if (savedMock) {
      try {
        const u = JSON.parse(savedMock);
        return {
          id: u.id ?? 1,
          github_id: u.github_id ?? 123456,
          username: u.githubUsername || u.name || "demo-user",
          avatar_url: u.avatar || null,
        };
      } catch {
        return null;
      }
    }
  }

  if (!getAccessToken()) return null;

  const session = getSessionStorage();
  const local = getLocalStorage();
  const savedUser = session?.getItem(USER_KEY) ?? local?.getItem(USER_KEY) ?? null;
  if (!savedUser) return null;

  try {
    const parsed = JSON.parse(savedUser) as Partial<User>;
    if (!parsed || typeof parsed.id !== "number" || typeof parsed.username !== "string") {
      clearSession();
      return null;
    }
    return parsed as User;
  } catch {
    clearSession();
    return null;
  }
}

export function clearSession() {
  const session = getSessionStorage();
  session?.removeItem(TOKEN_KEY);
  session?.removeItem(USER_KEY);
  const local = getLocalStorage();
  local?.removeItem(TOKEN_KEY);
  local?.removeItem(USER_KEY);
  local?.removeItem("codecanopy.mock-user");
}
