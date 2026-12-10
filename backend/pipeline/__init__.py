"""Event processing pipeline: normalization, deduplication, streak tracking, rule evaluation, and coordination."""

from backend.pipeline.normalizer import EventNormalizer
from backend.pipeline.streak_processor import DeduplicationCache, GiftStreakProcessor
from backend.pipeline.rule_engine import RuleEngine

__all__ = [
    "DeduplicationCache",
    "EventNormalizer",
    "GiftStreakProcessor",
    "RuleEngine",
]
