import React, { useState } from 'react';
import { Cpu, Gauge, Info, Radio, RefreshCw } from 'lucide-react';
import type { OverviewSnapshot } from '../types';

interface OverviewPanelProps {
  snapshot: OverviewSnapshot;
  onConnectTikTok: (username: string) => Promise<void>;
  onDisconnectTikTok: () => Promise<void>;
  onHeartbeat: () => Promise<void>;
}

export const OverviewPanel: React.FC<OverviewPanelProps> = ({
  snapshot,
  onConnectTikTok,
  onDisconnectTikTok,
  onHeartbeat,
}) => {
  const { connections, safety, metrics } = snapshot;
  const [username, setUsername] = useState(connections.tiktok.username || '');
  const [busy, setBusy] = useState(false);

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
    { label: 'Event Normalization', data: metrics.latencies.normalization },
    { label: 'Rule Evaluation', data: metrics.latencies.rule_evaluation },
    { label: 'Queue Wait', data: metrics.latencies.queue_wait },
    { label: 'Command Dispatch (Network)', data: metrics.latencies.command_dispatch },
    { label: 'Device Acknowledgement', data: metrics.latencies.acknowledgement },
    { label: 'End-to-End Software Pipeline', data: metrics.latencies.end_to_end_software },
  ];

  return (
    <div>
      <div className="kpi-strip">
        <div className="kpi-cell">
          <div className="kpi-label">Events Received</div>
          <div className="kpi-value mono">{metrics.counters.events_received}</div>
          <div className="kpi-meta mono">
            matched {metrics.counters.events_matched} · dedup {metrics.counters.events_deduplicated}
          </div>
        </div>
        <div className="kpi-cell">
          <div className="kpi-label">Commands Dispatched</div>
          <div className="kpi-value mono">{metrics.counters.commands_dispatched}</div>
          <div className="kpi-meta mono">created {metrics.counters.commands_created}</div>
        </div>
        <div className="kpi-cell">
          <div className="kpi-label">Acknowledged</div>
          <div className="kpi-value mono">{metrics.counters.commands_acknowledged}</div>
          <div className="kpi-meta">
            {connections.device.simulated ? 'Simulated MCU ACKs' : 'Controller ACKs'}
          </div>
        </div>
        <div className="kpi-cell">
          <div className="kpi-label">Failed / Rejected</div>
          <div className="kpi-value mono">
            {metrics.counters.commands_failed + metrics.counters.commands_rejected}
          </div>
          <div className="kpi-meta mono">
            failed {metrics.counters.commands_failed} · rejected {metrics.counters.commands_rejected} · exp{' '}
            {metrics.counters.commands_expired}
          </div>
        </div>
        <div className="kpi-cell">
          <div className="kpi-label">Pipeline E2E p50 / p95</div>
          <div className="kpi-value mono">
            {metrics.latencies.end_to_end_software.p50_ms.toFixed(1)} /{' '}
            {metrics.latencies.end_to_end_software.p95_ms.toFixed(1)} ms
          </div>
          <div className="kpi-meta mono">
            p99 {metrics.latencies.end_to_end_software.p99_ms.toFixed(1)} ms
          </div>
        </div>
        <div className="kpi-cell">
          <div className="kpi-label">Pending Queue / Power</div>
          <div className="kpi-value mono">
            {metrics.counters.current_queue_depth}{' '}
            <span style={{ fontSize: 13, fontWeight: 500, color: 'var(--ink-secondary)' }}>
              (peak {metrics.counters.peak_queue_depth})
            </span>
          </div>
          <div className="kpi-meta mono">
            active {safety.active_moving_channels.length}/{safety.max_simultaneous_moving_servos} ·{' '}
            {safety.active_power_ma}/{safety.max_power_budget_ma} mA
          </div>
        </div>
      </div>

      <div className="two-col">
        <section className="panel">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">
                <Radio size={15} aria-hidden="true" />
                TikTok LIVE Connection
              </h2>
              <p className="panel-subtitle">
                Strict separation between Live Mode and Simulation Mode. Live failures never silently switch to simulated events.
              </p>
            </div>
            <span className={`tag ${connections.tiktok.state === 'connected' ? 'tag--ok' : ''}`}>
              {connections.tiktok.state.toUpperCase()}
            </span>
          </div>

          <form onSubmit={handleConnect} className="inline-actions" style={{ marginBottom: 10 }}>
            <div className="field" style={{ flex: 1, minWidth: 200 }}>
              <label htmlFor="tiktok-live-user">Creator Username (without @)</label>
              <input
                id="tiktok-live-user"
                name="username"
                type="text"
                value={username}
                onChange={(e) => setUsername(e.target.value)}
                placeholder="e.g. creator_handle"
                autoCorrect="off"
                autoCapitalize="none"
                spellCheck={false}
              />
            </div>
            <div style={{ alignSelf: 'flex-end' }} className="inline-actions">
              <button type="submit" className="btn btn--primary" disabled={busy || !username.trim()}>
                Connect LIVE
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

          <div className="servo-readouts" style={{ marginBottom: 10 }}>
            <div>
              <div className="readout-label">Connector</div>
              <div className="readout-val mono">
                {connections.tiktok.provider} v{connections.tiktok.connector_version}
              </div>
            </div>
            <div>
              <div className="readout-label">Active Streaks / Room</div>
              <div className="readout-val mono">
                {snapshot.active_streaks} active · room {connections.tiktok.room_id ?? '—'}
              </div>
            </div>
            <div>
              <div className="readout-label">Reconnect Attempts</div>
              <div className="readout-val mono">
                {connections.tiktok.reconnect_attempt}
                {connections.tiktok.next_retry_in_s
                  ? ` (next in ${connections.tiktok.next_retry_in_s}s)`
                  : ''}
              </div>
            </div>
            <div>
              <div className="readout-label">Last Error</div>
              <div className="readout-val" style={{ color: connections.tiktok.last_error ? 'var(--danger)' : undefined }}>
                {connections.tiktok.last_error ?? 'None'}
              </div>
            </div>
          </div>

          <div className="feedback-banner feedback-banner--warn" style={{ marginBottom: 0 }}>
            <Info size={13} aria-hidden="true" style={{ verticalAlign: 'middle', marginRight: 6 }} />
            <strong>Unofficial API Notice:</strong> {connections.tiktok.disclosure}
          </div>
        </section>

        <section className="panel">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">
                <Cpu size={15} aria-hidden="true" />
                Microcontroller Link
              </h2>
              <p className="panel-subtitle">
                Local network device transport health, heartbeat, and verified capabilities.
              </p>
            </div>
            <button type="button" className="btn btn--sm" onClick={onHeartbeat}>
              <RefreshCw size={13} aria-hidden="true" />
              Heartbeat
            </button>
          </div>

          <div className="servo-readouts">
            <div>
              <div className="readout-label">Device ID</div>
              <div className="readout-val mono">{connections.device.device_id}</div>
            </div>
            <div>
              <div className="readout-label">Transport</div>
              <div className="readout-val mono">{connections.device.protocol.toUpperCase()}</div>
            </div>
            <div>
              <div className="readout-label">Firmware</div>
              <div className="readout-val mono">{connections.device.firmware_version}</div>
            </div>
            <div>
              <div className="readout-label">Heartbeat RTT</div>
              <div className="readout-val mono">
                {connections.device.heartbeat_latency_ms != null
                  ? `${connections.device.heartbeat_latency_ms} ms`
                  : '—'}
              </div>
            </div>
            <div>
              <div className="readout-label">Idempotency (Safe Retry)</div>
              <div className="readout-val">
                {connections.device.capabilities.supports_idempotency ? 'Supported' : 'Not Supported (No Auto-Retry)'}
              </div>
            </div>
            <div>
              <div className="readout-label">Physical Position Sensor</div>
              <div className="readout-val">
                {connections.device.capabilities.supports_physical_feedback
                  ? 'Reported by Hardware'
                  : 'Unavailable (Open-Loop / Simulated)'}
              </div>
            </div>
            <div>
              <div className="readout-label">Backend CPU / RSS</div>
              <div className="readout-val mono">
                {metrics.resources.cpu_percent}% · {metrics.resources.memory_rss_mb} MB
              </div>
            </div>
            <div>
              <div className="readout-label">SQLite Write Queue</div>
              <div className="readout-val mono">
                pending {snapshot.storage.pending_writes} · err {snapshot.storage.db_errors}
              </div>
            </div>
          </div>

          {connections.device.error ? (
            <div className="feedback-banner feedback-banner--err" style={{ marginTop: 10, marginBottom: 0 }}>
              Transport error: {connections.device.error}
            </div>
          ) : null}
        </section>
      </div>

      <section className="panel" style={{ marginTop: 12 }}>
        <div className="panel-header">
          <div>
            <h2 className="panel-title">
              <Gauge size={15} aria-hidden="true" />
              Software Pipeline Latency Breakdown (ms)
            </h2>
            <p className="panel-subtitle">
              Measured over local runtime workloads. Does not represent external TikTok CDN or physical mechanical travel time.
            </p>
          </div>
          <span className="mono" style={{ fontSize: 12, color: 'var(--ink-secondary)' }}>
            Uptime: {metrics.uptime_seconds}s
          </span>
        </div>

        <div className="table-wrapper" tabIndex={0} role="region" aria-labelledby="latency-cap">
          <table className="data-table">
            <caption id="latency-cap" className="visually-hidden">
              Measured pipeline stage latencies in milliseconds
            </caption>
            <thead>
              <tr>
                <th scope="col">Pipeline Stage</th>
                <th scope="col">Samples</th>
                <th scope="col">p50 (ms)</th>
                <th scope="col">p95 (ms)</th>
                <th scope="col">p99 (ms)</th>
                <th scope="col">Avg (ms)</th>
                <th scope="col">Max (ms)</th>
              </tr>
            </thead>
            <tbody>
              {latencyRows.map((row) => (
                <tr key={row.label}>
                  <td>{row.label}</td>
                  <td className="mono">{row.data.count}</td>
                  <td className="mono">{row.data.p50_ms.toFixed(3)}</td>
                  <td className="mono">{row.data.p95_ms.toFixed(3)}</td>
                  <td className="mono">{row.data.p99_ms.toFixed(3)}</td>
                  <td className="mono">{row.data.avg_ms.toFixed(3)}</td>
                  <td className="mono">{row.data.max_ms.toFixed(3)}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </section>
    </div>
  );
};
