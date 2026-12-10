"""Hot-reloadable configuration manager with concurrency locking, atomic rollback, secret masking, and backups."""

from __future__ import annotations

import asyncio
import copy
import inspect
import json
import logging
from pathlib import Path
from typing import Any, Awaitable, Callable, Optional

from pydantic import ValidationError

from backend.errors import SECRET_SENTINEL
from backend.models.config import AppConfig
from backend.models.rules import Rule, RuleValidationResult
from backend.storage.repository import SQLiteRepository

logger = logging.getLogger("livepulse.config")

ConfigChangeCallback = Callable[[AppConfig], Awaitable[None] | None]


def redact_secrets(config_dict: dict[str, Any]) -> dict[str, Any]:
    """Replace sensitive credentials with a stable sentinel so secrets are not echoed to browsers/exports."""
    safe = copy.deepcopy(config_dict)
    transport = safe.get("transport")
    if isinstance(transport, dict):
        if transport.get("auth_token"):
            transport["auth_token"] = SECRET_SENTINEL
        if transport.get("mqtt_password"):
            transport["mqtt_password"] = SECRET_SENTINEL
    tiktok = safe.get("tiktok")
    if isinstance(tiktok, dict):
        if tiktok.get("sign_api_key"):
            tiktok["sign_api_key"] = SECRET_SENTINEL
    return safe


def restore_redacted_secrets(incoming: dict[str, Any], current: AppConfig) -> dict[str, Any]:
    """Preserve existing stored secrets when incoming payload contains the redaction sentinel."""
    merged = copy.deepcopy(incoming)
    transport = merged.get("transport")
    if isinstance(transport, dict):
        if transport.get("auth_token") == SECRET_SENTINEL:
            transport["auth_token"] = current.transport.auth_token
        if transport.get("mqtt_password") == SECRET_SENTINEL:
            transport["mqtt_password"] = current.transport.mqtt_password
    tiktok = merged.get("tiktok")
    if isinstance(tiktok, dict):
        if tiktok.get("sign_api_key") == SECRET_SENTINEL:
            tiktok["sign_api_key"] = current.tiktok.sign_api_key
    return merged


class ConfigManager:
    """Manages active AppConfig, validates updates atomically, persists backups, and notifies listeners."""

    def __init__(
        self,
        config_path: str | Path = "configs/example_config.json",
        repository: Optional[SQLiteRepository] = None,
    ) -> None:
        self.config_path = Path(config_path)
        self.repository = repository
        self._config: AppConfig = AppConfig()
        self._callbacks: list[ConfigChangeCallback] = []
        self._lock = asyncio.Lock()

    @property
    def config(self) -> AppConfig:
        return self._config

    def on_change(self, callback: ConfigChangeCallback) -> None:
        self._callbacks.append(callback)

    async def load(self) -> AppConfig:
        """Load active config from SQLite if present, otherwise seed from JSON file or defaults."""
        async with self._lock:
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

    def _validate_all_rules(self, cfg: AppConfig) -> None:
        for rule in cfg.rules:
            if rule.enabled:
                result = self.validate_rule_against_config(rule, cfg)
                if not result.valid:
                    raise ValueError(
                        f"Rule '{rule.name}' ({rule.id}) failed validation: {'; '.join(result.errors)}"
                    )

    async def _commit_unlocked(
        self,
        new_config: AppConfig,
        *,
        auto_backup_label: Optional[str] = "Auto backup before change",
    ) -> AppConfig:
        self._validate_all_rules(new_config)
        previous = self._config
        if self.repository and auto_backup_label:
            try:
                await self.repository.save_config_backup(
                    previous.model_dump(mode="json"), label=auto_backup_label
                )
            except Exception as exc:
                logger.warning("Pre-update config backup skipped due to DB error: %s", exc)

        self._config = new_config
        try:
            if self.repository:
                await self.repository.save_config(self._config.model_dump(mode="json"))
            await self._notify_listeners()
        except Exception:
            # Atomic rollback if persistence or hot-reload listener raises
            self._config = previous
            if self.repository:
                try:
                    await self.repository.save_config(previous.model_dump(mode="json"))
                except Exception:
                    pass
            raise
        return self._config

    async def update_config(
        self,
        new_config: AppConfig,
        *,
        backup_label: Optional[str] = "Auto backup before settings update",
    ) -> AppConfig:
        """Validate full config including all enabled rules before serialized atomic swap."""
        async with self._lock:
            resolved_dict = restore_redacted_secrets(
                new_config.model_dump(mode="json"), self._config
            )
            resolved = AppConfig.model_validate(resolved_dict)
            return await self._commit_unlocked(resolved, auto_backup_label=backup_label)

    async def replace_from_dict(
        self,
        payload: dict[str, Any],
        *,
        backup_label: Optional[str] = "Auto backup before JSON import",
    ) -> AppConfig:
        async with self._lock:
            resolved_dict = restore_redacted_secrets(payload, self._config)
            candidate = AppConfig.model_validate(resolved_dict)
            return await self._commit_unlocked(candidate, auto_backup_label=backup_label)

    async def upsert_rule(self, rule: Rule) -> Rule:
        async with self._lock:
            if rule.enabled:
                res = self.validate_rule_against_config(rule)
                if not res.valid:
                    raise ValueError("; ".join(res.errors))
            updated_rules = [r for r in self._config.rules if r.id != rule.id]
            updated_rules.append(rule)
            new_cfg = self._config.model_copy(update={"rules": updated_rules})
            await self._commit_unlocked(new_cfg, auto_backup_label=None)
            return rule

    async def delete_rule(self, rule_id: str) -> bool:
        async with self._lock:
            updated_rules = [r for r in self._config.rules if r.id != rule_id]
            if len(updated_rules) == len(self._config.rules):
                return False
            new_cfg = self._config.model_copy(update={"rules": updated_rules})
            await self._commit_unlocked(new_cfg, auto_backup_label=None)
            return True

    async def create_backup(self, label: str = "Manual backup") -> int:
        async with self._lock:
            if not self.repository:
                return 0
            return await self.repository.save_config_backup(
                self._config.model_dump(mode="json"), label=label
            )

    async def list_backups(self) -> list[dict[str, Any]]:
        if not self.repository:
            return []
        return await self.repository.list_config_backups()

    async def restore_backup(self, backup_id: int) -> AppConfig:
        async with self._lock:
            if not self.repository:
                raise RuntimeError("Configuration repository is not initialized.")
            raw = await self.repository.load_config_backup(backup_id)
            if raw is None:
                raise KeyError(f"Configuration backup #{backup_id} was not found.")
            candidate = AppConfig.model_validate(raw)
            return await self._commit_unlocked(
                candidate, auto_backup_label=f"Auto backup before restoring #{backup_id}"
            )

    def export_json(self, *, include_secrets: bool = False) -> dict[str, Any]:
        raw = self._config.model_dump(mode="json")
        return raw if include_secrets else redact_secrets(raw)

    async def _notify_listeners(self) -> None:
        for cb in self._callbacks:
            res = cb(self._config)
            if inspect.isawaitable(res):
                await res
