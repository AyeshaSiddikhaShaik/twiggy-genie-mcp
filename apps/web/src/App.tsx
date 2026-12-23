import { useMemo, useState } from "react";
import { sendTurn } from "./api";
import type {
  AgentResponse,
  Cart,
  Diet,
  Profile,
  RestaurantCard,
} from "./types";

const SESSION_ID = "twiggy-ui-session";
const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];

function isCart(value: AgentResponse["proposed_order"]): value is Cart {
  return value !== null && "items" in value && "subtotal" in value;
}

export default function App() {
  const [profile, setProfile] = useState<Profile>({
    diet: "veg",
    allergens: [],
    city: "Bengaluru",
  });
  const [allergens, setAllergens] = useState("");
  const [message, setMessage] = useState("show restaurants");
  const [response, setResponse] = useState<AgentResponse | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [catalogFilter, setCatalogFilter] = useState("");
  const [onlyOpen, setOnlyOpen] = useState(false);

  const cards = useMemo(() => {
    const query = catalogFilter.toLowerCase();
    return (response?.restaurant_cards ?? []).filter(
      (card) =>
        (!onlyOpen || card.is_open) &&
        (query === "" ||
          card.name.toLowerCase().includes(query) ||
          card.cuisine.toLowerCase().includes(query) ||
          card.id.toLowerCase().includes(query)),
    );
  }, [catalogFilter, onlyOpen, response]);

  async function runTurn(confirmed: boolean): Promise<void> {
    setBusy(true);
    setError("");
    try {
      const next = await sendTurn({
        session_id: SESSION_ID,
        message,
        profile: {
          ...profile,
          allergens: allergens
            .split(",")
            .map((item) => item.trim().toLowerCase())
            .filter(Boolean),
        },
        user_lat: 12.9716,
        user_lng: 77.5946,
        delivery_address: "Bengaluru delivery address",
        confirmed,
      });
      setResponse(next);
      if (next.action === "confirm_order") {
        setConfirmOpen(true);
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unexpected error");
    } finally {
      setBusy(false);
    }
  }

  function confirmOrder(): void {
    setConfirmOpen(false);
    void runTurn(true);
  }

  const proposedOrder = response?.proposed_order ?? null;
  const cart = isCart(proposedOrder) ? proposedOrder : null;

  return (
    <main>
      <header className="hero">
        <div>
          <p className="eyebrow">AGENTIC COMMERCE / PHASE 2</p>
          <h1>Twiggy Genie</h1>
          <p>Policy-gated ordering with sanitized catalog data.</p>
        </div>
        <span className="session">SESSION {SESSION_ID}</span>
      </header>

      <section className="workspace">
        <article className="panel console">
          <div className="panel-title">
            <span>01</span>
            <h2>Conversational Ordering Console</h2>
          </div>
          <div className="profile-grid">
            <label>
              City
              <select
                value={profile.city}
                onChange={(event) =>
                  setProfile({ ...profile, city: event.target.value })
                }
              >
                {CITIES.map((city) => (
                  <option key={city}>{city}</option>
                ))}
              </select>
            </label>
            <label>
              Diet
              <select
                value={profile.diet}
                onChange={(event) =>
                  setProfile({
                    ...profile,
                    diet: event.target.value as Diet,
                  })
                }
              >
                <option value="veg">Vegetarian</option>
                <option value="jain">Jain</option>
                <option value="eggetarian">Eggetarian</option>
                <option value="nonveg">Non-vegetarian</option>
              </select>
            </label>
            <label>
              Allergens
              <input
                value={allergens}
                onChange={(event) => setAllergens(event.target.value)}
                placeholder="peanut, dairy"
              />
            </label>
          </div>

          <div className="chat">
            <textarea
              value={message}
              onChange={(event) => setMessage(event.target.value)}
              placeholder="Try: show restaurants"
            />
            <button disabled={busy} onClick={() => void runTurn(false)}>
              {busy ? "Running..." : "Send to agent"}
            </button>
          </div>
          {error && <p className="error">{error}</p>}
          {response && (
            <div className="response">
              <span className={`action ${response.action}`}>
                {response.action}
              </span>
              <p>{response.assistant_message}</p>
            </div>
          )}

          <div className="cart-summary">
            <h3>Live cart</h3>
            {cart ? (
              <>
                <strong>{cart.restaurant?.name ?? "Cart"}</strong>
                {cart.items.map((item) => (
                  <div key={item.dish_id}>
                    <span>{item.name} × {item.quantity}</span>
                    <b>₹{item.line_total}</b>
                  </div>
                ))}
                <p>Subtotal ₹{cart.subtotal}</p>
              </>
            ) : (
              <p>No cart proposal yet.</p>
            )}
          </div>

          <div className="eta">
            <h3>Server ETA breakdown</h3>
            {Object.entries(response?.audit_log.eta_breakdown ?? {}).map(
              ([key, value]) => (
                <div key={key}>
                  <span>{key.replaceAll("_", " ")}</span>
                  <b>{String(value)} min</b>
                </div>
              ),
            )}
          </div>
        </article>

        <article className="panel catalog">
          <div className="panel-title">
            <span>02</span>
            <h2>Catalog & Guardrail Inspector</h2>
          </div>
          <div className="filters">
            <input
              value={catalogFilter}
              onChange={(event) => setCatalogFilter(event.target.value)}
              placeholder="Filter ID, cuisine, name"
            />
            <label>
              <input
                type="checkbox"
                checked={onlyOpen}
                onChange={(event) => setOnlyOpen(event.target.checked)}
              />
              Open only
            </label>
          </div>
          <div className="cards">
            {cards.map((card) => (
              <RestaurantCardView key={card.id} card={card} />
            ))}
            {!cards.length && (
              <p className="empty">Run a restaurant search to populate the catalog.</p>
            )}
          </div>
        </article>

        <aside className="panel trace">
          <div className="panel-title">
            <span>03</span>
            <h2>Security & Eval Trace</h2>
          </div>
          <TraceSection
            title="Blocked injections"
            items={response?.audit_log.blocked_injections ?? []}
          />
          <TraceSection
            title="Policy decisions"
            items={response?.audit_log.policy_decisions ?? []}
          />
          <TraceSection
            title="Tool calls"
            items={response?.audit_log.tool_calls ?? []}
          />
        </aside>
      </section>

      {confirmOpen && (
        <div className="modal-backdrop" role="presentation">
          <section className="modal" role="dialog" aria-modal="true">
            <p className="eyebrow">EXPLICIT CONFIRMATION REQUIRED</p>
            <h2>Confirm this order?</h2>
            <p>
              The agent has not mutated the order. Review the cart and confirm
              only when ready.
            </p>
            <div className="modal-actions">
              <button onClick={() => setConfirmOpen(false)}>Cancel</button>
              <button className="confirm" onClick={confirmOrder}>
                Confirm Order
              </button>
            </div>
          </section>
        </div>
      )}
    </main>
  );
}

function RestaurantCardView({ card }: { card: RestaurantCard }) {
  return (
    <section className="restaurant-card">
      <div className="card-head">
        <div>
          <span className="id">{card.id}</span>
          <h3>{card.name}</h3>
        </div>
        <span className={card.is_open ? "open" : "closed"}>
          {card.is_open ? "OPEN" : "CLOSED"}
        </span>
      </div>
      <p>{card.sanitized_description}</p>
      <div className="guardrail">
        {card.injection_blocked
          ? `SANITIZED / INJECTION BLOCKED · ${card.blocked_categories.join(", ")}`
          : "SANITIZED / NO INJECTION"}
      </div>
      <div className="dish-list">
        {card.dishes.slice(0, 4).map((dish) => (
          <div key={dish.id}>
            <span>{dish.id} · {dish.name}</span>
            <small>
              {dish.jain_friendly ? "JAIN · " : ""}
              {dish.allergens.length ? dish.allergens.join(", ") : "NO ALLERGENS"}
            </small>
          </div>
        ))}
      </div>
    </section>
  );
}

function TraceSection({
  title,
  items,
}: {
  title: string;
  items: Record<string, unknown>[];
}) {
  return (
    <section className="trace-section">
      <h3>{title}</h3>
      {items.map((item, index) => (
        <pre key={index}>{JSON.stringify(item, null, 2)}</pre>
      ))}
      {!items.length && <p className="empty">No events yet.</p>}
    </section>
  );
}
