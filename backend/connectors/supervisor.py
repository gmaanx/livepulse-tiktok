"""Connection supervisor managing microcontroller heartbeats, reconnection, and strict mode isolation."""

from __future__ import annotations

import asyncio
import logging
from typing import Awaitable, Callable, Optional

from backend.connectors.base import ConnectionState, ConnectorStatus
from backend.connectors.tiktok_connector import TikTokLiveConnector
from backend.models.config import AppConfig
from backend.models.events import SourceMode
from backend.safety.controller import SafetyController
from backend.servo.manager import EightServoManager
from backend.transports.base import DeviceStatus, DeviceTransport
from backend.transports.factory import create_transport

logger = logging.getLogger("livepulse.supervisor")

StateChangeCallback = Callable[[], Awaitable[None] | None]


class ConnectionSupervisor:
    """
    Supervises both:
    1. Microcontroller local network transport health (heartbeat + reconnect + stale guard).
    2. TikTok LIVE connector lifecycle, strictly isolated from Simulation Mode.
    """

    def __init__(
        self,
        config: AppConfig,
        safety: SafetyController,
        servo_manager: EightServoManager,
        tiktok_connector: TikTokLiveConnector,
        transport: Optional[DeviceTransport] = None,
        on_state_change: Optional[StateChangeCallback] = None,
    ) -> None:
        self._config = config
        self.safety = safety
        self.servo_manager = servo_manager
        self.tiktok = tiktok_connector
        self._transport: DeviceTransport = transport or create_transport(config.transport)
        self._on_state_change = on_state_change

        self._mode: SourceMode = SourceMode.SIMULATION
        self._hb_task: Optional[asyncio.Task[None]] = None
        self._running = False
        self._transport_lock = asyncio.Lock()
        self._last_device_uptime_s: Optional[float] = None
        self._device_reboot_count: int = 0
        self.servo_manager.set_disconnect_callback(self.notify_transport_disconnected)

    @property
    def transport(self) -> DeviceTransport:
        return self._transport

    @property
    def active_mode(self) -> SourceMode:
        return self._mode

    async def start(self) -> None:
        self._running = True
        status = await self._transport.connect()
        self._sync_device_status(status)
        self._hb_task = asyncio.create_task(self._heartbeat_loop(), name="device-heartbeat-supervisor")

        if self._config.tiktok.auto_connect and self._config.tiktok.username:
            try:
                await self.start_live(self._config.tiktok.username)
            except Exception as exc:
                logger.warning("Auto-connect to TikTok LIVE failed: %s", exc)

    async def stop(self) -> None:
        self._running = False
        if self._hb_task:
            self._hb_task.cancel()
            try:
                await self._hb_task
            except asyncio.CancelledError:
                pass
            self._hb_task = None
        await self.tiktok.disconnect()
        await self._transport.disconnect()

    async def apply_config(self, new_config: AppConfig) -> None:
        old_transport_cfg = self._config.transport
        self._config = new_config
        self.tiktok.update_config(new_config.tiktok)

        if new_config.transport != old_transport_cfg:
            logger.info(
                "Transport configuration changed (%s -> %s); hot-swapping adapter",
                old_transport_cfg.protocol,
                new_config.transport.protocol,
            )
            await self.swap_transport(create_transport(new_config.transport))

    async def swap_transport(self, new_transport: DeviceTransport) -> DeviceStatus:
        async with self._transport_lock:
            old = self._transport
            self._transport = new_transport
            self.servo_manager.set_dispatch_fn(self._transport.send_command)
            await old.disconnect()
            status = await self._transport.connect()
            self._sync_device_status(status)
            await self._notify()
            return status

    async def start_live(self, username: str) -> ConnectorStatus:
        """
        Switch explicitly to LIVE mode and connect to TikTok LIVE.
        Never falls back silently to simulation if connection fails.
        """
        self._mode = SourceMode.LIVE
        await self.tiktok.connect(username)
        await self._notify()
        return self.tiktok.status()

    async def stop_live(self, switch_to_simulation: bool = True) -> ConnectorStatus:
        await self.tiktok.disconnect()
        if switch_to_simulation:
            self._mode = SourceMode.SIMULATION
        await self._notify()
        return self.tiktok.status()

    def set_simulation_mode(self) -> None:
        """Explicitly operate in Simulation Mode (disconnects any live TikTok session if requested separately)."""
        if self.tiktok.status().state in (ConnectionState.CONNECTED, ConnectionState.CONNECTING, ConnectionState.RECONNECTING):
            raise RuntimeError("Disconnect the active TikTok LIVE session before switching to Simulation Mode.")
        self._mode = SourceMode.SIMULATION

    async def force_heartbeat(self) -> DeviceStatus:
        async with self._transport_lock:
            if not self._transport.is_connected:
                status = await self._transport.connect()
            else:
                status = await self._transport.heartbeat()
            self._sync_device_status(status)
            await self._notify()
            return status

    def notify_transport_disconnected(self, reason: str) -> None:
        """Immediately transition device state to disconnected on mid-flight link failure."""
        if self.safety.device_connected:
            logger.warning("Transport reported immediate link loss: %s", reason)
        self._last_device_uptime_s = None
        self.safety.set_device_connected(False)
        self.servo_manager.set_connection_status("disconnected", simulated=self._transport.is_simulated_device)

    def _sync_device_status(self, status: DeviceStatus) -> None:
        was_connected = self.safety.device_connected

        # Detect microcontroller reboot even if it happened between heartbeat ticks
        reboot_detected = (
            status.connected
            and was_connected
            and self._last_device_uptime_s is not None
            and status.uptime_seconds + 0.5 < self._last_device_uptime_s
        )
        if reboot_detected:
            self._device_reboot_count += 1
            logger.warning(
                "Microcontroller reboot detected (uptime rolled back %.2fs -> %.2fs); "
                "clearing pending queues and advancing stale replay boundary",
                self._last_device_uptime_s,
                status.uptime_seconds,
            )
            self.servo_manager.clear_all_queues("Cancelled: microcontroller reboot detected")
            self.safety.mark_device_reconnected("microcontroller reboot detected")

        self.safety.set_device_connected(status.connected)
        self.servo_manager.set_connection_status(
            "connected" if status.connected else "disconnected",
            simulated=status.simulated,
        )
        if status.connected:
            self._last_device_uptime_s = status.uptime_seconds
        else:
            self._last_device_uptime_s = None

        if was_connected and not status.connected:
            logger.warning("Microcontroller disconnected (%s)", status.error or "heartbeat lost")
        elif not was_connected and status.connected:
            logger.info(
                "Microcontroller connected via %s (id=%s, simulated=%s)",
                status.protocol,
                status.device_id,
                status.simulated,
            )

    async def _heartbeat_loop(self) -> None:
        while self._running:
            interval_s = max(0.5, self._config.transport.heartbeat_interval_ms / 1000.0)
            try:
                await asyncio.sleep(interval_s)
                async with self._transport_lock:
                    if not self._transport.is_connected:
                        status = await self._transport.connect()
                    else:
                        status = await self._transport.heartbeat()
                    self._sync_device_status(status)
                    await self._notify()
            except asyncio.CancelledError:
                break
            except Exception as exc:
                logger.debug("Device heartbeat check error: %s", exc)

    async def _notify(self) -> None:
        if self._on_state_change:
            res = self._on_state_change()
            if asyncio.iscoroutine(res):
                await res

    def status_snapshot(self) -> dict[str, object]:
        return {
            "mode": self._mode.value,
            "tiktok": self.tiktok.status().model_dump(mode="json"),
            "device": self._transport.last_status.model_dump(mode="json"),
        }
