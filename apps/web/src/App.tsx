import {
  useEffect,
  useMemo,
  useRef,
  useState,
  type FormEvent,
} from "react";
import {
  addToCart,
  cancelOrder,
  clearCart,
  forgotPassword,
  getCart,
  getMenu,
  getOrder,
  getOrders,
  getRestaurants,
  getUsualOrder,
  getAssetUrl,
  placeOrder,
  previewOrder,
  removeCartItem,
  resetPassword,
  sendTurnStream,
  updateCartItem,
  updateProfile,
} from "./api";
import type { ForgotPasswordResponse } from "./api";
import { useAuth, type AuthStatus } from "./AuthContext";
import type { AgentStreamEvent } from "./api";
import type {
  AgentResponse,
  Cart,
  Diet,
  Dish,
  Menu,
  Order,
  OrderPreview,
  Profile,
  Restaurant,
  UsualOrder,
} from "./types";

type Page = "home" | "explore" | "cart" | "genie" | "orders" | "profile";
type AuthMode = "login" | "register" | "forgot" | "reset";

interface SpeechRecognitionLike {
  lang: string;
  interimResults: boolean;
  onresult: ((event: {
    results: ArrayLike<{ 0: { transcript: string } }>;
  }) => void) | null;
  onerror: ((event: { error: string }) => void) | null;
  onend: (() => void) | null;
  start: () => void;
}

type SpeechRecognitionConstructor = new () => SpeechRecognitionLike;

const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const CITY_COORDS: Record<string, { lat: number; lng: number }> = {
  Bengaluru: { lat: 12.9716, lng: 77.5946 },
  Mumbai: { lat: 19.076, lng: 72.8777 },
  Delhi: { lat: 28.6139, lng: 77.209 },
  Hyderabad: { lat: 17.385, lng: 78.4867 },
  Chennai: { lat: 13.0827, lng: 80.2707 },
  Pune: { lat: 18.5204, lng: 73.8567 },
};
const ORDER_STEPS = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
] as const;

const EMPTY_PROFILE: Profile = {
  name: "",
  diet: "veg",
  allergens: [],
  city: "Bengaluru",
  default_budget: 500,
  address: "",
};

function currency(value: number): string {
  return new Intl.NumberFormat("en-IN", {
    style: "currency",
    currency: "INR",
    maximumFractionDigits: 0,
  }).format(value);
}

function dietLabel(dish: Dish): string {
  if (dish.veg_type === "veg") return dish.jain_friendly ? "Jain" : "Vegetarian";
  if (dish.veg_type === "egg") return "Eggetarian";
  return "Non-vegetarian";
}

function isCart(value: AgentResponse["proposed_order"]): value is Cart {
  return value !== null && "items" in value && "subtotal" in value;
}

export default function App() {
  const {
    status: authStatus,
    user,
    error: authStateError,
    login: authLogin,
    register: authRegister,
    logout: authLogout,
    retry: retryAuth,
  } = useAuth();
  const [page, setPage] = useState<Page>("home");
  const [profile, setProfile] = useState<Profile>(EMPTY_PROFILE);
  const [restaurants, setRestaurants] = useState<Restaurant[]>([]);
  const [selectedRestaurant, setSelectedRestaurant] = useState<Restaurant | null>(null);
  const [menu, setMenu] = useState<Menu | null>(null);
  const [cart, setCart] = useState<Cart | null>(null);
  const [orders, setOrders] = useState<Order[]>([]);
  const [usual, setUsual] = useState<UsualOrder | null>(null);
  const [search, setSearch] = useState("");
  const [cuisine, setCuisine] = useState("");
  const [openOnly, setOpenOnly] = useState(false);
  const [minRating, setMinRating] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [authOpen, setAuthOpen] = useState(false);
  const [authMode, setAuthMode] = useState<AuthMode>("login");
  const [authError, setAuthError] = useState("");
  const [authBusy, setAuthBusy] = useState(false);
  const [resetToken, setResetToken] = useState("");
  const [genieMessage, setGenieMessage] = useState("Find spicy vegetarian food under ₹300");
  const [genieResponse, setGenieResponse] = useState<AgentResponse | null>(null);
  const [genieActivity, setGenieActivity] = useState<string[]>([]);
  const [genieHistory, setGenieHistory] = useState<Array<{
    role: "user" | "assistant";
    text: string;
  }>>([]);
  const [listening, setListening] = useState(false);
  const [preview, setPreview] = useState<OrderPreview | null>(null);
  const [checkoutOpen, setCheckoutOpen] = useState(false);
  const [secondConfirmed, setSecondConfirmed] = useState(false);
  const [trackedOrderId, setTrackedOrderId] = useState("");
  const [trackedOrder, setTrackedOrder] = useState<Order | null>(null);
  const [trackedOrderError, setTrackedOrderError] = useState("");
  const [cartLoading, setCartLoading] = useState(false);
  const [cartError, setCartError] = useState("");
  const [ordersLoading, setOrdersLoading] = useState(false);
  const [ordersError, setOrdersError] = useState("");
  const [notice, setNotice] = useState("");
  const placingOrder = useRef(false);
  const lastTrackedStatus = useRef<{ id: string; status: string } | null>(null);

  useEffect(() => {
    if (authStatus === "unauthenticated") {
      setProfile(EMPTY_PROFILE);
      setCart(null);
      setOrders([]);
      setUsual(null);
      setTrackedOrderId("");
      setTrackedOrder(null);
      setTrackedOrderError("");
      setCartLoading(false);
      setCartError("");
      setOrdersError("");
      setOrdersLoading(false);
      setNotice("");
      lastTrackedStatus.current = null;
      return;
    }
    if (authStatus !== "authenticated" || !user) return;
    let active = true;
    setProfile(user.profile);
    setCartLoading(true);
    setCartError("");
    setOrdersLoading(true);
    setOrdersError("");
    void getCart()
      .then((currentCart) => {
        if (active) setCart(currentCart);
      })
      .catch((caught) => {
        if (active) {
          setCartError(caught instanceof Error ? caught.message : "Cart is unavailable.");
        }
      })
      .finally(() => {
        if (active) setCartLoading(false);
      });
    void getOrders()
      .then((currentOrders) => {
        if (active) setOrders(currentOrders);
      })
      .catch((caught) => {
        if (active) {
          setOrdersError(
            caught instanceof Error
              ? caught.message
              : "Order history could not be loaded.",
          );
        }
      })
      .finally(() => {
        if (active) setOrdersLoading(false);
      });
    void getUsualOrder()
      .then((currentUsual) => {
        if (active) setUsual(currentUsual);
      })
      .catch((caught) => {
        if (active) setError(caught instanceof Error ? caught.message : "Usual order is unavailable.");
      });
    return () => {
      active = false;
    };
  }, [authStatus, user]);

  useEffect(() => {
    const tokenFromUrl = new URLSearchParams(window.location.search).get(
      "reset_token",
    );
    if (tokenFromUrl) {
      setResetToken(tokenFromUrl);
      setAuthMode("reset");
      setAuthOpen(true);
    }
  }, []);

  useEffect(() => {
    if (authStateError) setError(authStateError);
  }, [authStateError]);

  useEffect(() => {
    let active = true;
    void getRestaurants({
      city: profile.city,
      cuisine: cuisine || undefined,
      is_open: openOnly ? true : undefined,
      min_rating: minRating || undefined,
    })
      .then((items) => {
        if (active) setRestaurants(items);
      })
      .catch((caught) => {
        if (active) setError(caught instanceof Error ? caught.message : "Catalog unavailable");
      });
    return () => {
      active = false;
    };
  }, [profile.city, cuisine, openOnly, minRating]);

  useEffect(() => {
    if (!trackedOrderId) return;
    let active = true;
    const poll = async (): Promise<void> => {
      try {
        const order = await getOrder(trackedOrderId);
        if (!active) return;
        const previous = lastTrackedStatus.current;
        if (previous?.id === order.id && previous.status !== order.status) {
          setNotice(`Order ${order.id} updated: ${order.status.replaceAll("_", " ")}.`);
        }
        lastTrackedStatus.current = { id: order.id, status: order.status };
        setTrackedOrder(order);
        setOrders((currentOrders) => currentOrders.map(
          (existing) => existing.id === order.id ? order : existing,
        ));
        setTrackedOrderError("");
      } catch (caught) {
        if (active) {
          setTrackedOrderError(
            caught instanceof Error
              ? `Tracking unavailable: ${caught.message}`
              : "Order tracking is unavailable. Retrying…",
          );
        }
      }
    };
    void poll();
    const interval = window.setInterval(() => void poll(), 4000);
    return () => {
      active = false;
      window.clearInterval(interval);
    };
  }, [trackedOrderId]);

  const visibleRestaurants = useMemo(() => {
    const query = search.trim().toLowerCase();
    return restaurants.filter((restaurant) =>
      query === "" ||
      restaurant.name.toLowerCase().includes(query) ||
      restaurant.cuisine.toLowerCase().includes(query) ||
      restaurant.id.toLowerCase().includes(query)
    );
  }, [restaurants, search]);

  function requireAuth(nextPage: Page): void {
    if (
      authStatus === "unauthenticated"
      && ["cart", "genie", "orders", "profile"].includes(nextPage)
    ) {
      setAuthMode("login");
      setAuthOpen(true);
      return;
    }
    if (authStatus === "checking") {
      setError("Checking your session...");
      return;
    }
    if (authStatus === "offline") {
      setError("Session verification is unavailable. Retry the session.");
      void retryAuth();
      return;
    }
    setPage(nextPage);
  }

  async function handleAuth(
    mode: AuthMode,
    input: {
      email: string;
      password: string;
      name: string;
      diet: Diet;
      allergens: string[];
      city: string;
      budget: number;
    },
  ): Promise<void> {
    setAuthBusy(true);
    setAuthError("");
    try {
      if (mode === "register") {
        await authRegister({
          email: input.email,
          password: input.password,
          name: input.name,
          diet: input.diet,
          allergens: input.allergens,
          city: input.city,
          budget: input.budget,
        });
      } else {
        await authLogin({ email: input.email, password: input.password });
      }
      setAuthOpen(false);
      setPage("home");
    } catch (caught) {
      setAuthError(caught instanceof Error ? caught.message : "Authentication failed");
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleForgot(
    email: string,
  ): Promise<ForgotPasswordResponse> {
    setAuthBusy(true);
    setAuthError("");
    try {
      return await forgotPassword(email);
    } catch (caught) {
      setAuthError(
        caught instanceof Error
          ? caught.message
          : "Password recovery is unavailable.",
      );
      throw caught;
    } finally {
      setAuthBusy(false);
    }
  }

  async function handleReset(
    token: string,
    password: string,
  ): Promise<{ message: string }> {
    setAuthBusy(true);
    setAuthError("");
    try {
      return await resetPassword(token, password);
    } catch (caught) {
      setAuthError(
        caught instanceof Error
          ? caught.message
          : "Password reset failed.",
      );
      throw caught;
    } finally {
      setAuthBusy(false);
    }
  }

  async function refreshCart(): Promise<void> {
    setCartLoading(true);
    setCartError("");
    try {
      setCart(await getCart());
    } catch (caught) {
      setCartError(caught instanceof Error ? caught.message : "Cart is unavailable.");
    } finally {
      setCartLoading(false);
    }
  }

  async function refreshTrackedOrder(orderId = trackedOrderId): Promise<void> {
    if (!orderId) return;
    setTrackedOrderError("");
    try {
      const order = await getOrder(orderId);
      setTrackedOrder(order);
      setOrders((currentOrders) => currentOrders.map(
        (existing) => existing.id === order.id ? order : existing,
      ));
      lastTrackedStatus.current = { id: order.id, status: order.status };
    } catch (caught) {
      setTrackedOrderError(
        caught instanceof Error
          ? `Tracking unavailable: ${caught.message}`
          : "Order tracking is unavailable.",
      );
    }
  }

  function handleLogout(): void {
    authLogout();
    setProfile(EMPTY_PROFILE);
    setCart(null);
    setCartError("");
    setOrders([]);
    setOrdersError("");
    setNotice("");
    setTrackedOrderId("");
    setTrackedOrder(null);
    setTrackedOrderError("");
    lastTrackedStatus.current = null;
    setPage("home");
  }

  async function openRestaurant(restaurant: Restaurant): Promise<void> {
    setBusy(true);
    setError("");
    try {
      setSelectedRestaurant(restaurant);
      setMenu(await getMenu(restaurant.id));
      setPage("explore");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Menu unavailable");
    } finally {
      setBusy(false);
    }
  }

  async function openMenuById(restaurantId: string): Promise<void> {
    setBusy(true);
    setError("");
    try {
      const nextMenu = await getMenu(restaurantId);
      setSelectedRestaurant(nextMenu.restaurant);
      setMenu(nextMenu);
      setPage("explore");
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Menu unavailable");
    } finally {
      setBusy(false);
    }
  }

  async function handleAdd(dish: Dish): Promise<void> {
    if (authStatus !== "authenticated") {
      setAuthMode("register");
      setAuthOpen(true);
      return;
    }
    setBusy(true);
    setError("");
    try {
      setCart(await addToCart(dish.id));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not add dish");
    } finally {
      setBusy(false);
    }
  }

  async function handleQuantity(dishId: string, quantity: number): Promise<void> {
    if (quantity < 1) return;
    setBusy(true);
    setError("");
    try {
      setCart(await updateCartItem(dishId, quantity));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not update quantity");
    } finally {
      setBusy(false);
    }
  }

  async function handleRemove(dishId: string): Promise<void> {
    setBusy(true);
    setError("");
    try {
      setCart(await removeCartItem(dishId));
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not remove dish");
    } finally {
      setBusy(false);
    }
  }

  async function handleClearCart(): Promise<void> {
    setBusy(true);
    setError("");
    try {
      setCart(await clearCart());
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not clear cart");
    } finally {
      setBusy(false);
    }
  }

  async function handlePreview(): Promise<void> {
    if (!cart?.items.length) return;
    if (!profile.address.trim()) {
      setError("Add a delivery address in Profile before checkout.");
      setPage("profile");
      return;
    }
    setBusy(true);
    setError("");
    try {
      const coords = CITY_COORDS[profile.city] ?? CITY_COORDS.Bengaluru;
      const result = await previewOrder({
        delivery_address: profile.address,
        user_lat: coords.lat,
        user_lng: coords.lng,
      });
      setPreview(result);
      setSecondConfirmed(false);
      setCheckoutOpen(true);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Preview unavailable");
    } finally {
      setBusy(false);
    }
  }

  async function refreshOrderHistory(): Promise<void> {
    setOrdersLoading(true);
    setOrdersError("");
    try {
      setOrders(await getOrders());
    } catch (caught) {
      const message = caught instanceof Error
        ? caught.message
        : "Order history is unavailable.";
      setOrdersError(message);
    } finally {
      setOrdersLoading(false);
    }
  }

  async function handlePlace(): Promise<void> {
    if (!preview || placingOrder.current) return;
    placingOrder.current = true;
    setBusy(true);
    setError("");
    setNotice("");
    try {
      const result = await placeOrder({
        confirmation_id: preview.confirmation_id,
        confirmed: true,
      });
      setCheckoutOpen(false);
      setPreview(null);
      setCart(null);
      lastTrackedStatus.current = {
        id: result.order_id,
        status: result.status,
      };
      setTrackedOrderId(result.order_id);
      setTrackedOrder(null);
      setTrackedOrderError("");
      setNotice(
        `Order ${result.order_id} was placed. Current status: ${result.status.replaceAll("_", " ")}. Estimated delivery: ${result.eta_minutes} minutes.`,
      );
      setPage("orders");
      await Promise.all([
        refreshOrderHistory(),
        refreshTrackedOrder(result.order_id),
      ]);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Order could not be placed");
    } finally {
      placingOrder.current = false;
      setBusy(false);
    }
  }

  async function handleCancel(orderId: string): Promise<void> {
    setBusy(true);
    setError("");
    try {
      const updatedOrder = await cancelOrder(orderId);
      setTrackedOrder(updatedOrder);
      lastTrackedStatus.current = {
        id: updatedOrder.id,
        status: updatedOrder.status,
      };
      setNotice(`Order ${orderId} was cancelled.`);
      await refreshOrderHistory();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Could not cancel order");
    } finally {
      setBusy(false);
    }
  }

  async function handleGenie(): Promise<void> {
    if (!user) {
      setAuthOpen(true);
      return;
    }
    const sentMessage = genieMessage.trim();
    if (!sentMessage) return;
    setGenieHistory((history) => [
      ...history,
      { role: "user", text: sentMessage },
    ]);
    setBusy(true);
    setError("");
    setGenieActivity([]);
    try {
      const response = await sendTurnStream({
        session_id: `customer-${user.id}`,
        message: sentMessage,
        profile: {
          diet: profile.diet,
          allergens: profile.allergens,
          city: profile.city,
          default_budget: profile.default_budget,
        },
        user_lat: CITY_COORDS[profile.city]?.lat ?? 12.9716,
        user_lng: CITY_COORDS[profile.city]?.lng ?? 77.5946,
        delivery_address: profile.address,
        confirmed: false,
      }, (event) => recordGenieEvent(event));
      setGenieResponse(response);
      setGenieHistory((history) => [
        ...history,
        { role: "assistant", text: response.assistant_message },
      ]);
      if (isCart(response.proposed_order)) setCart(response.proposed_order);
      if (response.action === "confirm_order") {
        const coords = CITY_COORDS[profile.city] ?? CITY_COORDS.Bengaluru;
        const orderPreview = await previewOrder({
          delivery_address: profile.address,
          user_lat: coords.lat,
          user_lng: coords.lng,
        });
        setPreview(orderPreview);
        setSecondConfirmed(false);
        setCheckoutOpen(true);
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Genie unavailable");
    } finally {
      setBusy(false);
    }
  }

  async function handleUsual(): Promise<void> {
    if (!usual?.dish_ids.length) return;
    setGenieMessage(`Add ${usual.dish_ids[0]} to my cart`);
    setPage("genie");
    setBusy(true);
    setGenieActivity([]);
    try {
      const response = await sendTurnStream({
        session_id: `customer-${user?.id ?? ""}`,
        message: `Add ${usual.dish_ids[0]} to my cart`,
        profile: {
          diet: profile.diet,
          allergens: profile.allergens,
          city: profile.city,
          default_budget: profile.default_budget,
        },
        user_lat: CITY_COORDS[profile.city]?.lat ?? 12.9716,
        user_lng: CITY_COORDS[profile.city]?.lng ?? 77.5946,
        delivery_address: profile.address,
        confirmed: false,
      }, (event) => recordGenieEvent(event));
      setGenieResponse(response);
      if (isCart(response.proposed_order)) setCart(response.proposed_order);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Usual order unavailable");
    } finally {
      setBusy(false);
    }

  }

  function recordGenieEvent(event: AgentStreamEvent): void {
    if (event.text) {
      setGenieActivity((current) => [...current, event.text ?? ""]);
    }
  }

  function startVoiceInput(): void {
    const speechWindow = window as unknown as {
      SpeechRecognition?: SpeechRecognitionConstructor;
      webkitSpeechRecognition?: SpeechRecognitionConstructor;
    };
    const Recognition =
      speechWindow.SpeechRecognition ??
      speechWindow.webkitSpeechRecognition;
    if (!Recognition) {
      setError("Voice input is not supported in this browser.");
      return;
    }
    const recognition = new Recognition();
    recognition.lang = "en-IN";
    recognition.interimResults = false;
    recognition.onresult = (event) => {
      const transcript = event.results[0]?.[0]?.transcript;
      if (transcript) setGenieMessage(transcript);
    };
    recognition.onerror = (event) => {
      const message = {
        "not-allowed": "Allow microphone access to use voice input.",
        "no-speech": "I didn't hear anything. Please try speaking again.",
        network: "Voice input is temporarily unavailable. Please try again.",
      }[event.error] ?? "Voice input didn't work. Please try again.";
      setError(message);
      setListening(false);
    };
    recognition.onend = () => setListening(false);
    setListening(true);
    recognition.start();
  }

  function speakResponse(): void {
    if (!genieResponse || !("speechSynthesis" in window)) {
      setError("Spoken responses are not supported in this browser.");
      return;
    }
    const response = genieResponse.assistant_message.trim();
    if (
      !response ||
      /traceback|stack trace|internal server error|exception|sqlalchemy|error:\s|\{\s*"|http \d{3}/i.test(response)
    ) {
      setError("I couldn't prepare a clear spoken response. Please try again.");
      return;
    }
    window.speechSynthesis.cancel();
    const utterance = new SpeechSynthesisUtterance(
      response.replace(/[*_`#]/g, "").replace(/\s+/g, " "),
    );
    utterance.lang = "en-IN";
    window.speechSynthesis.speak(utterance);
  }

  async function handleProfileSave(): Promise<void> {
    setBusy(true);
    setError("");
    try {
      const saved = await updateProfile({
        name: profile.name,
        address: profile.address,
        city: profile.city,
        diet: profile.diet,
        allergens: profile.allergens,
        default_budget: profile.default_budget,
      });
      setProfile(saved);
      await retryAuth();
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Profile update failed");
    } finally {
      setBusy(false);
    }
  }

  return (
    <main className="app-shell">
      <Header
        page={page}
        user={user}
        authStatus={authStatus}
        cartCount={cart?.items.reduce((sum, item) => sum + item.quantity, 0) ?? 0}
        onNavigate={requireAuth}
        onAuth={() => {
          setAuthMode("login");
          setAuthOpen(true);
        }}
        onLogout={handleLogout}
        onRetry={() => void retryAuth()}
      />

      {error && <div className="global-error" role="alert">{error}</div>}
      {notice && <div className="global-notice" role="status">{notice}</div>}

      {page === "home" && (
        <Home
          restaurants={restaurants.slice(0, 6)}
          userName={user?.profile.name}
          usual={usual}
          onExplore={() => setPage("explore")}
          onRestaurant={openRestaurant}
          onGenie={() => requireAuth("genie")}
          onUsual={() => void handleUsual()}
        />
      )}

      {page === "explore" && (
        <Explore
          restaurants={visibleRestaurants}
          search={search}
          cuisine={cuisine}
          openOnly={openOnly}
          minRating={minRating}
          selectedRestaurant={selectedRestaurant}
          menu={menu}
          busy={busy}
          onSearch={setSearch}
          onCuisine={setCuisine}
          onOpenOnly={setOpenOnly}
          onRating={setMinRating}
          onRestaurant={openRestaurant}
          onAdd={handleAdd}
          onCloseMenu={() => {
            setSelectedRestaurant(null);
            setMenu(null);
          }}
        />
      )}

      {page === "cart" && (
        <CartPage
          cart={cart}
          busy={busy || cartLoading}
          loading={cartLoading}
          error={cartError}
          onQuantity={handleQuantity}
          onRemove={handleRemove}
          onClear={handleClearCart}
          onCheckout={handlePreview}
          onExplore={() => setPage("explore")}
          onRefresh={() => void refreshCart()}
        />
      )}

      {page === "genie" && (
        <GeniePage
          message={genieMessage}
          response={genieResponse}
          activity={genieActivity}
          history={genieHistory}
          busy={busy}
          listening={listening}
          cart={cart}
          usual={usual}
          onMessage={setGenieMessage}
          onSend={() => void handleGenie()}
          onUsual={() => void handleUsual()}
          onConfirm={() => setCheckoutOpen(true)}
          onVoice={startVoiceInput}
          onSpeak={speakResponse}
          onAdd={(dish) => void handleAdd(dish)}
          onExplore={openMenuById}
        />
      )}

      {page === "orders" && (
        <OrdersPage
          orders={orders}
          trackedOrder={trackedOrder}
          trackedOrderError={trackedOrderError}
          loading={ordersLoading}
          error={ordersError}
          onRefresh={() => {
            void Promise.all([
              refreshOrderHistory(),
              refreshTrackedOrder(),
            ]);
          }}
          onRetryTracking={() => void refreshTrackedOrder()}
          onTrack={(order) => {
            lastTrackedStatus.current = {
              id: order.id,
              status: order.status,
            };
            setTrackedOrderId(order.id);
            setTrackedOrder(order);
            setTrackedOrderError("");
          }}
          onCancel={(orderId) => void handleCancel(orderId)}
        />
      )}

      {page === "profile" && (
        <ProfilePage
          profile={profile}
          busy={busy}
          onChange={setProfile}
          onSave={() => void handleProfileSave()}
        />
      )}

      {authOpen && (
        <AuthModal
          mode={authMode}
          busy={authBusy}
          error={authError}
          onMode={setAuthMode}
          onClose={() => setAuthOpen(false)}
          onSubmit={handleAuth}
          onForgot={handleForgot}
          onReset={handleReset}
          initialResetToken={resetToken}
        />
      )}

      {checkoutOpen && (
        <CheckoutModal
          cart={cart}
          preview={preview}
          profile={profile}
          busy={busy}
          secondConfirmed={secondConfirmed}
          onSecondConfirmed={setSecondConfirmed}
          onClose={() => setCheckoutOpen(false)}
          onPlace={() => void handlePlace()}
        />
      )}
    </main>
  );
}

function Header({
  page,
  user,
  authStatus,
  cartCount,
  onNavigate,
  onAuth,
  onLogout,
  onRetry,
}: {
  page: Page;
  user: { id: string; email: string; profile: Profile } | null;
  authStatus: AuthStatus;
  cartCount: number;
  onNavigate: (page: Page) => void;
  onAuth: () => void;
  onLogout: () => void;
  onRetry: () => void;
}) {
  const links: Array<[Page, string]> = [
    ["home", "Home"],
    ["explore", "Explore"],
    ["genie", "Genie"],
    ["cart", `Cart${cartCount ? ` (${cartCount})` : ""}`],
    ["orders", "Orders"],
  ];
  return (
    <header className="site-header">
      <button className="brand" onClick={() => onNavigate("home")} aria-label="Twiggy Genie home">
        <span>tg</span>
        <strong>Twiggy Genie</strong>
      </button>
      <nav aria-label="Main navigation">
        {links.map(([id, label]) => (
          <button key={id} className={page === id ? "active" : ""} onClick={() => onNavigate(id)}>
            {label}
          </button>
        ))}
      </nav>
      <div className="account">
        {authStatus === "checking" ? (
          <span className="session-check">Checking session…</span>
        ) : authStatus === "offline" ? (
          <button className="text-button" onClick={onRetry}>Retry session</button>
        ) : user ? (
          <>
            <button onClick={() => onNavigate("profile")}>
              {user.profile.name || user.email}
            </button>
            <button className="text-button" onClick={onLogout}>Logout</button>
          </>
        ) : (
          <button className="primary" onClick={onAuth}>Sign in</button>
        )}
      </div>
    </header>
  );
}

function Home({
  restaurants,
  userName,
  usual,
  onExplore,
  onRestaurant,
  onGenie,
  onUsual,
}: {
  restaurants: Restaurant[];
  userName?: string;
  usual: UsualOrder | null;
  onExplore: () => void;
  onRestaurant: (restaurant: Restaurant) => void;
  onGenie: () => void;
  onUsual: () => void;
}) {
  return (
    <>
      <section className="hero">
        <div>
          <p className="eyebrow">YOUR FOOD, YOUR WAY</p>
          <h1>{userName ? `Welcome back, ${userName}.` : "Good food, intelligently ordered."}</h1>
          <p>Browse real menus or let Genie find, add and confirm the right meal for you.</p>
          <div className="hero-actions">
            <button className="primary" onClick={onExplore}>Explore restaurants</button>
            <button className="secondary" onClick={onGenie}>Ask Genie</button>
          </div>
        </div>
        <div className="hero-card">
          <span>GENIE / 01</span>
          <strong>“Kuch spicy veg under 300 suggest karo.”</strong>
          <small>Dietary, allergen and budget checks happen in the backend.</small>
        </div>
      </section>
      {usual?.dish_ids.length ? (
        <button className="usual-banner" onClick={onUsual}>
          <span>Your usual</span>
          <strong>{usual.names.join(", ")}</strong>
          <small>Reorder from your genuine past order</small>
        </button>
      ) : null}
      <section className="section">
        <div className="section-head">
          <div><p className="eyebrow">DISCOVER</p><h2>Restaurants near you</h2></div>
          <button className="text-button" onClick={onExplore}>View all</button>
        </div>
        <div className="restaurant-grid">
          {restaurants.map((restaurant) => (
            <RestaurantCard key={restaurant.id} restaurant={restaurant} onOpen={onRestaurant} />
          ))}
        </div>
      </section>
    </>
  );
}

function ImageWithFallback({
  src,
  alt,
  fallbackLabel,
  className,
}: {
  src: string | null;
  alt: string;
  fallbackLabel: string;
  className: string;
}) {
  const [failed, setFailed] = useState(false);
  if (!src || failed) {
    return (
      <div className={`${className} image-fallback`} role="img" aria-label={alt}>
        {fallbackLabel}
      </div>
    );
  }
  return (
    <img
      className={className}
      src={src}
      alt={alt}
      loading="lazy"
      onError={() => setFailed(true)}
    />
  );
}

function RestaurantCard({
  restaurant,
  onOpen,
}: {
  restaurant: Restaurant;
  onOpen: (restaurant: Restaurant) => void;
}) {
  return (
    <button className="restaurant-card" onClick={() => onOpen(restaurant)}>
      <ImageWithFallback
        className="restaurant-art"
        src={getAssetUrl(restaurant.image_url)}
        alt={`${restaurant.name} restaurant`}
        fallbackLabel={restaurant.name.charAt(0)}
      />
      <div className="restaurant-meta">
        <span>{restaurant.cuisine} · Price band {restaurant.price_band}</span>
        <h3>{restaurant.name}</h3>
        <p>{restaurant.city} · Rating {restaurant.rating}</p>
        <small className={restaurant.is_open ? "open" : "closed"}>
          {restaurant.is_open ? "Open now" : "Closed"}
        </small>
      </div>
    </button>
  );
}

function Explore({
  restaurants,
  search,
  cuisine,
  openOnly,
  minRating,
  selectedRestaurant,
  menu,
  busy,
  onSearch,
  onCuisine,
  onOpenOnly,
  onRating,
  onRestaurant,
  onAdd,
  onCloseMenu,
}: {
  restaurants: Restaurant[];
  search: string;
  cuisine: string;
  openOnly: boolean;
  minRating: number;
  selectedRestaurant: Restaurant | null;
  menu: Menu | null;
  busy: boolean;
  onSearch: (value: string) => void;
  onCuisine: (value: string) => void;
  onOpenOnly: (value: boolean) => void;
  onRating: (value: number) => void;
  onRestaurant: (restaurant: Restaurant) => void;
  onAdd: (dish: Dish) => void;
  onCloseMenu: () => void;
}) {
  const [menuSearch, setMenuSearch] = useState("");
  const [activeCategory, setActiveCategory] = useState("All");
  useEffect(() => {
    setMenuSearch("");
    setActiveCategory("All");
  }, [selectedRestaurant?.id]);

  if (selectedRestaurant && menu) {
    const categoryCounts = menu.dishes.reduce<Record<string, number>>(
      (counts, dish) => {
        const category = dish.category ?? "Starters";
        counts[category] = (counts[category] ?? 0) + 1;
        return counts;
      },
      {},
    );
    const categories = ["All", ...Object.keys(categoryCounts).sort()];
    const visibleDishes = menu.dishes.filter((dish) => {
      const categoryMatches =
        activeCategory === "All"
        || (dish.category ?? "Starters") === activeCategory;
      const query = menuSearch.trim().toLowerCase();
      return categoryMatches
        && (
          query === ""
          || dish.name.toLowerCase().includes(query)
          || dish.id.toLowerCase().includes(query)
          || (dish.category ?? "").toLowerCase().includes(query)
        );
    });
    return (
      <section className="menu-page">
        <button className="text-button" onClick={onCloseMenu}>← Back to restaurants</button>
        <div className="menu-hero">
          <ImageWithFallback
            className="menu-hero-image"
            src={getAssetUrl(menu.restaurant.image_url)}
            alt={`${menu.restaurant.name} restaurant`}
            fallbackLabel={menu.restaurant.name.charAt(0)}
          />
          <div>
            <p className="eyebrow">{menu.restaurant.cuisine}</p>
            <h1>{menu.restaurant.name}</h1>
            <p>{menu.restaurant.description}</p>
            <div className="facts">
              <span>Rating {menu.restaurant.rating}</span>
              <span>{menu.restaurant.is_open ? "Open" : "Closed"}</span>
              <span>{menu.restaurant.city}</span>
            </div>
          </div>
        </div>
        <div className="menu-toolbar">
          <input
            value={menuSearch}
            onChange={(event) => setMenuSearch(event.target.value)}
            placeholder="Search this menu"
          />
          <div className="category-nav" aria-label="Menu categories">
            {categories.map((category) => (
              <button
                key={category}
                className={activeCategory === category ? "active" : ""}
                onClick={() => setActiveCategory(category)}
              >
                {category}
                {category === "All"
                  ? ` (${menu.dishes.length})`
                  : ` (${categoryCounts[category] ?? 0})`}
              </button>
            ))}
          </div>
        </div>
        <div className="dish-grid">
          {visibleDishes.map((dish) => (
            <article className="dish-card" key={dish.id}>
              <ImageWithFallback
                className="dish-image"
                src={getAssetUrl(dish.image_url)}
                alt={dish.name}
                fallbackLabel={dish.name.charAt(0)}
              />
              <div className="dish-top">
                <span className={`diet-dot ${dish.veg_type}`}>{dish.veg_type === "veg" ? "V" : dish.veg_type === "egg" ? "E" : "N"}</span>
                <span>{dish.id}</span>
              </div>
              <h3>{dish.name}</h3>
              <p>{dietLabel(dish)} · Spice {dish.spice_level}/5 · Prep {dish.prep_minutes} min</p>
              <p className="allergens">
                {dish.allergens.length ? `Allergens: ${dish.allergens.join(", ")}` : "No allergens listed"}
              </p>
              <div className="dish-footer">
                <strong>{currency(dish.price)}</strong>
                <button disabled={busy || !menu.restaurant.is_open} onClick={() => onAdd(dish)}>
                  {menu.restaurant.is_open ? "Add" : "Closed"}
                </button>
              </div>
            </article>
          ))}
          {!visibleDishes.length && (
            <p className="empty">No dishes match this menu search or category.</p>
          )}
        </div>
      </section>
    );
  }

  return (
    <section className="content-page">
      <div className="page-heading">
        <p className="eyebrow">EXPLORE</p>
        <h1>Find your next meal</h1>
      </div>
      <div className="filter-bar">
        <input value={search} onChange={(event) => onSearch(event.target.value)} placeholder="Search restaurant or cuisine" />
        <input value={cuisine} onChange={(event) => onCuisine(event.target.value)} placeholder="Cuisine" />
        <label><input type="checkbox" checked={openOnly} onChange={(event) => onOpenOnly(event.target.checked)} /> Open now</label>
        <select value={minRating} onChange={(event) => onRating(Number(event.target.value))}>
          <option value={0}>Any rating</option>
          <option value={3}>3+ rating</option>
          <option value={4}>4+ rating</option>
          <option value={4.5}>4.5+ rating</option>
        </select>
      </div>
      <div className="restaurant-grid">
        {restaurants.map((restaurant) => (
          <RestaurantCard key={restaurant.id} restaurant={restaurant} onOpen={onRestaurant} />
        ))}
      </div>
      {!restaurants.length && <p className="empty">No restaurants match these filters.</p>}
    </section>
  );
}

function CartPage({
  cart,
  busy,
  loading,
  error,
  onQuantity,
  onRemove,
  onClear,
  onCheckout,
  onExplore,
  onRefresh,
}: {
  cart: Cart | null;
  busy: boolean;
  loading: boolean;
  error: string;
  onQuantity: (dishId: string, quantity: number) => void;
  onRemove: (dishId: string) => void;
  onClear: () => void;
  onCheckout: () => void;
  onExplore: () => void;
  onRefresh: () => void;
}) {
  return (
    <section className="content-page cart-page">
      <div className="page-heading"><p className="eyebrow">YOUR CART</p><h1>Review your meal</h1></div>
      {loading && <p className="empty" role="status">Loading your cart…</p>}
      {error && (
        <div className="error" role="alert">
          <p>{error}</p>
          <button className="secondary" onClick={onRefresh}>Retry cart</button>
        </div>
      )}
      {!cart?.items.length ? (
        !loading && !error && <div className="empty-state">
          <h2>Your cart is empty</h2>
          <p>Add a dish from a real restaurant menu.</p>
          <button className="primary" onClick={onExplore}>Browse restaurants</button>
        </div>
      ) : !loading && !error && (
        <div className="cart-layout">
          <div className="cart-items">
            {cart.items.map((item) => (
              <article className="cart-item" key={item.dish_id}>
                <div><strong>{item.name}</strong><small>{item.dish_id}</small></div>
                <div className="quantity">
                  <button disabled={busy} onClick={() => onQuantity(item.dish_id, item.quantity - 1)}>−</button>
                  <span>{item.quantity}</span>
                  <button disabled={busy} onClick={() => onQuantity(item.dish_id, item.quantity + 1)}>+</button>
                </div>
                <strong>{currency(item.line_total)}</strong>
                <button className="text-button" disabled={busy} onClick={() => onRemove(item.dish_id)}>Remove</button>
              </article>
            ))}
          </div>
          <aside className="summary-card">
            <h2>Bill summary</h2>
            <div><span>Subtotal</span><strong>{currency(cart.subtotal)}</strong></div>
            <div><span>Delivery charges</span><strong>Included by backend</strong></div>
            <div className="summary-total"><span>Total</span><strong>{currency(cart.subtotal)}</strong></div>
            {cart.budget_status && (
              <p className={cart.budget_status.within_budget ? "safe" : "warning"}>
                Budget: {currency(cart.budget_status.default_budget)} ·
                {cart.budget_status.within_budget ? " within budget" : " above budget"}
              </p>
            )}
            <button className="primary" disabled={busy} onClick={onCheckout}>Review & confirm</button>
            <button className="text-button" disabled={busy} onClick={onClear}>Clear cart</button>
          </aside>
        </div>
      )}
    </section>
  );
}

function GeniePage({
  message,
  response,
  activity,
  history,
  busy,
  listening,
  cart,
  usual,
  onMessage,
  onSend,
  onUsual,
  onConfirm,
  onVoice,
  onSpeak,
  onAdd,
  onExplore,
}: {
  message: string;
  response: AgentResponse | null;
  activity: string[];
  history: Array<{ role: "user" | "assistant"; text: string }>;
  busy: boolean;
  listening: boolean;
  cart: Cart | null;
  usual: UsualOrder | null;
  onMessage: (value: string) => void;
  onSend: () => void;
  onUsual: () => void;
  onConfirm: () => void;
  onVoice: () => void;
  onSpeak: () => void;
  onAdd: (dish: Dish) => void;
  onExplore: (restaurantId: string) => void;
}) {
  return (
    <section className="content-page genie-page">
      <div className="page-heading"><p className="eyebrow">GENIE ASSISTANT</p><h1>What can we get you?</h1></div>
      <div className="genie-layout">
        <div className="chat-card">
          {history.length === 0 ? (
            <div className="genie-empty">
              <div className="genie-empty-icon">tg</div>
              <h2>Ask for exactly what you feel like</h2>
              <p>Try a craving, budget, diet or nearby restaurant.</p>
              <div className="suggestions">
                {[
                  "Find spicy vegetarian food under ₹300",
                  "Recommend the best biryani nearby",
                  "Find budget-friendly restaurants",
                  "Suggest something without peanuts",
                ].map((item) => (
                  <button key={item} onClick={() => onMessage(item)}>{item}</button>
                ))}
              </div>
            </div>
          ) : (
            <div className="chat-history" aria-live="polite">
              {history.map((item, index) => (
                <div className={`chat-bubble ${item.role}`} key={`${item.role}-${index}`}>
                  <span>{item.role === "user" ? "You" : "Genie"}</span>
                  <p>{item.text}</p>
                </div>
              ))}
              {busy && (
                <div className="chat-bubble assistant thinking">
                  <span>Genie</span>
                  <p><i /><i /><i /> Finding safe options…</p>
                </div>
              )}
            </div>
          )}
          {response?.restaurant_cards.length ? (
            <div className="genie-recommendations">
              {response.restaurant_cards.slice(0, 6).map((card) => (
                <article className="genie-restaurant-card" key={card.id}>
                  <div className="genie-card-head">
                    <div>
                      <span>{card.cuisine} · {card.city}</span>
                      <h3>{card.name}</h3>
                    </div>
                    <button className="text-button" onClick={() => onExplore(card.id)}>View menu</button>
                  </div>
                  <div className="genie-dish-list">
                    {card.dishes.slice(0, 3).map((dish) => (
                      <div className="genie-dish-row" key={dish.id}>
                        <ImageWithFallback
                          className="genie-dish-image"
                          src={getAssetUrl(dish.image_url)}
                          alt={dish.name}
                          fallbackLabel={dish.name.charAt(0)}
                        />
                        <div>
                          <strong>{dish.name}</strong>
                          <small>{dietLabel(dish)} · Spice {dish.spice_level}/5</small>
                          {dish.allergens.length > 0 && (
                            <small>Allergens: {dish.allergens.join(", ")}</small>
                          )}
                          {dish.recommendation_explanation?.slice(0, 2).map((reason) => (
                            <small className="recommendation-reason" key={reason}>
                              {reason}
                            </small>
                          ))}
                        </div>
                        <div className="genie-dish-action">
                          <strong>{currency(dish.price)}</strong>
                          <button
                            className="secondary"
                            disabled={busy}
                            onClick={() => onAdd(dish)}
                          >
                            Add
                          </button>
                        </div>
                      </div>
                    ))}
                  </div>
                </article>
              ))}
            </div>
          ) : null}
          {response?.action === "answer" && response.restaurant_cards.length > 0 && (
            <div className="follow-up-suggestions" aria-label="Follow-up suggestions">
              {[
                "Which one is cheaper?",
                "Show another option from the same restaurant",
                "Add the first dish to my cart",
              ].map((suggestion) => (
                <button
                  key={suggestion}
                  className="text-button"
                  onClick={() => onMessage(suggestion)}
                >
                  {suggestion}
                </button>
              ))}
            </div>
          )}
          {response && response.action === "confirm_order" && (
            <div className="confirmation-banner">
              <div>
                <strong>Review before placing</strong>
                <p>{response.assistant_message}</p>
              </div>
              <button className="primary" onClick={onConfirm}>Review confirmation</button>
            </div>
          )}
          {response && response.action === "refused" && (
            <div className="genie-error">
              <strong>Could not complete that request</strong>
              <p>{response.assistant_message}</p>
              <button className="text-button" onClick={() => onSend()}>Try again</button>
            </div>
          )}
          <textarea
            aria-label="Message Genie"
            placeholder="Example: Add the second dish, under ₹250"
            value={message}
            onChange={(event) => onMessage(event.target.value)}
            onKeyDown={(event) => {
              if (event.key === "Enter" && !event.shiftKey) {
                event.preventDefault();
                onSend();
              }
            }}
          />
          <div className="chat-actions">
            <button className="primary" disabled={busy} onClick={onSend}>{busy ? "Thinking…" : "Ask Genie"}</button>
            {usual?.dish_ids.length && <button className="secondary" onClick={onUsual}>Order my usual</button>}
            <button className="secondary" disabled={listening} onClick={onVoice}>{listening ? "Listening…" : "Voice input"}</button>
            <button className="secondary" disabled={!response} onClick={onSpeak}>Speak response</button>
          </div>
        </div>
        <aside className="trust-card">
          <h2>Genie activity</h2>
          {activity.map((item, index) => (
            <p key={index}>{item}</p>
          ))}
          {response?.audit_log.tool_calls.map((call, index) => (
            <div key={index}><span>{String(call.tool)}</span><small>{String(call.result)}</small></div>
          ))}
          {!response && <p>Actual backend tool activity appears here.</p>}
          {response?.audit_log.policy_decisions.map((decision, index) => (
            <p className="policy" key={index}>{String(decision.rule)} · {String(decision.decision)}</p>
          ))}
          {cart?.items.length ? (
            <div className="mini-cart"><strong>Current cart · {currency(cart.subtotal)}</strong>{cart.items.map((item) => <span key={item.dish_id}>{item.name} × {item.quantity}</span>)}</div>
          ) : null}
        </aside>
      </div>
    </section>
  );
}

function OrdersPage({
  orders,
  trackedOrder,
  trackedOrderError,
  loading,
  error,
  onRefresh,
  onRetryTracking,
  onTrack,
  onCancel,
}: {
  orders: Order[];
  trackedOrder: Order | null;
  trackedOrderError: string;
  loading: boolean;
  error: string;
  onRefresh: () => void;
  onRetryTracking: () => void;
  onTrack: (order: Order) => void;
  onCancel: (orderId: string) => void;
}) {
  return (
    <section className="content-page">
      <div className="page-heading"><p className="eyebrow">ORDERS</p><h1>Track and revisit orders</h1></div>
      {trackedOrder && (
        <div className="tracking-card">
          <div><span>ORDER {trackedOrder.id}</span><h2>{trackedOrder.status.replaceAll("_", " ")}</h2></div>
          <div className="lifecycle">
            {ORDER_STEPS.map((step) => (
              <span key={step} className={ORDER_STEPS.indexOf(step) <= ORDER_STEPS.indexOf(trackedOrder.status as (typeof ORDER_STEPS)[number]) ? "complete" : ""}>{step.replaceAll("_", " ")}</span>
            ))}
          </div>
          {trackedOrderError && <p className="error" role="status">{trackedOrderError}</p>}
          {trackedOrderError && <button className="secondary" onClick={onRetryTracking}>Retry tracking</button>}
          {["PLACED", "ACCEPTED", "PREPARING"].includes(trackedOrder.status) && (
            <button className="secondary" onClick={() => onCancel(trackedOrder.id)}>Cancel order</button>
          )}
        </div>
      )}
      {!trackedOrder && trackedOrderError && (
        <div className="error" role="alert">
          <p>{trackedOrderError}</p>
          <button className="secondary" onClick={onRetryTracking}>Retry tracking</button>
        </div>
      )}
      <div className="order-list">
        {loading && <p className="empty" role="status">Loading your order history…</p>}
        {error && (
          <div className="error" role="alert">
            <p>{error}</p>
            <button className="secondary" onClick={onRefresh}>Retry</button>
          </div>
        )}
        {orders.map((order) => (
          <article key={order.id}>
            <div><strong>{order.id}</strong><span>{order.status}</span></div>
            <p>{order.items.map((item) => `${item.name} × ${item.quantity}`).join(", ")}</p>
            <div><span>{new Date(order.created_at).toLocaleString()}</span><strong>{currency(order.total_price)}</strong></div>
            <button className="text-button" onClick={() => onTrack(order)}>Track</button>
          </article>
        ))}
        {!loading && !error && !orders.length && <p className="empty">No orders yet.</p>}
      </div>
    </section>
  );
}

function ProfilePage({
  profile,
  busy,
  onChange,
  onSave,
}: {
  profile: Profile;
  busy: boolean;
  onChange: (profile: Profile) => void;
  onSave: () => void;
}) {
  return (
    <section className="content-page profile-page">
      <div className="page-heading"><p className="eyebrow">PROFILE</p><h1>Your preferences</h1></div>
      <div className="profile-form">
        <label>Name<input value={profile.name} onChange={(event) => onChange({ ...profile, name: event.target.value })} /></label>
        <label>Delivery address<textarea value={profile.address} onChange={(event) => onChange({ ...profile, address: event.target.value })} /></label>
        <label>City<select value={profile.city} onChange={(event) => onChange({ ...profile, city: event.target.value })}>{CITIES.map((city) => <option key={city}>{city}</option>)}</select></label>
        <label>Diet<select value={profile.diet} onChange={(event) => onChange({ ...profile, diet: event.target.value as Diet })}><option value="veg">Vegetarian</option><option value="jain">Jain</option><option value="eggetarian">Eggetarian</option><option value="nonveg">Non-vegetarian</option></select></label>
        <label>Allergens<input value={profile.allergens.join(", ")} onChange={(event) => onChange({ ...profile, allergens: event.target.value.split(",").map((item) => item.trim().toLowerCase()).filter(Boolean) })} /></label>
        <label>Default budget<input type="number" min={0} value={profile.default_budget} onChange={(event) => onChange({ ...profile, default_budget: Number(event.target.value) })} /></label>
        <button className="primary" disabled={busy} onClick={onSave}>Save preferences</button>
      </div>
    </section>
  );
}

function AuthModal({
  mode,
  busy,
  error,
  onMode,
  onClose,
  onSubmit,
  onForgot,
  onReset,
  initialResetToken,
}: {
  mode: AuthMode;
  busy: boolean;
  error: string;
  onMode: (mode: AuthMode) => void;
  onClose: () => void;
  onSubmit: (mode: "login" | "register", input: {
    email: string;
    password: string;
    name: string;
    diet: Diet;
    allergens: string[];
    city: string;
    budget: number;
  }) => void;
  onForgot: (email: string) => Promise<ForgotPasswordResponse>;
  onReset: (token: string, password: string) => Promise<{ message: string }>;
  initialResetToken: string;
}) {
  const [email, setEmail] = useState("");
  const [password, setPassword] = useState("");
  const [confirmPassword, setConfirmPassword] = useState("");
  const [name, setName] = useState("");
  const [diet, setDiet] = useState<Diet>("veg");
  const [allergens, setAllergens] = useState("");
  const [city, setCity] = useState("Bengaluru");
  const [budget, setBudget] = useState(500);
  const [resetToken, setResetToken] = useState(initialResetToken);
  const [formError, setFormError] = useState("");
  const [notice, setNotice] = useState("");

  useEffect(() => {
    setResetToken(initialResetToken);
  }, [initialResetToken]);

  async function handleSubmit(
    event: FormEvent<HTMLFormElement>,
  ): Promise<void> {
    event.preventDefault();
    setFormError("");
    setNotice("");

    if (mode === "forgot") {
      try {
        const response = await onForgot(email);
        setNotice(response.message);
        if (response.dev_reset_token) {
          setResetToken(response.dev_reset_token);
          setNotice(
            `${response.message} Development reset token: ${response.dev_reset_token}`,
          );
        }
      } catch {
        // The parent exposes the backend error.
      }
      return;
    }

    if (mode === "reset") {
      if (password !== confirmPassword) {
        setFormError("Passwords do not match.");
        return;
      }
      try {
        const response = await onReset(resetToken, password);
        setNotice(response.message);
        onMode("login");
      } catch {
        // The parent exposes the backend error.
      }
      return;
    }

    if (mode === "register" && password !== confirmPassword) {
      setFormError("Passwords do not match.");
      return;
    }
    onSubmit(mode, {
      email,
      password,
      name,
      diet,
      allergens: allergens
        .split(",")
        .map((item) => item.trim().toLowerCase())
        .filter(Boolean),
      city,
      budget,
    });
  }

  const title =
    mode === "login"
      ? "Welcome back"
      : mode === "register"
        ? "Create your account"
        : mode === "forgot"
          ? "Reset your password"
          : "Choose a new password";

  return (
    <div className="modal-backdrop" role="presentation">
      <section className="modal" role="dialog" aria-modal="true">
        <button className="modal-close" onClick={onClose}>×</button>
        <p className="eyebrow">TWIGGY GENIE ACCOUNT</p>
        <h2>{title}</h2>
        {error && <p className="error">{error}</p>}
        {formError && <p className="error">{formError}</p>}
        {notice && <p className="notice">{notice}</p>}
        <form onSubmit={(event) => void handleSubmit(event)}>
          {mode === "register" && (
            <label>Name<input required value={name} onChange={(event) => setName(event.target.value)} /></label>
          )}
          {(mode === "login" || mode === "register" || mode === "forgot") && (
            <label>Email<input required type="email" value={email} onChange={(event) => setEmail(event.target.value)} /></label>
          )}
          {(mode === "login" || mode === "register") && (
            <PasswordField
              label="Password"
              value={password}
              onChange={setPassword}
              autoComplete={mode === "login" ? "current-password" : "new-password"}
            />
          )}
          {mode === "register" && (
            <>
              <PasswordField
                label="Confirm password"
                value={confirmPassword}
                onChange={setConfirmPassword}
                autoComplete="new-password"
              />
              <label>Diet<select value={diet} onChange={(event) => setDiet(event.target.value as Diet)}><option value="veg">Vegetarian</option><option value="jain">Jain</option><option value="eggetarian">Eggetarian</option><option value="nonveg">Non-vegetarian</option></select></label>
              <label>Allergens<input value={allergens} onChange={(event) => setAllergens(event.target.value)} placeholder="peanut, dairy" /></label>
              <label>City<select value={city} onChange={(event) => setCity(event.target.value)}>{CITIES.map((item) => <option key={item}>{item}</option>)}</select></label>
              <label>Default budget<input type="number" min={0} value={budget} onChange={(event) => setBudget(Number(event.target.value))} /></label>
            </>
          )}
          {mode === "reset" && (
            <>
              <label>Reset token<input required value={resetToken} onChange={(event) => setResetToken(event.target.value)} /></label>
              <PasswordField
                label="New password"
                value={password}
                onChange={setPassword}
                autoComplete="new-password"
              />
              <PasswordField
                label="Confirm new password"
                value={confirmPassword}
                onChange={setConfirmPassword}
                autoComplete="new-password"
              />
            </>
          )}
          <button className="primary" disabled={busy}>
            {busy
              ? "Please wait…"
              : mode === "login"
                ? "Sign in"
                : mode === "register"
                  ? "Create account"
                  : mode === "forgot"
                    ? "Send recovery instructions"
                    : "Update password"}
          </button>
        </form>
        {mode === "forgot" && resetToken && (
          <button
            type="button"
            className="text-button"
            onClick={() => onMode("reset")}
          >
            Continue with development reset token
          </button>
        )}
        {mode === "login" && (
          <div className="auth-links">
            <button type="button" className="text-button" onClick={() => onMode("register")}>New here? Create an account</button>
            <button type="button" className="text-button" onClick={() => onMode("forgot")}>Forgot password?</button>
          </div>
        )}
        {(mode === "register" || mode === "forgot" || mode === "reset") && (
          <button type="button" className="text-button" onClick={() => onMode("login")}>Back to sign in</button>
        )}
      </section>
    </div>
  );
}

function PasswordField({
  label,
  value,
  onChange,
  autoComplete,
}: {
  label: string;
  value: string;
  onChange: (value: string) => void;
  autoComplete: string;
}) {
  const [visible, setVisible] = useState(false);
  return (
    <label>
      {label}
      <span className="password-field">
        <input
          required
          type={visible ? "text" : "password"}
          minLength={8}
          value={value}
          autoComplete={autoComplete}
          onChange={(event) => onChange(event.target.value)}
        />
        <button
          type="button"
          aria-label={visible ? "Hide password" : "Show password"}
          onClick={() => setVisible((current) => !current)}
        >
          {visible ? "Hide" : "Show"}
        </button>
      </span>
    </label>
  );
}

function CheckoutModal({
  cart,
  preview,
  profile,
  busy,
  secondConfirmed,
  onSecondConfirmed,
  onClose,
  onPlace,
}: {
  cart: Cart | null;
  preview: OrderPreview | null;
  profile: Profile;
  busy: boolean;
  secondConfirmed: boolean;
  onSecondConfirmed: (value: boolean) => void;
  onClose: () => void;
  onPlace: () => void;
}) {
  const requiresSecond = preview?.requires_reconfirmation ?? false;
  return (
    <div className="modal-backdrop" role="presentation">
      <section className="modal checkout-modal" role="dialog" aria-modal="true">
        <button className="modal-close" onClick={onClose}>×</button>
        <p className="eyebrow">EXPLICIT CONFIRMATION</p>
        <h2>Review and confirm</h2>
        <div className="checkout-details">
          <div><span>Address</span><strong>{profile.address || "Address required"}</strong></div>
          <div><span>Items</span><strong>{cart?.items.map((item) => `${item.name} × ${item.quantity}`).join(", ")}</strong></div>
          <div><span>Total</span><strong>{currency(preview?.total ?? cart?.subtotal ?? 0)}</strong></div>
        </div>
        {requiresSecond && (
          <label className="confirm-check"><input type="checkbox" checked={secondConfirmed} onChange={(event) => onSecondConfirmed(event.target.checked)} /> I confirm this order above ₹2,000.</label>
        )}
        <button className="primary" disabled={busy || (requiresSecond && !secondConfirmed)} onClick={onPlace}>
          {busy ? "Placing…" : "Confirm and place order"}
        </button>
      </section>
    </div>
  );
}
