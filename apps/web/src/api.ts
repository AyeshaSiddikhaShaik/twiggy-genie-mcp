import type {
  AgentResponse,
  Cart,
  EvalSummary,
  Menu,
  Order,
  OrderPreview,
  Profile,
  Restaurant,
  UsualOrder,
} from "./types";

const API_BASE =
  import.meta.env.VITE_API_BASE ??
  (import.meta.env.PROD
    ? "https://twiggy-genie-mcp-sbks.onrender.com"
    : "http://localhost:8000");
const TOKEN_KEY = "twiggy_access_token";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

export interface AuthUser {
  id: string;
  email: string;
  profile: Profile;
}

export interface RegisterInput {
  email: string;
  password: string;
  name: string;
  diet: Profile["diet"];
  allergens: string[];
  city: string;
  budget: number;
}

export interface LoginInput {
  email: string;
  password: string;
}

export interface ForgotPasswordResponse {
  message: string;
  dev_reset_token?: string;
}

export interface TurnRequest {
  session_id: string;
  message: string;
  profile: {
    diet: Profile["diet"];
    allergens: string[];
    city: string;
    default_budget: number;
  };
  user_lat: number;
  user_lng: number;
  delivery_address: string;
  confirmed: boolean;
}

export interface AgentStreamEvent {
  type: "status" | "tool" | "message" | "done";
  text?: string;
  tool?: string;
  result?: string;
  response?: AgentResponse;
}

export function getToken(): string | null {
  return localStorage.getItem(TOKEN_KEY);
}

export function getAssetUrl(path: string | null): string | null {
  if (!path) return null;
  return `${API_BASE}${path.startsWith("/") ? path : `/${path}`}`;
}

export function setToken(token: string): void {
  localStorage.setItem(TOKEN_KEY, token);
}

export function clearToken(): void {
  localStorage.removeItem(TOKEN_KEY);
}

async function request<T>(
  path: string,
  init: RequestInit = {},
  authenticated = false,
): Promise<T> {
  const token = getToken();
  const headers = new Headers(init.headers);
  if (init.body && !headers.has("Content-Type")) {
    headers.set("Content-Type", "application/json");
  }
  if (authenticated) {
    if (!token) throw new Error("Please sign in to continue.");
    headers.set("Authorization", `Bearer ${token}`);
  }

  let response: Response;
  try {
    response = await fetch(`${API_BASE}${path}`, {
      ...init,
      headers,
    });
  } catch {
    throw new ApiError(
      "The server is unavailable. Check your connection and try again.",
      0,
    );
  }
  if (!response.ok) {
    let detail = `Request failed (${response.status})`;
    try {
      const body = await response.json() as {
        detail?: string | Array<{ msg?: string }>;
      };
      if (typeof body.detail === "string") {
        detail = body.detail;
      } else if (Array.isArray(body.detail)) {
        detail =
          body.detail
            .map((item) => item.msg)
            .filter((item): item is string => Boolean(item))
            .join(" ") || detail;
      }
    } catch {
      // Keep the status-based fallback.
    }
    throw new ApiError(detail, response.status);
  }
  return response.json() as Promise<T>;
}

export async function register(input: RegisterInput): Promise<void> {
  const result = await request<{ token: string }>("/api/auth/register", {
    method: "POST",
    body: JSON.stringify(input),
  });
  setToken(result.token);
}

export async function login(input: LoginInput): Promise<void> {
  const result = await request<{ token: string }>("/api/auth/login", {
    method: "POST",
    body: JSON.stringify(input),
  });
  setToken(result.token);
}

export async function logout(tokenOverride?: string): Promise<void> {
  try {
    await request<{ message: string }>("/api/auth/logout", {
      method: "POST",
      headers: tokenOverride
        ? { Authorization: `Bearer ${tokenOverride}` }
        : undefined,
    });
  } finally {
    clearToken();
  }
}

export async function forgotPassword(
  email: string,
): Promise<ForgotPasswordResponse> {
  return request<ForgotPasswordResponse>(
    "/api/auth/forgot-password",
    {
      method: "POST",
      body: JSON.stringify({ email }),
    },
  );
}

export async function resetPassword(
  token: string,
  password: string,
): Promise<{ message: string }> {
  return request<{ message: string }>(
    "/api/auth/reset-password",
    {
      method: "POST",
      body: JSON.stringify({ token, password }),
    },
  );
}

export async function getMe(): Promise<AuthUser> {
  return request<AuthUser>("/api/auth/me", {}, true);
}

export async function updateProfile(
  profile: Partial<Profile>,
): Promise<Profile> {
  return request<Profile>(
    "/api/profile",
    {
      method: "PUT",
      body: JSON.stringify(profile),
    },
    true,
  );
}

export async function getRestaurants(filters: {
  city?: string;
  cuisine?: string;
  is_open?: boolean;
  min_rating?: number;
  max_price_band?: number;
} = {}): Promise<Restaurant[]> {
  const params = new URLSearchParams();
  Object.entries(filters).forEach(([key, value]) => {
    if (value !== undefined) params.set(key, String(value));
  });
  const query = params.toString();
  return request<Restaurant[]>(`/restaurants${query ? `?${query}` : ""}`);
}

export async function getMenu(restaurantId: string): Promise<Menu> {
  return request<Menu>(`/restaurants/${encodeURIComponent(restaurantId)}/menu`);
}

export async function getCart(): Promise<Cart> {
  return request<Cart>("/api/cart", {}, true);
}

export async function addToCart(
  dishId: string,
  quantity = 1,
): Promise<Cart> {
  return request<Cart>(
    "/api/cart/items",
    {
      method: "POST",
      body: JSON.stringify({ dish_id: dishId, quantity }),
    },
    true,
  );
}

export async function updateCartItem(
  dishId: string,
  quantity: number,
): Promise<Cart> {
  return request<Cart>(
    `/api/cart/items/${encodeURIComponent(dishId)}`,
    {
      method: "PATCH",
      body: JSON.stringify({ quantity }),
    },
    true,
  );
}

export async function removeCartItem(dishId: string): Promise<Cart> {
  return request<Cart>(
    `/api/cart/items/${encodeURIComponent(dishId)}`,
    { method: "DELETE" },
    true,
  );
}

export async function clearCart(): Promise<Cart> {
  return request<Cart>("/api/cart", { method: "DELETE" }, true);
}

export async function previewOrder(input: {
  delivery_address: string;
  user_lat: number;
  user_lng: number;
}): Promise<OrderPreview> {
  return request<OrderPreview>(
    "/api/orders/preview",
    {
      method: "POST",
      body: JSON.stringify(input),
    },
    true,
  );
}

export async function placeOrder(input: {
  confirmation_id: string;
  confirmed: boolean;
}): Promise<{ order_id: string; status: string; total: number; eta_minutes: number }> {
  return request(
    "/api/orders/place",
    {
      method: "POST",
      body: JSON.stringify(input),
    },
    true,
  );
}

export async function getOrders(): Promise<Order[]> {
  return request<Order[]>("/api/orders", {}, true);
}

export async function getOrder(orderId: string): Promise<Order> {
  return request<Order>(
    `/api/orders/${encodeURIComponent(orderId)}`,
    {},
    true,
  );
}

export async function advanceOrder(orderId: string): Promise<Order> {
  return request<Order>(
    `/api/orders/${encodeURIComponent(orderId)}/advance`,
    { method: "POST" },
    true,
  );
}

export async function cancelOrder(orderId: string): Promise<Order> {
  return request<Order>(
    `/api/orders/${encodeURIComponent(orderId)}/cancel`,
    { method: "POST" },
    true,
  );
}

export async function getUsualOrder(): Promise<UsualOrder> {
  return request<UsualOrder>("/api/preferences/usual", {}, true);
}

export async function sendTurn(requestInput: TurnRequest): Promise<AgentResponse> {
  return request<AgentResponse>(
    "/agent/turn",
    {
      method: "POST",
      body: JSON.stringify(requestInput),
    },
    true,
  );
}

export async function sendTurnStream(
  requestInput: TurnRequest,
  onEvent: (event: AgentStreamEvent) => void,
): Promise<AgentResponse> {
  const token = getToken();
  if (!token) throw new Error("Please sign in to continue.");

  const response = await fetch(`${API_BASE}/agent/turn/stream`, {
    method: "POST",
    headers: {
      "Content-Type": "application/json",
      Authorization: `Bearer ${token}`,
    },
    body: JSON.stringify(requestInput),
  });
  if (!response.ok) {
    throw new Error(`Genie stream failed (${response.status})`);
  }
  if (!response.body) throw new Error("Streaming is unavailable");

  const reader = response.body.getReader();
  const decoder = new TextDecoder();
  let buffer = "";
  let finalResponse: AgentResponse | null = null;

  while (true) {
    const chunk = await reader.read();
    if (chunk.done) break;
    buffer += decoder.decode(chunk.value, { stream: true });
    const blocks = buffer.split("\n\n");
    buffer = blocks.pop() ?? "";
    for (const block of blocks) {
      const dataLine = block
        .split("\n")
        .find((line) => line.startsWith("data: "));
      if (!dataLine) continue;
      const event = JSON.parse(dataLine.slice(6)) as AgentStreamEvent;
      onEvent(event);
      if (event.type === "done" && event.response) {
        finalResponse = event.response;
      }
    }
  }

  if (!finalResponse) throw new Error("Genie stream ended without a response");
  return finalResponse;
}

export async function getEvalSummary(): Promise<EvalSummary> {
  return request<EvalSummary>("/eval/summary");
}
