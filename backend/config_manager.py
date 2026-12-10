"""Hot-reloadable configuration manager with validation and import/export."""

from __future__ import annotations

import inspect
import json
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from pydantic import ValidationError

from backend.models.config import AppConfig
from backend.models.rules import Rule, RuleValidationResult
from backend.storage.repository import SQLiteRepository

logger = logging.getLogger("livepulse.config")

ConfigChangeCallback = Callable[[AppConfig], Awaitable[None] | None]


class ConfigManager:
    """Manages active AppConfig, validates updates, persists to SQLite/JSON, and notifies listeners."""

    def __init__(
        self,
        config_path: str | Path = "configs/example_config.json",
        repository: Optional[SQLiteRepository] = None,
    ) -> None:
        self.config_path = Path(config_path)
        self.repository = repository
        self._config: AppConfig = AppConfig()
        self._callbacks: list[ConfigChangeCallback] = []

    @property
    def config(self) -> AppConfig:
        return self._config

    def on_change(self, callback: ConfigChangeCallback) -> None:
        self._callbacks.append(callback)

    async def load(self) -> AppConfig:
        """Load active config from SQLite if present, otherwise seed from JSON file or defaults."""
        if self.repository:
            stored = await self.repository.load_config()
            if stored is not None:
                try:
                    self._config = AppConfig.model_validate(stored)
                    logger.info("Loaded persisted configuration from SQLite")
                    return self._config
                except ValidationError as exc:
                    logger.warning(
                        "Persisted SQLite config failed validation; falling back to file: %s",
                        exc,
                    )

        if self.config_path.exists():
            raw = json.loads(self.config_path.read_text(encoding="utf-8"))
            self._config = AppConfig.model_validate(raw)
            logger.info("Loaded configuration from %s", self.config_path)
        else:
            self._config = AppConfig()
            logger.info("Initialized default conservative configuration")

        if self.repository:
            await self.repository.save_config(self._config.model_dump(mode="json"))
        return self._config

    def validate_rule_against_config(
        self, rule: Rule, config: Optional[AppConfig] = None
    ) -> RuleValidationResult:
        cfg = config or self._config
        errors: list[str] = []
        warnings: list[str] = []
        servo_map = cfg.servo_map()

        if rule.event_type.value == "gift" and not rule.gift_id and not rule.gift_name:
            warnings.append(
                "Gift rule has neither gift_id nor gift_name; it will match ALL gifts."
            )

        actions = rule.resolved_actions()
        if not actions:
            errors.append("Rule must define at least one servo action.")

        seen_channels: set[int] = set()
        for idx, action in enumerate(actions):
            ch_cfg = servo_map.get(action.channel)
            if not ch_cfg:
                errors.append(f"Action #{idx + 1}: invalid servo channel {action.channel} (must be 1..8).")
                continue
            if action.channel in seen_channels:
                warnings.append(
                    f"Channel {action.channel} appears multiple times in multi-servo actions."
                )
            seen_channels.add(action.channel)

            if not (ch_cfg.min_angle <= action.target_angle <= ch_cfg.max_angle):
                errors.append(
                    f"Action #{idx + 1} (ch {action.channel}): target_angle {action.target_angle} "
                    f"is outside allowed limits [{ch_cfg.min_angle}, {ch_cfg.max_angle}]."
                )
            if action.return_angle is not None and not (
                ch_cfg.min_angle <= action.return_angle <= ch_cfg.max_angle
            ):
                errors.append(
                    f"Action #{idx + 1} (ch {action.channel}): return_angle {action.return_angle} "
                    f"is outside allowed limits [{ch_cfg.min_angle}, {ch_cfg.max_angle}]."
                )
            if not (
                cfg.safety.min_movement_duration_ms
                <= action.movement_duration_ms
                <= cfg.safety.max_movement_duration_ms
            ):
                errors.append(
                    f"Action #{idx + 1} (ch {action.channel}): movement_duration_ms "
                    f"{action.movement_duration_ms} outside [{cfg.safety.min_movement_duration_ms}, "
                    f"{cfg.safety.max_movement_duration_ms}]."
                )

        if len(seen_channels) > cfg.safety.max_simultaneous_moving_servos:
            warnings.append(
                f"Multi-servo rule targets {len(seen_channels)} channels, exceeding "
                f"max_simultaneous_moving_servos ({cfg.safety.max_simultaneous_moving_servos}); "
                "extra servos will wait for safety slots."
            )

        return RuleValidationResult(valid=len(errors) == 0, errors=errors, warnings=warnings)

    async def update_config(self, new_config: AppConfig) -> AppConfig:
        """Validate full config including all enabled rules before atomic swap."""
        for rule in new_config.rules:
            if rule.enabled:
                result = self.validate_rule_against_config(rule, new_config)
                if not result.valid:
                    raise ValueError(
                        f"Rule '{rule.name}' ({rule.id}) failed validation: {'; '.join(result.errors)}"
                    )
        self._config = new_config
        if self.repository:
            await self.repository.save_config(self._config.model_dump(mode="json"))
        await self._notify_listeners()
        return self._config

    async def replace_from_dict(self, payload: dict[str, Any]) -> AppConfig:
        candidate = AppConfig.model_validate(payload)
        return await self.update_config(candidate)

    async def upsert_rule(self, rule: Rule) -> Rule:
        if rule.enabled:
            res = self.validate_rule_against_config(rule)
            if not res.valid:
                raise ValueError("; ".join(res.errors))
        updated_rules = [r for r in self._config.rules if r.id != rule.id]
        updated_rules.append(rule)
        new_cfg = self._config.model_copy(update={"rules": updated_rules})
        await self.update_config(new_cfg)
        return rule

    async def delete_rule(self, rule_id: str) -> bool:
        updated_rules = [r for r in self._config.rules if r.id != rule_id]
        if len(updated_rules) == len(self._config.rules):
            return False
        new_cfg = self._config.model_copy(update={"rules": updated_rules})
        await self.update_config(new_cfg)
        return True

    def export_json(self) -> dict[str, Any]:
        return self._config.model_dump(mode="json")

    async def _notify_listeners(self) -> None:
        for cb in self._callbacks:
            res = cb(self._config)
            if inspect.isawaitable(res):
                await res
