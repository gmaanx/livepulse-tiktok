"""Indexed O(1) rule engine with priority ordering, hot-reload, cooldowns, and dry-run testing."""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from typing import Optional

from backend.models.events import EventType, ProcessedEvent
from backend.models.rules import Rule, RuleEvaluationResult, ServoActionSpec, StreakPolicy
from backend.pipeline.normalizer import normalize_gift_name
from backend.pipeline.streak_processor import GiftStreakProcessor

logger = logging.getLogger("livepulse.rules")


class RuleEngine:
    """
    Evaluates ProcessedEvents against configured rules using O(1) indexed buckets.

    Index structure:
    - Non-gift events indexed by EventType.
    - Gift events indexed by gift_id, normalized gift_name, plus wildcard gift rules.
    - Each bucket is pre-sorted descending by rule priority.
    """

    def __init__(
        self,
        rules: Optional[list[Rule]] = None,
        streak_processor: Optional[GiftStreakProcessor] = None,
    ) -> None:
        self._streak_processor = streak_processor
        self._rules: list[Rule] = []
        self._by_event_type: dict[EventType, list[Rule]] = defaultdict(list)
        self._gift_by_id: dict[str, list[Rule]] = defaultdict(list)
        self._gift_by_name: dict[str, list[Rule]] = defaultdict(list)
        self._gift_wildcards: list[Rule] = []
        self._rule_last_fired: dict[str, float] = {}
        self.reload(rules or [])

    def reload(self, rules: list[Rule]) -> None:
        """Atomically rebuild O(1) lookup indexes without restarting the application."""
        by_type: dict[EventType, list[Rule]] = defaultdict(list)
        gift_by_id: dict[str, list[Rule]] = defaultdict(list)
        gift_by_name: dict[str, list[Rule]] = defaultdict(list)
        gift_wildcards: list[Rule] = []

        sorted_rules = sorted(rules, key=lambda r: (-r.priority, r.id))
        for rule in sorted_rules:
            if not rule.enabled:
                continue
            if rule.event_type == EventType.GIFT:
                if rule.gift_id:
                    gift_by_id[rule.gift_id.strip()].append(rule)
                if rule.gift_name:
                    gift_by_name[normalize_gift_name(rule.gift_name)].append(rule)
                if not rule.gift_id and not rule.gift_name:
                    gift_wildcards.append(rule)
            else:
                by_type[rule.event_type].append(rule)

        self._rules = list(rules)
        self._by_event_type = by_type
        self._gift_by_id = gift_by_id
        self._gift_by_name = gift_by_name
        self._gift_wildcards = gift_wildcards
        active_ids = {r.id for r in rules}
        for old_id in list(self._rule_last_fired.keys()):
            if old_id not in active_ids:
                self._rule_last_fired.pop(old_id, None)
        logger.debug("Reloaded rule engine with %d total rules", len(rules))

    @property
    def rules(self) -> list[Rule]:
        return list(self._rules)

    def _candidate_rules(self, processed: ProcessedEvent) -> list[Rule]:
        ev = processed.event
        if ev.event_type != EventType.GIFT:
            return self._by_event_type.get(ev.event_type, [])

        if ev.gift is None:
            return []

        seen_ids: set[str] = set()
        candidates: list[Rule] = []
        for bucket in (
            self._gift_by_id.get(ev.gift.gift_id, ()),
            self._gift_by_name.get(ev.gift.normalized_name, ()),
            self._gift_wildcards,
        ):
            for rule in bucket:
                if rule.id not in seen_ids:
                    seen_ids.add(rule.id)
                    candidates.append(rule)

        candidates.sort(key=lambda r: (-r.priority, r.id))
        return candidates

    def evaluate(
        self,
        processed: ProcessedEvent,
        *,
        dry_run: bool = False,
        now: Optional[float] = None,
    ) -> RuleEvaluationResult:
        """Match rules in priority order, checking streak policy, threshold, comment filter, and rule cooldown."""
        start_mono = time.perf_counter()
        if processed.is_duplicate or processed.is_out_of_order or processed.drop_reason:
            return RuleEvaluationResult(
                evaluation_latency_ms=(time.perf_counter() - start_mono) * 1000.0
            )

        ts = time.monotonic() if now is None else now
        ev = processed.event
        candidates = self._candidate_rules(processed)

        matched: list[Rule] = []
        planned: list[tuple[str, str, ServoActionSpec]] = []
        skipped: dict[str, str] = {}
        # If multiple rules target the exact same channel on the same event,
        # higher-priority rule wins that channel so lower-priority rules don't fight it.
        claimed_channels: set[int] = set()

        for rule in candidates:
            # Verify both gift_id and gift_name when both are specified on the rule
            if ev.event_type == EventType.GIFT and ev.gift is not None:
                if rule.gift_id and rule.gift_id != ev.gift.gift_id:
                    # Allow gift_name match if only gift_name matched? No: if both specified, require either exact ID or matching name?
                    # Strict match when both provided prevents false triggers across renamed gifts.
                    if not (rule.gift_name and normalize_gift_name(rule.gift_name) == ev.gift.normalized_name):
                        skipped[rule.id] = "gift_mismatch"
                        continue

                policy = rule.streak_policy.value
                if policy not in processed.eligible_policies:
                    skipped[rule.id] = f"policy_not_eligible:{policy}"
                    continue

                if rule.streak_policy == StreakPolicy.ON_COMPLETE:
                    if processed.streak_total < rule.quantity_threshold:
                        skipped[rule.id] = f"below_threshold:{processed.streak_total}<{rule.quantity_threshold}"
                        continue
                elif rule.streak_policy == StreakPolicy.ON_INCREMENT:
                    if processed.effective_quantity < rule.quantity_threshold:
                        skipped[rule.id] = f"increment_below_threshold:{processed.effective_quantity}<{rule.quantity_threshold}"
                        continue
                elif rule.streak_policy == StreakPolicy.ON_THRESHOLD:
                    if processed.streak_total < rule.quantity_threshold:
                        skipped[rule.id] = f"threshold_not_reached:{processed.streak_total}<{rule.quantity_threshold}"
                        continue
                    if not dry_run and self._streak_processor is not None:
                        if not self._streak_processor.mark_threshold_fired(processed.streak_key, rule.id):
                            skipped[rule.id] = "threshold_already_triggered_for_streak"
                            continue
            else:
                if ev.event_type == EventType.LIKE:
                    if processed.effective_quantity < rule.quantity_threshold:
                        skipped[rule.id] = f"likes_below_threshold:{processed.effective_quantity}<{rule.quantity_threshold}"
                        continue
                if ev.event_type == EventType.COMMENT and rule.comment_contains:
                    text = (ev.comment_text or "").lower()
                    if rule.comment_contains.lower() not in text:
                        skipped[rule.id] = "comment_filter_mismatch"
                        continue

            # Per-rule cooldown check
            if not dry_run and rule.cooldown_ms > 0:
                last_ts = self._rule_last_fired.get(rule.id)
                if last_ts is not None and ((ts - last_ts) * 1000.0) < rule.cooldown_ms:
                    skipped[rule.id] = "rule_cooldown_active"
                    continue

            actions = rule.resolved_actions()
            unclaimed_actions = [a for a in actions if a.channel not in claimed_channels]
            if not unclaimed_actions:
                skipped[rule.id] = "superseded_by_higher_priority_rule"
                continue

            matched.append(rule)
            for act in unclaimed_actions:
                claimed_channels.add(act.channel)
                planned.append((rule.id, rule.name, act))

            if not dry_run:
                self._rule_last_fired[rule.id] = ts

        elapsed_ms = (time.perf_counter() - start_mono) * 1000.0
        return RuleEvaluationResult(
            matched_rules=matched,
            actions_planned=planned,
            evaluation_latency_ms=round(elapsed_ms, 4),
            skipped_reasons=skipped,
        )

    def reset_cooldowns(self) -> None:
        self._rule_last_fired.clear()
