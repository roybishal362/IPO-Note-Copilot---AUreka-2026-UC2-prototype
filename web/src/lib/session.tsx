"use client";

import { createContext, useCallback, useContext, useEffect, useMemo, useState, type ReactNode } from "react";
import { useQueryClient } from "@tanstack/react-query";

import { ApiError, api, setCsrf } from "./api";
import type { Role, SessionInfo, User } from "./types";

interface SessionState {
  user: User | null;
  loading: boolean;
  offline: boolean;
  signIn: (userId: string, password?: string) => Promise<void>;
  signOut: () => Promise<void>;
  has: (...roles: Role[]) => boolean;
}

const SessionContext = createContext<SessionState | null>(null);

export function SessionProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [offline, setOffline] = useState(false);
  const client = useQueryClient();

  useEffect(() => {
    let live = true;
    api<SessionInfo>("/api/session")
      .then((s) => {
        if (!live) return;
        setCsrf(s.csrf);
        setUser(s.user);
      })
      .catch((e: unknown) => {
        if (!live) return;
        setUser(null);
        setOffline(e instanceof ApiError && e.kind === "offline");
      })
      .finally(() => live && setLoading(false));
    return () => {
      live = false;
    };
  }, []);

  const signIn = useCallback(
    async (userId: string, password?: string) => {
      const s = await api<SessionInfo>("/api/session", {
        method: "POST",
        body: { user_id: userId, password: password || null },
      });
      setCsrf(s.csrf);
      client.clear();
      setUser(s.user);
      setOffline(false);
    },
    [client],
  );

  const signOut = useCallback(async () => {
    try {
      await api("/api/session", { method: "DELETE" });
    } finally {
      setCsrf(null);
      client.clear();
      setUser(null);
    }
  }, [client]);

  const value = useMemo<SessionState>(
    () => ({
      user,
      loading,
      offline,
      signIn,
      signOut,
      has: (...roles: Role[]) => !!user && roles.some((r) => user.roles.includes(r)),
    }),
    [user, loading, offline, signIn, signOut],
  );

  return <SessionContext.Provider value={value}>{children}</SessionContext.Provider>;
}

export function useSession() {
  const ctx = useContext(SessionContext);
  if (!ctx) throw new Error("useSession outside SessionProvider");
  return ctx;
}
