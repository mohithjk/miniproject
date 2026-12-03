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
  // The backend returns a bearer token in JSON, so keep it only for this browser tab.
  const storage = getSessionStorage();
  if (!storage) return;
  storage.setItem(TOKEN_KEY, token);
  storage.setItem(USER_KEY, JSON.stringify(user));
}

export function getAccessToken(): string | null {
  const storage = getSessionStorage();
  if (!storage) return null;
  return storage.getItem(TOKEN_KEY);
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

  const storage = getSessionStorage();
  if (!storage) return null;

  const savedUser = storage.getItem(USER_KEY);
  if (!savedUser) return null;

  try {
    return JSON.parse(savedUser) as User;
  } catch {
    clearSession();
    return null;
  }
}

export function clearSession() {
  const storage = getSessionStorage();
  storage?.removeItem(TOKEN_KEY);
  storage?.removeItem(USER_KEY);
  const local = getLocalStorage();
  local?.removeItem("codecanopy.mock-user");
}
