import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useState,
  type ReactNode,
} from "react";
import {
  ApiError,
  clearToken,
  getMe,
  getToken,
  login as apiLogin,
  logout as apiLogout,
  register as apiRegister,
  type AuthUser,
  type LoginInput,
  type RegisterInput,
} from "./api";

export type AuthStatus =
  | "checking"
  | "authenticated"
  | "unauthenticated"
  | "offline";

interface AuthContextValue {
  status: AuthStatus;
  user: AuthUser | null;
  token: string | null;
  error: string;
  login: (input: LoginInput) => Promise<void>;
  register: (input: RegisterInput) => Promise<void>;
  logout: () => void;
  retry: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function isAuthFailure(error: unknown): boolean {
  return error instanceof ApiError && (error.status === 401 || error.status === 403);
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [status, setStatus] = useState<AuthStatus>("checking");
  const [user, setUser] = useState<AuthUser | null>(null);
  const [token, setTokenState] = useState<string | null>(getToken());
  const [error, setError] = useState("");

  const restore = useCallback(async (): Promise<void> => {
    const storedToken = getToken();
    if (!storedToken) {
      setTokenState(null);
      setUser(null);
      setError("");
      setStatus("unauthenticated");
      return;
    }

    setTokenState(storedToken);
    setStatus("checking");
    setError("");
    try {
      const current = await getMe();
      setUser(current);
      setStatus("authenticated");
    } catch (caught) {
      if (isAuthFailure(caught)) {
        clearToken();
        setTokenState(null);
        setUser(null);
        setError("Your session has expired. Please sign in again.");
        setStatus("unauthenticated");
        return;
      }
      setUser(null);
      setError(
        caught instanceof Error
          ? caught.message
          : "Session verification is temporarily unavailable.",
      );
      setStatus("offline");
    }
  }, []);

  useEffect(() => {
    void restore();
  }, [restore]);

  const authenticate = useCallback(
    async (
      operation: (input: LoginInput | RegisterInput) => Promise<void>,
      input: LoginInput | RegisterInput,
    ): Promise<void> => {
      setStatus("checking");
      setError("");
      try {
        await operation(input);
        const storedToken = getToken();
        if (!storedToken) {
          throw new ApiError("Authentication did not return a session.", 401);
        }
        setTokenState(storedToken);
        const current = await getMe();
        setUser(current);
        setStatus("authenticated");
      } catch (caught) {
        if (isAuthFailure(caught)) {
          clearToken();
          setTokenState(null);
          setUser(null);
          setStatus("unauthenticated");
        } else {
          setUser(null);
          setStatus("offline");
        }
        throw caught;
      }
    },
    [],
  );

  const login = useCallback(
    (input: LoginInput) =>
      authenticate((value) => apiLogin(value as LoginInput), input),
    [authenticate],
  );

  const register = useCallback(
    (input: RegisterInput) =>
      authenticate(
        (value) => apiRegister(value as RegisterInput),
        input,
      ),
    [authenticate],
  );

  const logout = useCallback(() => {
    void apiLogout(token ?? undefined);
    clearToken();
    setTokenState(null);
    setUser(null);
    setError("");
    setStatus("unauthenticated");
  }, [token]);

  const value = useMemo(
    () => ({
      status,
      user,
      token,
      error,
      login,
      register,
      logout,
      retry: restore,
    }),
    [status, user, token, error, login, register, logout, restore],
  );

  return (
    <AuthContext.Provider value={value}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) {
    throw new Error("useAuth must be used inside AuthProvider");
  }
  return value;
}
