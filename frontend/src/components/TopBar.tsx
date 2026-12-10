import React from 'react';
import { AlertOctagon, Menu, RotateCcw, ShieldAlert } from 'lucide-react';
import type { OverviewSnapshot } from '../types';

interface TopBarProps {
  pageTitle: string;
  snapshot: OverviewSnapshot | null;
  onEmergencyStop: () => Promise<void>;
  onResetStop: () => Promise<void>;
  onToggleSidebar: () => void;
  busyStop: boolean;
}

export const TopBar: React.FC<TopBarProps> = ({
  pageTitle,
  snapshot,
  onEmergencyStop,
  onResetStop,
  onToggleSidebar,
  busyStop,
}) => {
  const device = snapshot?.connections.device;
  const estop = snapshot?.safety.emergency_stopped ?? false;

  return (
    <>
      <header className="topbar">
        <div className="topbar-left">
          <button
            type="button"
            className="btn btn--sm btn--icon mobile-menu-btn"
            onClick={onToggleSidebar}
            aria-label="Open navigation menu"
          >
            <Menu size={16} strokeWidth={1.5} aria-hidden="true" />
          </button>

          <h1 className="page-heading">{pageTitle}</h1>

          {device?.simulated ? (
            <span
              className="topbar-sim-note"
              title="Servo acknowledgements come from the local Virtual Microcontroller, not physical servos"
            >
              <span className="live-dot" aria-hidden="true" />
              Virtual MCU · {device.protocol.toUpperCase()} · simulated feedback
            </span>
          ) : null}
        </div>

        <div className="topbar-actions">
          {estop ? (
            <button
              type="button"
              className="btn btn--ok"
              onClick={onResetStop}
              disabled={busyStop}
            >
              <RotateCcw size={16} strokeWidth={1.5} aria-hidden="true" />
              Reset and home
            </button>
          ) : null}

          <button
            type="button"
            className="btn btn--danger"
            onClick={onEmergencyStop}
            disabled={busyStop}
          >
            <AlertOctagon size={16} strokeWidth={1.5} aria-hidden="true" />
            Emergency stop
          </button>
        </div>
      </header>

      {estop ? (
        <div role="alert" className="estop-banner">
          <span className="inline-actions">
            <ShieldAlert size={16} strokeWidth={1.5} aria-hidden="true" />
            <span>
              Emergency stop active — pending servo queues cleared and new commands blocked
              {snapshot?.safety.emergency_stop_reason
                ? ` (${snapshot.safety.emergency_stop_reason})`
                : ''}
            </span>
          </span>
          <button
            type="button"
            className="btn btn--sm btn--primary"
            onClick={onResetStop}
            disabled={busyStop}
          >
            Reset and home
          </button>
        </div>
      ) : null}
    </>
  );
};
