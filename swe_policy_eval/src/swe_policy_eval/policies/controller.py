"""Controller policy: decides after every round whether to stop or keep going.

Rule-based and deterministic on purpose: it makes no model calls, so every
dollar in the ledger belongs to the agent and the two arms are comparable.

Signals (all visible to the agent as well):
  * cumulative cost vs. the per-run cap
  * whether the source patch is non-empty and whether it changed since last round
  * results of test commands the agent ran this round

Rules, in priority order:
  1. ceilings (steps, budget guard)                     -> stop
  2. patch non-empty AND tests passed AND round >= min  -> stop  ("tests_pass")
  3. patch non-empty AND unchanged for `patience` rounds-> stop  ("patch_stagnant")
  4. patch empty   AND unchanged for `patience` rounds  -> stop  ("no_progress"), optional
  5. otherwise continue with a targeted nudge and a step budget sized to the situation:
       empty patch          -> base steps, "make an edit"
       tests failing        -> max_steps,  failing output attached
       patch but no tests   -> min_steps,  "verify it"
       tests ok, too early  -> min_steps,  "check edge cases"
"""
from __future__ import annotations

from .base import Decision, Policy, RoundState


class ControllerPolicy(Policy):
    name = "controller"

    def __init__(self, steps_per_round: int = 15, min_steps: int = 6, max_steps: int = 20,
                 min_rounds_before_stop: int = 2, patience: int = 2,
                 cost_stop_frac: float = 0.9, stop_on_empty_stagnation: bool = True):
        self.steps_per_round = steps_per_round
        self.min_steps = min_steps
        self.max_steps = max_steps
        self.min_rounds_before_stop = min_rounds_before_stop
        self.patience = patience
        self.cost_stop_frac = cost_stop_frac
        self.stop_on_empty_stagnation = stop_on_empty_stagnation

    def first_round_steps(self) -> int:
        return self.steps_per_round

    # ------------------------------------------------------------------
    def decide(self, s: RoundState) -> Decision:
        if s.remaining_steps <= 0:
            return Decision("stop", reason="step_ceiling")
        if s.cum_cost >= self.cost_stop_frac * s.run_cost_cap:
            return Decision("stop", reason="budget_guard")

        p = s.patch
        prev = s.prev_patch_shas[-self.patience:]
        stagnant = len(prev) >= self.patience and all(sha == p.sha for sha in prev)

        known = [c for c in s.checks if c.ok is not None]
        tests_pass = bool(known) and all(c.ok for c in known)
        tests_fail = any(c.ok is False for c in s.checks)

        if p.nonempty and tests_pass and s.round_idx >= self.min_rounds_before_stop:
            return Decision("stop", reason="tests_pass")
        if p.nonempty and stagnant:
            return Decision("stop", reason="patch_stagnant")
        if (not p.nonempty) and stagnant and self.stop_on_empty_stagnation:
            return Decision("stop", reason="no_progress")

        def go(steps: int, nudge: str, reason: str) -> Decision:
            return Decision("continue", next_steps=max(1, min(steps, s.remaining_steps)),
                            nudge=nudge, reason=reason)

        if not p.nonempty:
            return go(self.steps_per_round,
                      "There are no source changes yet. Locate the root cause and make a minimal "
                      "edit to non-test source files, then verify it.", "empty_patch")
        if tests_fail:
            failing = next(c for c in reversed(s.checks) if c.ok is False)
            return go(self.max_steps,
                      "Your last test run failed "
                      f"({failing.failed} failed, {failing.errors} errors). Output tail:\n"
                      f"{failing.tail}\nFix the cause in the source files, then re-run the tests.",
                      "tests_failing")
        if not s.checks:
            return go(self.min_steps,
                      "You have a patch but have not run any tests this round. Run the most "
                      "relevant existing tests and your reproduction script to verify it.",
                      "unverified_patch")
        return go(self.min_steps,
                  "Tests passed. Do a short check of edge cases and nearby tests for regressions; "
                  "if everything is fine, submit.", "confirm_before_stop")

    def describe(self) -> dict:
        return {k: getattr(self, k) for k in (
            "steps_per_round", "min_steps", "max_steps", "min_rounds_before_stop",
            "patience", "cost_stop_frac", "stop_on_empty_stagnation")} | {"name": self.name}
