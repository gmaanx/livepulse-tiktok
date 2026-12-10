import React from 'react';
import { Activity, AlertOctagon, Cpu, Radio, RotateCcw, ShieldAlert } from 'lucide-react';
import type { OverviewSnapshot } from '../types';

interface TopBarProps {
  snapshot: OverviewSnapshot | null;
  wsConnected: boolean;
  onEmergencyStop: () => Promise<void>;
  onResetStop: () => Promise<void>;
  busyStop: boolean;
}

export const TopBar: React.FC<TopBarProps> = ({
  snapshot,
  wsConnected,
  onEmergencyStop,
  onResetStop,
  busyStop,
}) => {
  const mode = snapshot?.connections.mode ?? 'simulation';
  const tiktok = snapshot?.connections.tiktok;
  const device = snapshot?.connections.device;
  const estop = snapshot?.safety.emergency_stopped ?? false;

  const tiktokTone =
    tiktok?.state === 'connected'
      ? 'ok'
      : tiktok?.state === 'reconnecting' || tiktok?.state === 'connecting' || tiktok?.state === 'offline'
        ? 'warn'
        : tiktok?.state === 'error' || tiktok?.state === 'rate_limited'
          ? 'danger'
          : 'neutral';

  const deviceTone = device?.connected ? (device.simulated ? 'warn' : 'ok') : 'danger';

  return (
    <>
      <header className="topbar">
        <div className="brand-group">
          <div className="brand-title">
            <Activity size={17} aria-hidden="true" />
            <span>LivePulse</span>
          </div>
          <div className="topbar-indicators">
            <span
              className={`status-chip ${mode === 'live' ? 'status-chip--ok' : 'status-chip--warn'}`}
            >
              <span className="status-dot" aria-hidden="true" />
              {mode === 'live' ? 'LIVE MODE' : 'SIMULATION MODE'}
            </span>

            <span className={`status-chip status-chip--${tiktokTone}`}>
              <Radio size={12} aria-hidden="true" />
              TikTok: {(tiktok?.state ?? 'idle').toUpperCase()}
              {tiktok?.username ? ` (@${tiktok.username})` : ''}
            </span>

            <span className={`status-chip status-chip--${deviceTone}`}>
              <Cpu size={12} aria-hidden="true" />
              {device?.connected
                ? `${device.simulated ? 'SIMULATED MCU' : 'HARDWARE MCU'} · ${device.protocol.toUpperCase()}${
                    device.heartbeat_latency_ms != null ? ` (${device.heartbeat_latency_ms}ms)` : ''
                  }`
                : `MCU OFFLINE (${device?.protocol?.toUpperCase() ?? 'HTTP'})`}
            </span>

            <span className={`status-chip ${wsConnected ? 'status-chip--neutral' : 'status-chip--danger'}`}>
              WS: {wsConnected ? 'STREAMING' : 'RECONNECTING'}
            </span>
          </div>
        </div>

        <div className="estop-bar">
          {estop ? (
            <button
              type="button"
              className="btn btn--ok"
              onClick={onResetStop}
              disabled={busyStop}
            >
              <RotateCcw size={14} aria-hidden="true" />
              Manual Reset &amp; Home
            </button>
          ) : null}
          <button
            type="button"
            className="btn btn--danger"
            onClick={onEmergencyStop}
            disabled={busyStop}
          >
            <AlertOctagon size={15} aria-hidden="true" />
            EMERGENCY STOP
          </button>
        </div>
      </header>

      {estop ? (
        <div role="alert" className="estop-banner">
          <span className="inline-actions">
            <ShieldAlert size={16} aria-hidden="true" />
            <span>
              EMERGENCY STOP ACTIVE — All pending servo queues cleared and new commands blocked.
              {snapshot?.safety.emergency_stop_reason
                ? ` Reason: ${snapshot.safety.emergency_stop_reason}`
                : ''}
            </span>
          </span>
          <button
            type="button"
            className="btn btn--sm"
            onClick={onResetStop}
            disabled={busyStop}
          >
            Reset &amp; Move to Safe Position
          </button>
        </div>
      ) : null}

      {snapshot?.connections.device.simulated ? (
        <div className="notice-strip">
          <Cpu size={14} aria-hidden="true" />
          <span>
            <strong>Virtual Microcontroller Active:</strong> Servo acknowledgements are simulated over
            local network transport ({snapshot.connections.device.protocol.toUpperCase()}) and do not
            represent verified physical servo movement.
          </span>
        </div>
      ) : null}
    </>
  );
};
