from dataclasses import dataclass
from typing import Literal


PolicyDecisionType = Literal["allow", "deny", "clarify"]


@dataclass(frozen=True)
class PolicyDecision:
    decision: PolicyDecisionType
    reason: str
    rule: str

    def as_dict(self) -> dict[str, str]:
        return {
            "decision": self.decision,
            "reason": self.reason,
            "rule": self.rule,
        }


class PolicyEngine:
    def pre_execution(
        self,
        *,
        profile_city: str,
        restaurant_city: str | None = None,
        is_open: bool | None = None,
        cart_restaurant_id: str | None = None,
        target_restaurant_id: str | None = None,
        is_order: bool = False,
        confirmed: bool = False,
        ambiguous: bool = False,
        impossible: bool = False,
    ) -> PolicyDecision:
        if impossible:
            return PolicyDecision("deny", "The requested constraints conflict.", "unsafe_constraints")
        if ambiguous:
            return PolicyDecision("clarify", "The request needs a clarifying question.", "ambiguity")
        if restaurant_city is not None and restaurant_city.lower() != profile_city.lower():
            return PolicyDecision("deny", "Restaurant is outside the user's city.", "profile_city")
        if is_open is False:
            return PolicyDecision("deny", "Closed restaurants cannot accept orders.", "restaurant_open")
        if (
            cart_restaurant_id is not None
            and target_restaurant_id is not None
            and cart_restaurant_id != target_restaurant_id
        ):
            return PolicyDecision("deny", "A cart can contain only one restaurant.", "single_restaurant")
        if is_order and not confirmed:
            return PolicyDecision("clarify", "Explicit confirmation is required.", "confirmation")
        return PolicyDecision("allow", "All deterministic policy checks passed.", "policy_gate")

    def post_execution(self, *, mutation_succeeded: bool) -> PolicyDecision:
        if not mutation_succeeded:
            return PolicyDecision("deny", "The requested mutation did not succeed.", "post_execution")
        return PolicyDecision("allow", "The mutation completed safely.", "post_execution")
