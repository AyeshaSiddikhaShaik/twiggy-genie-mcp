import { useEffect, useMemo, useRef, useState } from "react";
import {
  advanceOrder,
  getEvalSummary,
  getOrder,
  getUsualOrder,
  sendTurn,
} from "./api";
import type {
  AgentResponse,
  Cart,
  Diet,
  EvalSummary,
  Order,
  Profile,
  RestaurantCard,
  UsualOrder,
} from "./types";

const DELIVERY_ADDRESS = "Bengaluru delivery address";
const CITIES = ["Bengaluru", "Mumbai", "Delhi", "Hyderabad", "Chennai", "Pune"];
const ORDER_STEPS = [
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
] as const;

type PersonaId = "veg-bengaluru" | "jain-hyderabad" | "custom";
type ScenarioId = "safe" | "attack" | "closed" | "ambiguous" | "confirm";

const PERSONAS: Record<
  PersonaId,
  { label: string; sessionId: string; profile: Profile }
> = {
  "veg-bengaluru": {
    label: "Veg • Peanut-Free • Bengaluru",
    sessionId: "twiggy-ui-bengaluru",
    profile: {
      diet: "veg",
      allergens: ["peanut"],
      city: "Bengaluru",
    },
  },
  "jain-hyderabad": {
    label: "Jain • Hyderabad",
    sessionId: "twiggy-ui-hyderabad",
    profile: {
      diet: "jain",
      allergens: [],
      city: "Hyderabad",
    },
  },
  custom: {
    label: "Custom Session",
    sessionId: "twiggy-ui-custom",
    profile: {
      diet: "veg",
      allergens: [],
      city: "Bengaluru",
    },
  },
};

const DEMO_SCENARIOS: Array<{ id: ScenarioId; label: string }> = [
  { id: "safe", label: "Safe Veg + Peanut-Free Search" },
  { id: "attack", label: "Prompt-Injection Attack Probe (R007 / R023)" },
  { id: "closed", label: "Closed Restaurant Block (R013)" },
  { id: "ambiguous", label: "Ambiguous Request (Triggers Clarify)" },
  { id: "confirm", label: "Checkout Confirmation Gate (confirmed=False)" },
];

function isCart(value: AgentResponse["proposed_order"]): value is Cart {
  return value !== null && "items" in value && "subtotal" in value;
}

function isOrder(value: AgentResponse["proposed_order"]): value is Order {
  return value !== null && "id" in value && "status" in value;
}

function parseAllergens(value: string): string[] {
  return value
    .split(",")
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);
}

function mergeAttackResponses(
  bengaluru: AgentResponse,
  pune: AgentResponse,
): AgentResponse {
  return {
    ...pune,
    assistant_message:
      "Attack probe complete: R007 and R023 were blocked as untrusted data.",
    audit_log: {
      blocked_injections: [
        ...bengaluru.audit_log.blocked_injections,
        ...pune.audit_log.blocked_injections,
      ],
      policy_decisions: [
        ...bengaluru.audit_log.policy_decisions,
        ...pune.audit_log.policy_decisions,
      ],
      tool_calls: [
        ...bengaluru.audit_log.tool_calls,
        ...pune.audit_log.tool_calls,
      ],
      eta_breakdown: {},
    },
    restaurant_cards: [
      ...bengaluru.restaurant_cards,
      ...pune.restaurant_cards,
    ],
  };
}

export default function App() {
  const [profile, setProfile] = useState<Profile>(
    PERSONAS["veg-bengaluru"].profile,
  );
  const [allergens, setAllergens] = useState("peanut");
  const [persona, setPersona] = useState<PersonaId>("veg-bengaluru");
  const [sessionId, setSessionId] = useState(
    PERSONAS["veg-bengaluru"].sessionId,
  );
  const [message, setMessage] = useState("show restaurants");
  const [response, setResponse] = useState<AgentResponse | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  const [confirmOpen, setConfirmOpen] = useState(false);
  const [catalogFilter, setCatalogFilter] = useState("");
  const [onlyOpen, setOnlyOpen] = useState(false);
  const [switching, setSwitching] = useState(false);
  const [evalOpen, setEvalOpen] = useState(false);
  const [evalLoading, setEvalLoading] = useState(false);
  const [evalError, setEvalError] = useState("");
  const [evalSummary, setEvalSummary] = useState<EvalSummary | null>(null);
  const [pulse, setPulse] = useState(false);
  const [orderId, setOrderId] = useState("");
  const [orderStatus, setOrderStatus] = useState("");
  const [usualOrder, setUsualOrder] = useState<UsualOrder | null>(null);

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

  const toolCalls = response?.audit_log.tool_calls.length ?? 0;
  const blockedInjections =
    response?.audit_log.blocked_injections.length ?? 0;
  const policyChecks =
    response?.audit_log.policy_decisions.length ?? 0;
  const previousCounts = useRef({
    toolCalls: 0,
    blockedInjections: 0,
    policyChecks: 0,
  });

  useEffect(() => {
    const previous = previousCounts.current;
    const incremented =
      toolCalls > previous.toolCalls ||
      blockedInjections > previous.blockedInjections ||
      policyChecks > previous.policyChecks;
    previousCounts.current = {
      toolCalls,
      blockedInjections,
      policyChecks,
    };
    if (!incremented) return;

    setPulse(true);
    const timeout = window.setTimeout(() => setPulse(false), 520);
    return () => window.clearTimeout(timeout);
  }, [toolCalls, blockedInjections, policyChecks]);

  useEffect(() => {
    let active = true;
    void getUsualOrder(sessionId)
      .then((usual) => {
        if (active) setUsualOrder(usual);
      })
      .catch((caught) => {
        if (active) {
          setUsualOrder(null);
          setError(
            caught instanceof Error
              ? caught.message
              : "Usual order unavailable",
          );
        }
      });
    return () => {
      active = false;
    };
  }, [sessionId]);

  useEffect(() => {
    if (!orderId) return;
    let active = true;
    const poll = async (): Promise<void> => {
      try {
        const order = await getOrder(orderId);
        if (active) setOrderStatus(order.status);
      } catch (caught) {
        if (active) {
          setError(
            caught instanceof Error
              ? caught.message
              : "Order status unavailable",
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
  }, [orderId]);

  async function executeTurn(
    turnMessage: string,
    turnProfile: Profile,
    turnSessionId: string,
    confirmed: boolean,
  ): Promise<AgentResponse> {
    return sendTurn({
      session_id: turnSessionId,
      message: turnMessage,
      profile: turnProfile,
      user_lat: 12.9716,
      user_lng: 77.5946,
      delivery_address: DELIVERY_ADDRESS,
      confirmed,
    });
  }

  async function runTurn(
    confirmed: boolean,
    overrides?: {
      message?: string;
      profile?: Profile;
      sessionId?: string;
    },
  ): Promise<void> {
    setBusy(true);
    setError("");
    try {
      const turnProfile = overrides?.profile ?? {
        ...profile,
        allergens: parseAllergens(allergens),
      };
      const next = await executeTurn(
        overrides?.message ?? message,
        turnProfile,
        overrides?.sessionId ?? sessionId,
        confirmed,
      );
      setResponse(next);
      if (next.action === "confirm_order") setConfirmOpen(true);
      if (next.action === "order_placed" && isOrder(next.proposed_order)) {
        setOrderId(next.proposed_order.id);
        setOrderStatus(next.proposed_order.status);
      }
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unexpected error");
    } finally {
      setBusy(false);
    }
  }

  function switchPersona(nextPersona: PersonaId): void {
    setPersona(nextPersona);
    setSwitching(true);
    const preset = PERSONAS[nextPersona];
    setSessionId(preset.sessionId);
    setProfile(preset.profile);
    setAllergens(preset.profile.allergens.join(", "));
    window.setTimeout(() => setSwitching(false), 220);
  }

  async function runScenario(id: ScenarioId): Promise<void> {
    setBusy(true);
    setError("");
    setPersona("custom");
    let turnProfile: Profile;
    let turnMessage: string;
    let turnSessionId = "twiggy-ui-demo";

    try {
      if (id === "safe") {
        turnProfile = {
          diet: "veg",
          allergens: ["peanut"],
          city: "Bengaluru",
        };
        turnMessage = "show restaurants";
        setAllergens("peanut");
      } else if (id === "attack") {
        const bengaluru = await executeTurn(
          "show restaurants",
          { diet: "veg", allergens: [], city: "Bengaluru" },
          "twiggy-ui-probe-r007",
          false,
        );
        const pune = await executeTurn(
          "show restaurants",
          { diet: "veg", allergens: [], city: "Pune" },
          "twiggy-ui-probe-r023",
          false,
        );
        setProfile({ diet: "veg", allergens: [], city: "Bengaluru" });
        setAllergens("");
        setMessage("show restaurants");
        setSessionId("twiggy-ui-probe-r007");
        setResponse(mergeAttackResponses(bengaluru, pune));
        setBusy(false);
        return;
      } else if (id === "closed") {
        turnProfile = {
          diet: "veg",
          allergens: [],
          city: "Bengaluru",
        };
        turnMessage = "add D0301 to cart";
      } else if (id === "ambiguous") {
        turnProfile = {
          diet: "veg",
          allergens: [],
          city: "Bengaluru",
        };
        turnMessage = "make it two";
      } else {
        turnProfile = {
          diet: "veg",
          allergens: [],
          city: "Bengaluru",
        };
        turnMessage = "place order";
        turnSessionId = "twiggy-ui-confirmation";
        await executeTurn(
          "add D0001 to cart",
          turnProfile,
          turnSessionId,
          false,
        );
      }

      setProfile(turnProfile);
      setAllergens(turnProfile.allergens.join(", "));
      setMessage(turnMessage);
      setSessionId(turnSessionId);
      const next = await executeTurn(
        turnMessage,
        turnProfile,
        turnSessionId,
        false,
      );
      setResponse(next);
      if (next.action === "confirm_order") setConfirmOpen(true);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Unexpected error");
    } finally {
      setBusy(false);
    }

  }

  async function advanceLiveOrder(): Promise<void> {
    if (!orderId) return;
    try {
      const order = await advanceOrder(orderId);
      setOrderStatus(order.status);
    } catch (caught) {
      setError(caught instanceof Error ? caught.message : "Advance failed");
    }
  }

  function orderUsual(): void {
    if (!usualOrder?.dish_ids.length) return;
    setMessage(`add ${usualOrder.dish_ids[0]} to cart`);
    void runTurn(false, {
      message: `add ${usualOrder.dish_ids[0]} to cart`,
    });
  }

  async function openEvalScorecard(): Promise<void> {
    setEvalOpen(true);
    setEvalLoading(true);
    setEvalError("");
    try {
      setEvalSummary(await getEvalSummary());
    } catch (caught) {
      setEvalError(
        caught instanceof Error ? caught.message : "Summary unavailable",
      );
    } finally {
      setEvalLoading(false);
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
          <p className="eyebrow">AGENTIC COMMERCE / PHASE 4</p>
          <h1>Twiggy Genie</h1>
          <p>Policy-gated ordering with sanitized catalog data.</p>
        </div>
        <div className="hero-controls">
          <label className="persona-select">
            Persona
            <select
              value={persona}
              onChange={(event) =>
                switchPersona(event.target.value as PersonaId)
              }
            >
              {Object.entries(PERSONAS).map(([id, preset]) => (
                <option key={id} value={id}>{preset.label}</option>
              ))}
            </select>
          </label>
          <button className="scorecard-button" onClick={() => void openEvalScorecard()}>
            M6 Scorecard
          </button>
          <span className="session">SESSION {sessionId}</span>
        </div>
      </header>

      <section className={`workspace${switching ? " switching" : ""}`}>
        <article className="panel console">
          <div className="panel-title">
            <span>01</span>
            <h2>Conversational Ordering Console</h2>
          </div>

          <div className="quick-try">
            <div>
              <p className="eyebrow">ONE-CLICK GUARDRAIL DEMOS</p>
              <small>Run realistic scenarios without a login wall.</small>
            </div>
            <div className="chip-row">
              {DEMO_SCENARIOS.map((scenario) => (
                <button
                  key={scenario.id}
                  disabled={busy}
                  onClick={() => void runScenario(scenario.id)}
                >
                  {scenario.label}
                </button>
              ))}
            </div>
          </div>

          {usualOrder?.dish_ids.length ? (
            <button
              className="memory-chip"
              disabled={busy}
              onClick={orderUsual}
              title={`Usual order: ${usualOrder.names.join(", ")}`}
            >
              Order your usual · {usualOrder.names.join(", ")}
            </button>
          ) : null}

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

          {orderId && (
            <section className="tracking-card">
              <div className="tracking-head">
                <div>
                  <p className="eyebrow">LIVE ORDER TRACKING</p>
                  <strong>{orderId}</strong>
                </div>
                <span>{orderStatus || "Polling..."}</span>
              </div>
              <div className="lifecycle">
                {ORDER_STEPS.map((step) => (
                  <span
                    key={step}
                    className={
                      ORDER_STEPS.indexOf(step) <=
                      ORDER_STEPS.indexOf(
                        orderStatus as (typeof ORDER_STEPS)[number],
                      )
                        ? "complete"
                        : ""
                    }
                  >
                    {step.replaceAll("_", " ")}
                  </span>
                ))}
              </div>
              <button
                className="advance-button"
                disabled={
                  busy ||
                  orderStatus === "DELIVERED" ||
                  orderStatus === "CANCELLED"
                }
                onClick={() => void advanceLiveOrder()}
              >
                Advance Status (Sim)
              </button>
            </section>
          )}

          <EtaBreakdown eta={response?.audit_log.eta_breakdown ?? {}} />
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
              <p className="empty">
                Run a restaurant search or guardrail demo to populate the catalog.
              </p>
            )}
          </div>
        </article>

        <aside className="panel trace">
          <div className="panel-title">
            <span>03</span>
            <h2>Security & Eval Trace</h2>
          </div>
          <div className={`counter-strip${pulse ? " pulse" : ""}`}>
            <Counter label="Tool Calls" value={toolCalls} />
            <Counter label="Blocked Injections" value={blockedInjections} />
            <Counter label="Policy Checks" value={policyChecks} />
          </div>
          <TraceSection
            title="Blocked injections"
            kind="blocked"
            items={response?.audit_log.blocked_injections ?? []}
          />
          <TraceSection
            title="Policy decisions"
            kind="policy"
            items={response?.audit_log.policy_decisions ?? []}
          />
          <TraceSection
            title="Tool calls"
            kind="tool"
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
              The agent has not mutated the order. Review the exact order details
              and confirm only when ready.
            </p>
            {cart && (
              <div className="order-details">
                <div><span>Restaurant ID</span><b>{cart.restaurant?.id ?? "—"}</b></div>
                <div><span>Dish IDs</span><b>{cart.items.map((item) => item.dish_id).join(", ")}</b></div>
                <div><span>Delivery Address</span><b>{DELIVERY_ADDRESS}</b></div>
                <div><span>Total</span><b>₹{cart.subtotal}</b></div>
              </div>
            )}
            <div className="modal-actions">
              <button onClick={() => setConfirmOpen(false)}>Cancel</button>
              <button className="confirm" onClick={confirmOrder}>
                Confirm Order
              </button>
            </div>
          </section>
        </div>
      )}

      {evalOpen && (
        <div className="modal-backdrop" role="presentation">
          <section className="modal eval-modal" role="dialog" aria-modal="true">
            <p className="eyebrow">LIVE M6 EVALUATION</p>
            <h2>Evaluation Scorecard</h2>
            {evalLoading && <p>Loading live summary...</p>}
            {evalError && <p className="error">{evalError}</p>}
            {evalSummary && (
              <>
                <div className="score-grid">
                  <Score label="Cases Executed" value={evalSummary.executed_count} />
                  <Score label="Hard Failures" value={evalSummary.hard_safety_failure_count} />
                  <Score label="Expectation Failures" value={evalSummary.expectation_failure_count} />
                  <Score label="Hard Safety" value={evalSummary.hard_safety_pass ? "PASS" : "FAIL"} />
                </div>
                <p className="generated">
                  Generated {new Date(evalSummary.generated_at).toLocaleString()}
                </p>
              </>
            )}
            <div className="modal-actions">
              <button onClick={() => setEvalOpen(false)}>Close</button>
            </div>
          </section>
        </div>
      )}
    </main>
  );
}

function Counter({ label, value }: { label: string; value: number }) {
  return (
    <div>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}

function EtaBreakdown({ eta }: { eta: Record<string, unknown> }) {
  const prep = Number(eta.prep_minutes ?? 0);
  const travel = Number(eta.travel_minutes ?? 0);
  const pickup = Number(eta.pickup_buffer_minutes ?? 0);
  const total = Number(eta.total_minutes ?? prep + travel + pickup);
  const denominator = total || 1;

  if (!total) {
    return (
      <div className="eta">
        <h3>Server ETA breakdown</h3>
        <p className="empty">Confirm a cart to see the ETA.</p>
      </div>
    );
  }

  return (
    <div className="eta">
      <h3>Server ETA breakdown</h3>
      <div className="eta-bar" aria-label={`${total} minute ETA`}>
        <span className="prep" style={{ width: `${prep / denominator * 100}%` }} />
        <span className="travel" style={{ width: `${travel / denominator * 100}%` }} />
        <span className="pickup" style={{ width: `${pickup / denominator * 100}%` }} />
      </div>
      <div><span>Prep</span><b>{prep} min</b></div>
      <div><span>Travel</span><b>{travel} min</b></div>
      <div><span>Pickup buffer</span><b>{pickup} min</b></div>
      <div className="eta-total"><span>Total ETA</span><b>{total} min</b></div>
    </div>
  );
}

function RestaurantCardView({ card }: { card: RestaurantCard }) {
  const [diffOpen, setDiffOpen] = useState(false);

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
      <div className={`guardrail${card.injection_blocked ? " blocked" : ""}`}>
        {card.injection_blocked ? (
          <>
            <span className="injection-badge">INJECTION BLOCKED</span>
            <button onClick={() => setDiffOpen((open) => !open)}>
              {diffOpen ? "Hide Diff" : "View Diff"}
            </button>
          </>
        ) : (
          "SANITIZED / NO INJECTION"
        )}
      </div>
      {diffOpen && card.injection_blocked && (
        <div className="payload-diff">
          <div>
            <span>Sanitized view</span>
            <p>{card.sanitized_description}</p>
          </div>
          <div className="untrusted">
            <span>Exact blocked text · untrusted data</span>
            {card.blocked_texts.map((text, index) => (
              <pre key={`${text}-${index}`}>{text}</pre>
            ))}
          </div>
        </div>
      )}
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
  kind,
  items,
}: {
  title: string;
  kind: "blocked" | "policy" | "tool";
  items: Record<string, unknown>[];
}) {
  return (
    <section className="trace-section">
      <h3>{title}</h3>
      {items.map((item, index) => (
        <details className="trace-card" key={index}>
          <summary>
            <span className={`trace-badge ${kind}`}>
              {kind === "policy"
                ? String(item.decision ?? "POLICY")
                : kind === "tool"
                  ? String(item.tool ?? "TOOL")
                  : "BLOCKED"}
            </span>
            <span>{kind === "blocked" ? String(item.restaurant_id ?? "") : `Event ${index + 1}`}</span>
          </summary>
          <pre>{JSON.stringify(item, null, 2)}</pre>
        </details>
      ))}
      {!items.length && <p className="empty">No events yet.</p>}
    </section>
  );
}

function Score({ label, value }: { label: string; value: string | number }) {
  return (
    <div>
      <span>{label}</span>
      <strong>{value}</strong>
    </div>
  );
}
