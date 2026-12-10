import React, { useState } from 'react';
import { Play, RotateCcw } from 'lucide-react';
import type { ChannelSnapshot } from '../types';

interface ServoGridProps {
  servos: ChannelSnapshot[];
  emergencyStopped: boolean;
  onManualMove: (
    channel: number,
    targetAngle: number,
    durationMs: number
  ) => Promise<void>;
}

const CX = 64;
const CY = 60;
const R_TRACK = 44;

const polar = (angleDeg: number, radius: number) => {
  const clamped = Math.max(0, Math.min(180, angleDeg));
  const rad = ((180 - clamped) * Math.PI) / 180;
  return {
    x: CX + radius * Math.cos(rad),
    y: CY - radius * Math.sin(rad),
  };
};

const arcPath = (startDeg: number, endDeg: number, radius: number) => {
  const s = polar(startDeg, radius);
  const e = polar(endDeg, radius);
  const largeArc = Math.abs(endDeg - startDeg) > 180 ? 1 : 0;
  return `M ${s.x.toFixed(1)} ${s.y.toFixed(1)} A ${radius} ${radius} 0 ${largeArc} 1 ${e.x.toFixed(1)} ${e.y.toFixed(1)}`;
};

const TICK_ANGLES = [0, 15, 30, 45, 60, 75, 90, 105, 120, 135, 150, 165, 180];

const ServoInstrumentDial: React.FC<{ servo: ChannelSnapshot }> = ({ servo }) => {
  const ackAngle = servo.acknowledged_angle ?? servo.safe_angle;
  const reqAngle = servo.requested_angle;
  const reqPip = reqAngle !== null ? polar(reqAngle, R_TRACK) : null;

  const needleColor =
    servo.feedback_level === 'physically_verified'
      ? 'var(--ok)'
      : servo.feedback_level === 'simulated_acknowledged'
        ? 'var(--warn)'
        : servo.feedback_level === 'controller_acknowledged'
          ? 'var(--accent)'
          : 'var(--ink-muted)';

  const needleRotation = Math.max(0, Math.min(180, ackAngle)) - 90;

  return (
    <svg
      width="112"
      height="66"
      viewBox="0 0 128 74"
      role="img"
      aria-label={`Channel ${servo.channel} rotary gauge at ${ackAngle.toFixed(1)} degrees`}
      style={{ flexShrink: 0 }}
    >
      <title>
        Channel {servo.channel} angle gauge — limits {servo.min_angle}° to {servo.max_angle}°, acknowledged {ackAngle.toFixed(1)}°
      </title>

      {/* Graduated degree ticks (every 15 deg, major ticks at 45 deg intervals) */}
      {TICK_ANGLES.map((deg) => {
        const major = deg % 45 === 0;
        const inner = polar(deg, major ? R_TRACK - 9 : R_TRACK - 6);
        const outer = polar(deg, R_TRACK - 3);
        return (
          <line
            key={deg}
            x1={inner.x.toFixed(1)}
            y1={inner.y.toFixed(1)}
            x2={outer.x.toFixed(1)}
            y2={outer.y.toFixed(1)}
            stroke={major ? 'rgba(237, 237, 237, 0.28)' : 'rgba(237, 237, 237, 0.12)'}
            strokeWidth={major ? '1.25' : '1'}
            strokeLinecap="round"
          />
        );
      })}

      {/* Full mechanical travel range (0..180) */}
      <path
        d={arcPath(0, 180, R_TRACK)}
        fill="none"
        stroke="rgba(237, 237, 237, 0.1)"
        strokeWidth="4"
        strokeLinecap="round"
      />

      {/* Active safe-angle operating window */}
      <path
        d={arcPath(servo.min_angle, servo.max_angle, R_TRACK)}
        fill="none"
        stroke="rgba(59, 158, 255, 0.36)"
        strokeWidth="4"
        strokeLinecap="round"
      />

      {/* Requested angle target pip on outer rim */}
      {reqPip ? (
        <circle
          cx={reqPip.x.toFixed(1)}
          cy={reqPip.y.toFixed(1)}
          r="3.2"
          fill="var(--bg-page)"
          stroke="var(--ink-primary)"
          strokeWidth="1.5"
        />
      ) : null}

      {/* Pivoting precision needle (GPU transform only, no transition:all) */}
      <g
        style={{
          transformOrigin: `${CX}px ${CY}px`,
          transform: `rotate(${needleRotation}deg)`,
          transition: 'transform 200ms cubic-bezier(0.22, 1, 0.36, 1)',
        }}
      >
        <line
          x1={CX}
          y1={CY}
          x2={CX}
          y2={CY - 36}
          stroke={needleColor}
          strokeWidth="2"
          strokeLinecap="round"
        />
      </g>

      {/* Anodized hub */}
      <circle cx={CX} cy={CY} r="5" fill="var(--bg-raised)" stroke="rgba(237, 237, 237, 0.22)" strokeWidth="1" />
      <circle cx={CX} cy={CY} r="2" fill="var(--ink-primary)" />

      {/* Crisp scale endpoints */}
      <text x="10" y="71" fontSize="9.5" fill="#85858b" fontFamily="IBM Plex Mono, monospace">
        0°
      </text>
      <text x="58" y="10" fontSize="9.5" fill="#85858b" fontFamily="IBM Plex Mono, monospace">
        90°
      </text>
      <text x="100" y="71" fontSize="9.5" fill="#85858b" fontFamily="IBM Plex Mono, monospace">
        180°
      </text>
    </svg>
  );
};

const shortPolicy = (policy: string) => {
  switch (policy) {
    case 'replace_pending':
      return 'replace';
    case 'drop_newest':
      return 'drop-new';
    default:
      return policy;
  }
};

const feedbackMeta = (servo: ChannelSnapshot) => {
  switch (servo.feedback_level) {
    case 'physically_verified':
      return { text: 'Verified', cls: 'status-text status-text--ok' };
    case 'simulated_acknowledged':
      return { text: 'Simulated', cls: 'status-text status-text--warn' };
    case 'controller_acknowledged':
      return { text: 'Open-loop', cls: 'status-text status-text--live' };
    case 'requested_only':
      return { text: 'Requested', cls: 'status-text' };
    default:
      return { text: 'Idle', cls: 'status-text' };
  }
};

export const ServoGrid: React.FC<ServoGridProps> = ({
  servos,
  emergencyStopped,
  onManualMove,
}) => {
  const [angles, setAngles] = useState<Record<number, number>>({});
  const [durations, setDurations] = useState<Record<number, number>>({});
  const [sending, setSending] = useState<Record<number, boolean>>({});

  const getAngle = (s: ChannelSnapshot) => angles[s.channel] ?? s.safe_angle;
  const getDuration = (s: ChannelSnapshot) => durations[s.channel] ?? 400;

  const sendMove = async (channel: number, targetAngle: number, durationMs: number) => {
    setSending((prev) => ({ ...prev, [channel]: true }));
    try {
      await onManualMove(channel, targetAngle, durationMs);
    } finally {
      setSending((prev) => ({ ...prev, [channel]: false }));
    }
  };

  return (
    <div>
      <div className="servo-toolbar">
        <div>
          <p className="panel-subtitle" style={{ margin: 0 }}>
            Eight independent bounded channel queues — motion on one servo never blocks another
          </p>
        </div>
        <div className="servo-legend" aria-label="Feedback verification legend">
          <span className="legend-item">
            <span className="live-dot" style={{ color: 'var(--warn)' }} aria-hidden="true" />
            Simulated (Virtual MCU)
          </span>
          <span className="legend-item">
            <span className="live-dot" style={{ color: 'var(--accent)' }} aria-hidden="true" />
            Open-loop (Hardware ack)
          </span>
          <span className="legend-item">
            <span className="live-dot" style={{ color: 'var(--ok)' }} aria-hidden="true" />
            Verified (Physical sensor)
          </span>
        </div>
      </div>

      <div className="servo-grid">
        {servos.map((s) => {
          const status = feedbackMeta(s);
          const angleVal = getAngle(s);
          const durVal = getDuration(s);
          const chKey = String(s.channel).padStart(2, '0');
          const cleanLabel = s.label.replace(/^Servo\s+\d+\s*/i, '').replace(/^\((.*)\)$/, '$1') || s.label;

          return (
            <article
              key={s.channel}
              className={`servo-unit ${s.error_state ? 'servo-unit--error' : ''}`}
            >
              <div className="servo-unit-head">
                <div className="servo-id-group">
                  <span className="ch-keycap">{chKey}</span>
                  <h2 className="servo-ch-title" title={s.label}>
                    {cleanLabel}
                  </h2>
                </div>
                <span className={status.cls}>
                  <span className="live-dot" aria-hidden="true" />
                  {status.text}
                </span>
              </div>

              <div className="servo-limits-line" title={`Policy: ${s.queue_policy}`}>
                {s.min_angle}°–{s.max_angle}° · safe {s.safe_angle}° · {shortPolicy(s.queue_policy)}
              </div>

              <div className="servo-dial-stage">
                <ServoInstrumentDial servo={s} />
                <div className="servo-angle-readout">
                  <span className="spec-label">Acknowledged</span>
                  <span className="servo-angle-primary">
                    {s.acknowledged_angle !== null ? `${s.acknowledged_angle.toFixed(1)}°` : '—'}
                  </span>
                  <span className="servo-angle-req">
                    Req {s.requested_angle !== null ? `${s.requested_angle.toFixed(1)}°` : '—'}
                  </span>
                </div>
              </div>

              <div className="servo-stats-row">
                <div>
                  <div className="spec-label">Queue</div>
                  <div className="spec-val mono">
                    {s.queue_depth}/{s.max_queue_size}
                  </div>
                </div>
                <div>
                  <div className="spec-label">Cooldown</div>
                  <div className="spec-val mono">
                    {s.in_cooldown ? `${s.cooldown_remaining_ms} ms` : 'Ready'}
                  </div>
                </div>
                <div>
                  <div className="spec-label">Ack / Err</div>
                  <div className="spec-val mono">
                    {s.commands_acknowledged} / {s.commands_failed + (s.commands_execution_unknown ?? 0)}
                  </div>
                </div>
              </div>

              {s.error_state ? (
                <div className="feedback-banner feedback-banner--err" style={{ margin: 0, padding: '8px 12px', fontSize: 12 }}>
                  <span>{s.error_state}</span>
                </div>
              ) : null}

              <div className="servo-manual-controls">
                <div className="servo-slider-row">
                  <label htmlFor={`ch-${s.channel}-angle`} className="spec-label" style={{ margin: 0, minWidth: 40 }}>
                    Target
                  </label>
                  <input
                    id={`ch-${s.channel}-angle`}
                    type="range"
                    min={s.min_angle}
                    max={s.max_angle}
                    step={1}
                    value={angleVal}
                    onChange={(e) =>
                      setAngles((prev) => ({ ...prev, [s.channel]: Number(e.target.value) }))
                    }
                  />
                  <span className="mono" style={{ width: 36, textAlign: 'right', fontSize: 13, fontWeight: 500 }}>
                    {angleVal}°
                  </span>
                </div>

                <div className="servo-action-row">
                  <div className="servo-dur-group">
                    <label htmlFor={`ch-${s.channel}-dur`} className="spec-label" style={{ margin: 0 }}>
                      ms
                    </label>
                    <input
                      id={`ch-${s.channel}-dur`}
                      type="number"
                      className="input input--compact mono"
                      min={150}
                      max={5000}
                      step={50}
                      value={durVal}
                      onChange={(e) =>
                        setDurations((prev) => ({ ...prev, [s.channel]: Number(e.target.value) }))
                      }
                      style={{ width: 60 }}
                    />
                  </div>
                  <div className="servo-action-btns">
                    <button
                      type="button"
                      className="btn btn--sm"
                      disabled={emergencyStopped || sending[s.channel]}
                      onClick={() => {
                        setAngles((prev) => ({ ...prev, [s.channel]: s.safe_angle }));
                        sendMove(s.channel, s.safe_angle, durVal);
                      }}
                      aria-label={`Return channel ${s.channel} to safe angle`}
                    >
                      <RotateCcw size={14} strokeWidth={1.5} aria-hidden="true" />
                      Safe
                    </button>
                    <button
                      type="button"
                      className="btn btn--primary btn--sm"
                      disabled={emergencyStopped || sending[s.channel]}
                      onClick={() => sendMove(s.channel, angleVal, durVal)}
                      aria-label={`Move channel ${s.channel} to ${angleVal} degrees`}
                    >
                      <Play size={14} strokeWidth={1.5} aria-hidden="true" />
                      Move
                    </button>
                  </div>
                </div>
              </div>
            </article>
          );
        })}
      </div>
    </div>
  );
};
