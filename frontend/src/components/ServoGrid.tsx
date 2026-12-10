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

const ServoGauge: React.FC<{ servo: ChannelSnapshot }> = ({ servo }) => {
  const toPoint = (angleDeg: number, radius: number) => {
    const rad = ((180 - Math.max(0, Math.min(180, angleDeg))) * Math.PI) / 180;
    return {
      x: 52 + radius * Math.cos(rad),
      y: 52 - radius * Math.sin(rad),
    };
  };

  const arcPath = (startDeg: number, endDeg: number, r: number) => {
    const s = toPoint(startDeg, r);
    const e = toPoint(endDeg, r);
    const largeArc = Math.abs(endDeg - startDeg) > 180 ? 1 : 0;
    return `M ${s.x.toFixed(1)} ${s.y.toFixed(1)} A ${r} ${r} 0 ${largeArc} 1 ${e.x.toFixed(1)} ${e.y.toFixed(1)}`;
  };

  const ackAngle = servo.acknowledged_angle ?? servo.safe_angle;
  const reqAngle = servo.requested_angle;
  const ackTip = toPoint(ackAngle, 34);
  const reqTip = reqAngle !== null ? toPoint(reqAngle, 39) : null;
  const needleColor =
    servo.feedback_level === 'physically_verified'
      ? '#0f7a4c'
      : servo.feedback_level === 'simulated_acknowledged'
        ? '#a65107'
        : '#0f5cc0';

  return (
    <svg
      width="104"
      height="60"
      viewBox="0 0 104 60"
      role="img"
      aria-label={`Servo ${servo.channel} gauge: acknowledged ${ackAngle} degrees`}
    >
      <title>
        Servo {servo.channel} angle gauge. Safe limits {servo.min_angle} to {servo.max_angle} degrees.
        Acknowledged angle {ackAngle} degrees.
      </title>
      <path d={arcPath(0, 180, 38)} fill="none" stroke="#e4e7ec" strokeWidth="6" strokeLinecap="round" />
      <path
        d={arcPath(servo.min_angle, servo.max_angle, 38)}
        fill="none"
        stroke="#bfdbfe"
        strokeWidth="6"
        strokeLinecap="round"
      />
      {reqTip ? (
        <circle cx={reqTip.x} cy={reqTip.y} r="3" fill="#475467" />
      ) : null}
      <line
        x1="52"
        y1="52"
        x2={ackTip.x}
        y2={ackTip.y}
        stroke={needleColor}
        strokeWidth="2.5"
        strokeLinecap="round"
        style={{ transition: 'all 180ms ease-out' }}
      />
      <circle cx="52" cy="52" r="3.5" fill="#111827" />
      <text x="8" y="58" fontSize="9" fill="#667085" fontFamily="IBM Plex Mono, monospace">
        0°
      </text>
      <text x="84" y="58" fontSize="9" fill="#667085" fontFamily="IBM Plex Mono, monospace">
        180°
      </text>
    </svg>
  );
};

const feedbackBadge = (servo: ChannelSnapshot) => {
  switch (servo.feedback_level) {
    case 'physically_verified':
      return { text: 'PHYSICALLY VERIFIED', cls: 'tag tag--ok' };
    case 'simulated_acknowledged':
      return { text: 'SIMULATED ACK', cls: 'tag tag--sim' };
    case 'controller_acknowledged':
      return { text: 'MCU ACK (UNVERIFIED)', cls: 'tag tag--live' };
    case 'requested_only':
      return { text: 'REQUESTED ONLY', cls: 'tag' };
    default:
      return { text: 'IDLE / UNKNOWN', cls: 'tag' };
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
      <div className="panel" style={{ marginBottom: 12 }}>
        <div className="panel-header" style={{ marginBottom: 4, paddingBottom: 0, borderBottom: 0 }}>
          <div>
            <h2 className="panel-title">Eight Independent Servo Channels (CH 1 – CH 8)</h2>
            <p className="panel-subtitle">
              Each channel runs an isolated bounded command queue. Simulated acknowledgements are explicitly distinguished from physical feedback.
            </p>
          </div>
          <div className="inline-actions">
            <span className="tag tag--sim">SIMULATED ACK = Virtual MCU</span>
            <span className="tag tag--live">MCU ACK = Open-loop hardware</span>
            <span className="tag tag--ok">PHYSICALLY VERIFIED = Sensor feedback</span>
          </div>
        </div>
      </div>

      <div className="servo-grid">
        {servos.map((s) => {
          const badge = feedbackBadge(s);
          const angleVal = getAngle(s);
          const durVal = getDuration(s);

          return (
            <article
              key={s.channel}
              className={`servo-unit ${s.error_state ? 'servo-unit--error' : ''}`}
            >
              <div className="servo-unit-head">
                <div>
                  <h3 className="servo-ch-title">
                    CH {s.channel} · {s.label}
                  </h3>
                  <div className="servo-ch-sub mono">
                    Limits [{s.min_angle}°..{s.max_angle}°] · Safe {s.safe_angle}° · {s.queue_policy}
                  </div>
                </div>
                <span className={badge.cls}>{badge.text}</span>
              </div>

              <div className="servo-gauge-row">
                <ServoGauge servo={s} />
                <div className="servo-readouts">
                  <div>
                    <div className="readout-label">Requested</div>
                    <div className="readout-val mono">
                      {s.requested_angle !== null ? `${s.requested_angle.toFixed(1)}°` : '—'}
                    </div>
                  </div>
                  <div>
                    <div className="readout-label">Acknowledged</div>
                    <div className="readout-val mono">
                      {s.acknowledged_angle !== null ? `${s.acknowledged_angle.toFixed(1)}°` : '—'}
                    </div>
                  </div>
                  <div>
                    <div className="readout-label">Queue Depth</div>
                    <div className="readout-val mono">
                      {s.queue_depth} / {s.max_queue_size}
                    </div>
                  </div>
                  <div>
                    <div className="readout-label">Cooldown</div>
                    <div className="readout-val mono">
                      {s.in_cooldown ? `${s.cooldown_remaining_ms} ms` : 'Ready'}
                    </div>
                  </div>
                </div>
              </div>

              <div className="servo-readouts" style={{ fontSize: 11.5 }}>
                <div>
                  <div className="readout-label">Connection / Cmd</div>
                  <div className="readout-val mono">
                    {s.connection_status} · {s.current_command_status ?? 'idle'}
                  </div>
                </div>
                <div>
                  <div className="readout-label">Dispatched / Ack / Err</div>
                  <div className="readout-val mono">
                    {s.commands_dispatched} / {s.commands_acknowledged} / {s.commands_failed}
                  </div>
                </div>
              </div>

              {s.error_state ? (
                <div className="feedback-banner feedback-banner--err" style={{ margin: 0, padding: '4px 8px', fontSize: 11.5 }}>
                  {s.error_state}
                </div>
              ) : null}

              <div className="servo-manual-controls">
                <div className="servo-slider-row">
                  <label htmlFor={`ch-${s.channel}-angle`} className="readout-label" style={{ minWidth: 52 }}>
                    Test °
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
                  <span className="mono" style={{ width: 38, textAlign: 'right', fontWeight: 600 }}>
                    {angleVal}°
                  </span>
                </div>

                <div className="inline-actions" style={{ justifyContent: 'space-between' }}>
                  <div className="inline-actions">
                    <label htmlFor={`ch-${s.channel}-dur`} className="readout-label">
                      ms
                    </label>
                    <input
                      id={`ch-${s.channel}-dur`}
                      type="number"
                      min={150}
                      max={5000}
                      step={50}
                      value={durVal}
                      onChange={(e) =>
                        setDurations((prev) => ({ ...prev, [s.channel]: Number(e.target.value) }))
                      }
                      style={{ width: 68, padding: '2px 5px', fontSize: 12 }}
                    />
                  </div>
                  <div className="inline-actions">
                    <button
                      type="button"
                      className="btn btn--sm"
                      disabled={emergencyStopped || sending[s.channel]}
                      onClick={() => {
                        setAngles((prev) => ({ ...prev, [s.channel]: s.safe_angle }));
                        sendMove(s.channel, s.safe_angle, durVal);
                      }}
                      aria-label={`Move channel ${s.channel} to safe angle`}
                    >
                      <RotateCcw size={12} aria-hidden="true" />
                      Safe
                    </button>
                    <button
                      type="button"
                      className="btn btn--primary btn--sm"
                      disabled={emergencyStopped || sending[s.channel]}
                      onClick={() => sendMove(s.channel, angleVal, durVal)}
                      aria-label={`Move channel ${s.channel} to ${angleVal} degrees`}
                    >
                      <Play size={12} aria-hidden="true" />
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
