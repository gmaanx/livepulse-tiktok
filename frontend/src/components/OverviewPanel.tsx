import React, { useState } from 'react';
import { CheckCircle2, Info, RefreshCw } from 'lucide-react';
import { api } from '../api/client';
import type { DiagnosticsReport, OverviewSnapshot } from '../types';

interface OverviewPanelProps {
  snapshot: OverviewSnapshot;
  onConnectTikTok: (username: string) => Promise<void>;
  onDisconnectTikTok: () => Promise<void>;
  onHeartbeat: () => Promise<void>;
}

const formatStateLabel = (state: string) =>
  state
    .split('_')
    .map((w, i) => (i === 0 ? w.charAt(0).toUpperCase() + w.slice(1) : w))
    .join(' ');

export const OverviewPanel: React.FC<OverviewPanelProps> = ({
  snapshot,
  onConnectTikTok,
  onDisconnectTikTok,
  onHeartbeat,
}) => {
  const { connections, safety, metrics } = snapshot;
  const [username, setUsername] = useState(connections.tiktok.username || '');
  const [busy, setBusy] = useState(false);
  const [diag, setDiag] = useState<DiagnosticsReport | null>(null);
  const [diagBusy, setDiagBusy] = useState(false);

  const runDiag = async () => {
    setDiagBusy(true);
    try {
      setDiag(await api.getDiagnostics());
    } finally {
      setDiagBusy(false);
    }
  };

  const isLiveActive = ['connected', 'connecting', 'reconnecting', 'rate_limited', 'offline'].includes(
    connections.tiktok.state
  );

  const handleConnect = async (e: React.FormEvent) => {
    e.preventDefault();
    if (!username.trim()) return;
    setBusy(true);
    try {
      await onConnectTikTok(username.trim());
    } finally {
      setBusy(false);
    }
  };

  const handleDisconnect = async () => {
    setBusy(true);
    try {
      await onDisconnectTikTok();
    } finally {
      setBusy(false);
    }
  };

  const latencyRows = [
    { label: 'Event normalization', data: metrics.latencies.normalization },
    { label: 'Rule evaluation', data: metrics.latencies.rule_evaluation },
    { label: 'Queue wait', data: metrics.latencies.queue_wait },
    { label: 'Command dispatch (network)', data: metrics.latencies.command_dispatch },
    { label: 'Device acknowledgement', data: metrics.latencies.acknowledgement },
    { label: 'End-to-end software pipeline', data: metrics.latencies.end_to_end_software },
  ];

  const recon = metrics.command_reconciliation;
  const bd = recon?.breakdown;
  const ackCount = bd?.acknowledged ?? metrics.counters.commands_acknowledged;
  const policyCount = (bd?.dropped_queue ?? 0) + (bd?.replaced ?? 0) + (bd?.coalesced ?? 0);
  const guardCount = (bd?.rejected_safety ?? 0) + (bd?.expired ?? 0) + (bd?.cancelled ?? 0);
  const errCount = (bd?.failed ?? 0) + (bd?.execution_unknown ?? 0);

  return (
    <div>
      {/* 4 Primary Telemetry Figures */}
      <div className="kpi-strip">
        <div className="kpi-cell">
          <div className="kpi-label">Events received</div>
          <div className="kpi-value">{metrics.counters.events_received}</div>
          <div className="kpi-meta">
            matched {metrics.counters.events_matched} · dedup {metrics.counters.events_deduplicated}
          </div>
        </div>

        <div className="kpi-cell">
          <div className="kpi-label">Commands acknowledged</div>
          <div className="kpi-value">{metrics.counters.commands_acknowledged}</div>
          <div className="kpi-meta">
            of {metrics.counters.commands_created} created ·{' '}
            {connections.device.simulated ? 'virtual MCU' : 'hardware'}
          </div>
        </div>

        <div className="kpi-cell">
          <div className="kpi-label">Software E2E p50</div>
          <div className="kpi-value">
            {metrics.latencies.end_to_end_software.p50_ms.toFixed(1)}
            <span className="kpi-value-unit">ms</span>
          </div>
          <div className="kpi-meta">
            p95 {metrics.latencies.end_to_end_software.p95_ms.toFixed(1)} ms · p99{' '}
            {metrics.latencies.end_to_end_software.p99_ms.toFixed(1)} ms
          </div>
        </div>

        <div className="kpi-cell">
          <div className="kpi-label">Active motion &amp; power</div>
          <div className="kpi-value">
            {safety.active_moving_channels.length}/{safety.max_simultaneous_moving_servos}
            <span className="kpi-value-unit">servos</span>
          </div>
          <div className="kpi-meta">
            {safety.active_power_ma}/{safety.max_power_budget_ma} mA · queue{' '}
            {metrics.counters.current_queue_depth} (peak {metrics.counters.peak_queue_depth})
          </div>
        </div>
      </div>

      {/* Craft Moment #2: Command Lifecycle Reconciliation & Readiness Diagnostics */}
      <section className="panel" style={{ marginBottom: 16 }}>
        <div className="panel-header">
          <div>
            <h2 className="panel-title">Command lifecycle reconciliation and diagnostics</h2>
            <p className="panel-subtitle">
              Every created command resolves to an explicit outcome with zero silent loss
            </p>
          </div>
          <div className="inline-actions">
            {recon ? (
              <span className={`tag ${recon.reconciled ? 'tag--ok' : 'tag--err'}`}>
                <span className="live-dot" aria-hidden="true" />
                {recon.reconciled
                  ? `Reconciled (${recon.created} = ${recon.accounted})`
                  : `Unaccounted: ${recon.unaccounted}`}
              </span>
            ) : null}
            <button
              type="button"
              className="btn btn--primary btn--sm"
              onClick={runDiag}
              disabled={diagBusy}
            >
              <CheckCircle2 size={14} strokeWidth={1.5} aria-hidden="true" />
              {diagBusy ? 'Running checks' : 'Run diagnostics'}
            </button>
          </div>
        </div>

        {recon && bd ? (
          <>
            <div
              className="recon-bar-track"
              role="img"
              aria-label={`Command outcomes: ${ackCount} acknowledged, ${policyCount} policy absorbed, ${guardCount} safety guarded, ${errCount} failed or unknown`}
            >
              {ackCount > 0 ? (
                <div className="recon-seg recon-seg--ack" style={{ flexGrow: ackCount }} />
              ) : null}
              {policyCount > 0 ? (
                <div className="recon-seg recon-seg--policy" style={{ flexGrow: policyCount }} />
              ) : null}
              {guardCount > 0 ? (
                <div className="recon-seg recon-seg--warn" style={{ flexGrow: guardCount }} />
              ) : null}
              {errCount > 0 ? (
                <div className="recon-seg recon-seg--err" style={{ flexGrow: errCount }} />
              ) : null}
            </div>

            <div className="recon-grid">
              <div className="recon-item">
                <span className="recon-legend-label">Created</span>
                <span className="recon-num">{recon.created}</span>
              </div>
              <div className="recon-item">
                <span className="recon-legend-label">
                  <span className="recon-swatch" style={{ background: 'var(--ok)' }} aria-hidden="true" />
                  Acknowledged
                </span>
                <span className="recon-num">{bd.acknowledged}</span>
              </div>
              <div className="recon-item">
                <span className="recon-legend-label">
                  <span className="recon-swatch" style={{ background: 'var(--accent)' }} aria-hidden="true" />
                  Replaced / coalesced
                </span>
                <span className="recon-num">
                  {bd.replaced} / {bd.coalesced}
                </span>
              </div>
              <div className="recon-item">
                <span className="recon-legend-label">
                  <span className="recon-swatch" style={{ background: 'var(--accent)' }} aria-hidden="true" />
                  Queue dropped
                </span>
                <span className="recon-num">{bd.dropped_queue}</span>
              </div>
              <div className="recon-item">
                <span className="recon-legend-label">
                  <span className="recon-swatch" style={{ background: 'var(--warn)' }} aria-hidden="true" />
                  Safety rejected
                </span>
                <span className="recon-num">{bd.rejected_safety}</span>
              </div>
              <div className="recon-item">
                <span className="recon-legend-label">
                  <span className="recon-swatch" style={{ background: 'var(--warn)' }} aria-hidden="true" />
                  Expired / cancelled
                </span>
                <span className="recon-num">
                  {bd.expired} / {bd.cancelled}
                </span>
              </div>
              <div className="recon-item">
                <span className="recon-legend-label">
                  <span className="recon-swatch" style={{ background: 'var(--danger)' }} aria-hidden="true" />
                  Failed / unknown
                </span>
                <span className="recon-num">
                  {bd.failed} / {bd.execution_unknown}
                </span>
              </div>
            </div>
          </>
        ) : null}

        {diag ? (
          <div className="diag-list" aria-label="Connection diagnostics results">
            {diag.checks.map((c) => (
              <div key={c.id} className="diag-row">
                <div className="diag-row-head">
                  <span>{c.title}</span>
                  <span
                    className={`status-text ${
                      c.status === 'ok'
                        ? 'status-text--ok'
                        : c.status === 'warn'
                          ? 'status-text--warn'
                          : 'status-text--err'
                    }`}
                  >
                    <span className="live-dot" aria-hidden="true" />
                    {c.status === 'ok' ? 'Pass' : c.status === 'warn' ? 'Notice' : 'Error'}
                  </span>
                </div>
                <div className="diag-row-detail">{c.detail}</div>
              </div>
            ))}
          </div>
        ) : null}
      </section>

      {/* Asymmetric Operational Split: TikTok LIVE Source + Microcontroller Link */}
      <div className="two-col">
        <section className="panel">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">TikTok LIVE source</h2>
              <p className="panel-subtitle">
                Live stream errors never silently fall back to simulated events
              </p>
            </div>
            <span
              className={`status-text ${
                connections.tiktok.state === 'connected'
                  ? 'status-text--ok'
                  : connections.tiktok.state === 'error' || connections.tiktok.state === 'rate_limited'
                    ? 'status-text--err'
                    : ''
              }`}
            >
              <span className="live-dot" aria-hidden="true" />
              {formatStateLabel(connections.tiktok.state)}
            </span>
          </div>

          <form onSubmit={handleConnect} className="inline-actions" style={{ marginBottom: 16 }}>
            <div className="field" style={{ flex: 1, minWidth: 200 }}>
              <label htmlFor="tiktok-live-user">Creator handle</label>
              <input
                id="tiktok-live-user"
                name="username"
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="creator_handle"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
              />
            </div>
            <div style={{ alignSelf: 'flex-end' }} className="inline-actions">
              <button type="submit" className="btn btn--primary" disabled={busy || !username.trim()}>
                Connect live
              </button>
              <button
                type="button"
                className="btn"
                onClick={handleDisconnect}
                disabled={busy || !isLiveActive}
              >
                Disconnect
              </button>
            </div>
          </form>

          <div className="spec-grid" style={{ marginBottom: 16 }}>
            <div>
              <div className="spec-label">Connector</div>
              <div className="spec-val mono">
                {connections.tiktok.provider} v{connections.tiktok.connector_version}
              </div>
            </div>
            <div>
              <div className="spec-label">Active streaks / room</div>
              <div className="spec-val mono">
                {snapshot.active_streaks} active · {connections.tiktok.room_id ?? '—'}
              </div>
            </div>
            <div>
              <div className="spec-label">Reconnect attempts</div>
              <div className="spec-val mono">
                {connections.tiktok.reconnect_attempt}
                {connections.tiktok.next_retry_in_s
                  ? ` (retry in ${connections.tiktok.next_retry_in_s} s)`
                  : ''}
              </div>
            </div>
            <div>
              <div className="spec-label">Last error</div>
              <div
                className="spec-val"
                style={{ color: connections.tiktok.last_error ? 'var(--danger)' : 'var(--ink-secondary)' }}
              >
                {connections.tiktok.last_error ?? 'None'}
              </div>
            </div>
          </div>

          <div className="feedback-banner feedback-banner--warn" style={{ marginBottom: 0 }}>
            <span style={{ display: 'inline-flex', alignItems: 'flex-start', gap: 8 }}>
              <Info size={16} strokeWidth={1.5} aria-hidden="true" style={{ flexShrink: 0, marginTop: 2, color: 'var(--warn)' }} />
              <span style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
                <strong style={{ color: 'var(--ink-primary)', fontWeight: 500 }}>Unofficial API:</strong>{' '}
                {connections.tiktok.disclosure}
              </span>
            </span>
          </div>
        </section>

        <section className="panel">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">Microcontroller link</h2>
              <p className="panel-subtitle">
                Local network transport health and discovered device capabilities
              </p>
            </div>
            <button type="button" className="btn btn--sm" onClick={onHeartbeat}>
              <RefreshCw size={14} strokeWidth={1.5} aria-hidden="true" />
              Heartbeat
            </button>
          </div>

          <div className="spec-grid">
            <div>
              <div className="spec-label">Device ID</div>
              <div className="spec-val mono">{connections.device.device_id}</div>
            </div>
            <div>
              <div className="spec-label">Transport</div>
              <div className="spec-val mono">{connections.device.protocol.toUpperCase()}</div>
            </div>
            <div>
              <div className="spec-label">Firmware</div>
              <div className="spec-val mono">{connections.device.firmware_version}</div>
            </div>
            <div>
              <div className="spec-label">Heartbeat RTT</div>
              <div className="spec-val mono">
                {connections.device.heartbeat_latency_ms != null
                  ? `${connections.device.heartbeat_latency_ms.toFixed(2)} ms`
                  : '—'}
              </div>
            </div>
            <div>
              <div className="spec-label">Idempotent retry</div>
              <div className="spec-val">
                {connections.device.capabilities.supports_idempotency ? 'Supported' : 'Disabled (safe default)'}
              </div>
            </div>
            <div>
              <div className="spec-label">Position sensor</div>
              <div className="spec-val">
                {connections.device.capabilities.supports_physical_feedback
                  ? 'Hardware verified'
                  : 'Open-loop / simulated'}
              </div>
            </div>
            <div>
              <div className="spec-label">Backend CPU / RSS</div>
              <div className="spec-val mono">
                {metrics.resources.cpu_percent}% · {metrics.resources.memory_rss_mb} MB
              </div>
            </div>
            <div>
              <div className="spec-label">SQLite queue</div>
              <div className="spec-val mono">
                {snapshot.storage.pending_writes} pending · {snapshot.storage.db_errors} err
              </div>
            </div>
          </div>

          {connections.device.error ? (
            <div className="feedback-banner feedback-banner--err" style={{ marginTop: 16, marginBottom: 0 }}>
              <span>{connections.device.error}</span>
            </div>
          ) : null}
        </section>
      </div>

      {/* Stage Latencies */}
      <section className="panel" style={{ marginTop: 16 }}>
        <div className="panel-header">
          <div>
            <h2 className="panel-title">Software pipeline latency</h2>
            <p className="panel-subtitle">
              Measured over local runtime workloads — excludes TikTok CDN propagation and physical servo travel
            </p>
          </div>
          <span className="mono" style={{ fontSize: 12, color: 'var(--ink-muted)' }}>
            Uptime {metrics.uptime_seconds} s
          </span>
        </div>

        <div className="table-wrapper" tabIndex={0} role="region" aria-labelledby="latency-cap">
          <table className="data-table">
            <caption id="latency-cap" className="visually-hidden">
              Measured pipeline stage latencies in milliseconds
            </caption>
            <thead>
              <tr>
                <th scope="col">Pipeline stage</th>
                <th scope="col" className="num-col">Samples</th>
                <th scope="col" className="num-col">p50 (ms)</th>
                <th scope="col" className="num-col">p95 (ms)</th>
                <th scope="col" className="num-col">p99 (ms)</th>
                <th scope="col" className="num-col">Avg (ms)</th>
                <th scope="col" className="num-col">Max (ms)</th>
              </tr>
            </thead>
            <tbody>
              {latencyRows.map((row) => (
                <tr key={row.label}>
                  <td>{row.label}</td>
                  <td className="num-col">{row.data.count}</td>
                  <td className="num-col">{row.data.p50_ms.toFixed(3)}</td>
                  <td className="num-col">{row.data.p95_ms.toFixed(3)}</td>
                  <td className="num-col">{row.data.p99_ms.toFixed(3)}</td>
                  <td className="num-col">{row.data.avg_ms.toFixed(3)}</td>
                  <td className="num-col">{row.data.max_ms.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};
