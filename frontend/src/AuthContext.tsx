import { createContext, useContext, useEffect, useMemo, useState } from "react";
import { apiUrl } from "./api";
import { getSession, onSessionChange, setSession, type Session, type SessionUser } from "./session";

interface AuthState {
  loading: boolean;
  session: Session | null;
  user: SessionUser | null;
  signIn: (email: string, password: string) => Promise<void>;
  signUp: (email: string, password: string) => Promise<void>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthState | null>(null);

async function authenticate(path: string, email: string, password: string): Promise<Session> {
  const response = await fetch(apiUrl(path), {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ email, password }),
  });
  if (!response.ok) {
    let message = "Authentication failed.";
    try {
      const body = (await response.json()) as { detail?: unknown };
      if (typeof body.detail === "string") message = body.detail;
    } catch {
      // Keep the generic message.
    }
    throw new Error(message);
  }
  const body = (await response.json()) as { access_token: string; user: SessionUser };
  return { access_token: body.access_token, user: body.user };
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [session, setSessionState] = useState<Session | null>(() => getSession());

  useEffect(() => {
    const unsubscribe = onSessionChange(setSessionState);
    const onStorage = () => setSessionState(getSession());
    window.addEventListener("storage", onStorage);
    return () => {
      unsubscribe();
      window.removeEventListener("storage", onStorage);
    };
  }, []);

  const value = useMemo<AuthState>(
    () => ({
      loading: false,
      session,
      user: session?.user ?? null,
      signIn: async (email, password) => {
        setSession(await authenticate("/api/auth/login", email, password));
      },
      signUp: async (email, password) => {
        setSession(await authenticate("/api/auth/signup", email, password));
      },
      signOut: async () => {
        setSession(null);
      },
    }),
    [session],
  );

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth(): AuthState {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider.");
  return value;
}
