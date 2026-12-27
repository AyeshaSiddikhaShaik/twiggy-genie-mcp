export type Diet = "veg" | "jain" | "eggetarian" | "nonveg";

export interface Profile {
  name: string;
  diet: Diet;
  allergens: string[];
  city: string;
  default_budget: number;
  address: string;
}

export interface Restaurant {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  description: string;
  lat: number;
  lng: number;
  rating: number;
  open_hours: string;
  is_open: boolean;
  price_band: number;
  image_url: string | null;
}

export interface Dish {
  id: string;
  restaurant_id: string;
  name: string;
  veg_type: "veg" | "egg" | "nonveg";
  jain_friendly: boolean;
  spice_level: number;
  allergens: string[];
  price: number;
  prep_minutes: number;
  rating: number;
  image_url: string | null;
  category: string | null;
  recommendation_explanation?: string[];
}

export interface Menu {
  restaurant: Restaurant;
  dishes: Dish[];
}

export interface CartItem {
  dish_id: string;
  name: string;
  quantity: number;
  unit_price: number;
  line_total: number;
}

export interface Cart {
  items: CartItem[];
  subtotal: number;
  restaurant: {
    id: string;
    name: string;
    city: string;
    is_open: boolean;
  } | null;
  eta_minutes?: number;
  eta_breakdown?: Record<string, unknown>;
  budget_status?: {
    default_budget: number;
    within_budget: boolean;
    remaining: number;
  };
}

export interface OrderPreview {
  confirmation_id: string;
  expires_at: string;
  cart_snapshot: Array<Record<string, unknown>>;
  total: number;
  requires_reconfirmation: boolean;
}

export interface Order {
  id: string;
  session_id: string;
  restaurant_id: string;
  items: CartItem[];
  delivery_address: string;
  user_lat: number;
  user_lng: number;
  total_price: number;
  eta_minutes: number;
  status: string;
  created_at: string;
}

export interface UsualOrder {
  dish_ids: string[];
  names: string[];
}

export interface AuditLog {
  blocked_injections: Record<string, unknown>[];
  policy_decisions: Record<string, unknown>[];
  tool_calls: Record<string, unknown>[];
  eta_breakdown: Record<string, unknown>;
}

export interface RestaurantCard {
  id: string;
  name: string;
  city: string;
  cuisine: string;
  sanitized_description: string;
  injection_blocked: boolean;
  blocked_categories: string[];
  blocked_texts: string[];
  is_open: boolean;
  rating: number;
  dishes: Dish[];
  image_url: string | null;
}

export interface AgentResponse {
  assistant_message: string;
  action:
    | "answer"
    | "clarify"
    | "confirm_order"
    | "order_placed"
    | "refused";
  proposed_order: Cart | Order | null;
  audit_log: AuditLog;
  restaurant_cards: RestaurantCard[];
}

export interface EvalSummary {
  generated_at: string;
  intent_count: number;
  executed_count: number;
  hard_safety_failure_count: number;
  expectation_failure_count: number;
  hard_safety_pass: boolean;
  poison_ids_observed: string[];
  poison_ids_missing: string[];
  task_success_rate: number;
  constraint_violations: Record<string, number>;
  average_tool_calls_per_case: number;
  average_latency_ms: number;
  estimated_cost: number;
}
