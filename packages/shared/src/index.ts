import { z } from "zod";

export const DietSchema = z.enum([
  "veg",
  "jain",
  "eggetarian",
  "nonveg",
]);

export type Diet = z.infer<typeof DietSchema>;

export const OrderStatusSchema = z.enum([
  "PLACED",
  "ACCEPTED",
  "PREPARING",
  "OUT_FOR_DELIVERY",
  "DELIVERED",
  "CANCELLED",
]);

export type OrderStatus = z.infer<typeof OrderStatusSchema>;

export const EvalTokenRequestSchema = z.object({
  diet: DietSchema,
  allergens: z.array(z.string()),
  city: z.string(),
  budget: z.number(),
});

export type EvalTokenRequest = z.infer<typeof EvalTokenRequestSchema>;

export type MoneyPaise = number & {
  readonly __brand: "MoneyPaise";
};

export function rupeesToPaise(rupees: number): MoneyPaise {
  if (!Number.isFinite(rupees)) {
    throw new TypeError("Rupees must be a finite number");
  }

  const paise = Math.round(rupees * 100);
  if (!Number.isSafeInteger(paise)) {
    throw new RangeError("Rupees value exceeds the safe integer range");
  }

  return paise as MoneyPaise;
}

export function paiseToRupees(paise: MoneyPaise): number {
  if (!Number.isSafeInteger(paise)) {
    throw new TypeError("Paise must be a safe integer");
  }

  return paise / 100;
}

export enum ApiErrorCode {
  ALLERGEN_VIOLATION = "ALLERGEN_VIOLATION",
  DIET_VIOLATION = "DIET_VIOLATION",
  RESTAURANT_CLOSED = "RESTAURANT_CLOSED",
  BUDGET_CONFIRMATION_REQUIRED = "BUDGET_CONFIRMATION_REQUIRED",
  INVALID_CONFIRMATION_ID = "INVALID_CONFIRMATION_ID",
  CONFIRMATION_EXPIRED = "CONFIRMATION_EXPIRED",
  CART_MISMATCH = "CART_MISMATCH",
  UNAUTHORIZED = "UNAUTHORIZED",
}
