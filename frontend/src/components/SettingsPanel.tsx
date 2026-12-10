import React, { useEffect, useState } from 'react';
import { ArchiveRestore, Save } from 'lucide-react';
import { api } from '../api/client';
import type { AppConfig, ConfigBackupItem, QueuePolicy } from '../types';

interface SettingsPanelProps {
  config: AppConfig;
  onSaved: (cfg: AppConfig) => void;
  onNotify: (msg: string, isError?: boolean) => void;
}

export const SettingsPanel: React.FC<SettingsPanelProps> = ({ config, onSaved, onNotify }) => {
  const [form, setForm] = useState<AppConfig>(structuredClone(config));
  const [saving, setSaving] = useState(false);
  const [backups, setBackups] = useState<ConfigBackupItem[]>([]);
  const [backupLabel, setBackupLabel] = useState('');

  const refreshBackups = async () => {
    try {
      setBackups(await api.listBackups());
    } catch {
      // Ignore if backend unavailable
    }
  };

  useEffect(() => {
    setForm(structuredClone(config));
    refreshBackups();
  }, [config]);

  const handleCreateBackup = async () => {
    try {
      await api.createBackup(backupLabel.trim() || 'Manual operator snapshot');
      setBackupLabel('');
      await refreshBackups();
      onNotify('Saved configuration backup snapshot.');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Backup failed', true);
    }
  };

  const handleRestore = async (id: number, label: string) => {
    try {
      const restored = await api.restoreBackup(id);
      onSaved(restored);
      await refreshBackups();
      onNotify(`Restored configuration backup #${id} (${label}).`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Restore failed', true);
    }
  };

  const handleSubmit = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      const updated = await api.updateConfig(form);
      onSaved(updated);
      onNotify('Configuration saved and hot-reloaded.');
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed updating settings', true);
    } finally {
      setSaving(false);
    }
  };

  return (
    <form onSubmit={handleSubmit} className="panel">
      <div className="panel-header">
        <div>
          <h2 className="panel-title">System Configuration &amp; Hardware Safety Settings</h2>
          <p className="panel-subtitle">
            Hot-reloaded immediately upon save. Device endpoints default to localhost for local network safety.
          </p>
        </div>
        <button type="submit" className="btn btn--primary" disabled={saving}>
          <Save size={14} aria-hidden="true" />
          Save &amp; Apply Changes
        </button>
      </div>

      <fieldset>
        <legend>TikTok LIVE Source</legend>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="set-tt-user">Default TikTok Username</label>
            <input
              id="set-tt-user"
              type="text"
              value={form.tiktok.username}
              onChange={(e) =>
                setForm({ ...form, tiktok: { ...form.tiktok, username: e.target.value } })
              }
              autoCorrect="off"
              autoCapitalize="none"
              spellCheck={false}
            />
          </div>
          <div className="field">
            <label htmlFor="set-tt-base">Reconnect Base Delay (s)</label>
            <input
              id="set-tt-base"
              type="number"
              step="0.5"
              min={0.5}
              max={60}
              value={form.tiktok.reconnect_base_delay_s}
              onChange={(e) =>
                setForm({
                  ...form,
                  tiktok: { ...form.tiktok, reconnect_base_delay_s: Number(e.target.value) },
                })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-tt-max">Reconnect Max Delay (s)</label>
            <input
              id="set-tt-max"
              type="number"
              min={2}
              max={600}
              value={form.tiktok.reconnect_max_delay_s}
              onChange={(e) =>
                setForm({
                  ...form,
                  tiktok: { ...form.tiktok, reconnect_max_delay_s: Number(e.target.value) },
                })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-tt-key">EulerStream Sign API Key (optional)</label>
            <input
              id="set-tt-key"
              type="password"
              value={form.tiktok.sign_api_key}
              onChange={(e) =>
                setForm({ ...form, tiktok: { ...form.tiktok, sign_api_key: e.target.value } })
              }
            />
          </div>
        </div>
      </fieldset>

      <fieldset>
        <legend>Local Network Microcontroller Transport</legend>
        <div className="inline-actions" style={{ marginBottom: 10 }}>
          {(['http', 'websocket', 'mqtt'] as const).map((proto) => (
            <label key={proto} className="checkbox-row" style={{ marginRight: 12 }}>
              <input
                type="radio"
                name="transport-proto"
                checked={form.transport.protocol === proto}
                onChange={() =>
                  setForm({ ...form, transport: { ...form.transport, protocol: proto } })
                }
              />
              <span>{proto.toUpperCase()}</span>
            </label>
          ))}
        </div>

        <div className="form-grid">
          <div className="field">
            <label htmlFor="set-dev-host">Device Host / IP (HTTP/WS)</label>
            <input
              id="set-dev-host"
              type="text"
              value={form.transport.host}
              onChange={(e) =>
                setForm({ ...form, transport: { ...form.transport, host: e.target.value } })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-dev-port">Device Port</label>
            <input
              id="set-dev-port"
              type="number"
              min={1}
              max={65535}
              value={form.transport.port}
              onChange={(e) =>
                setForm({ ...form, transport: { ...form.transport, port: Number(e.target.value) } })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-dev-tok">Device Auth Token</label>
            <input
              id="set-dev-tok"
              type="password"
              value={form.transport.auth_token}
              onChange={(e) =>
                setForm({ ...form, transport: { ...form.transport, auth_token: e.target.value } })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-timeout">Request Timeout (ms)</label>
            <input
              id="set-timeout"
              type="number"
              min={100}
              max={30000}
              value={form.transport.timeout_ms}
              onChange={(e) =>
                setForm({
                  ...form,
                  transport: { ...form.transport, timeout_ms: Number(e.target.value) },
                })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-hb">Heartbeat Interval (ms)</label>
            <input
              id="set-hb"
              type="number"
              min={500}
              max={60000}
              value={form.transport.heartbeat_interval_ms}
              onChange={(e) =>
                setForm({
                  ...form,
                  transport: { ...form.transport, heartbeat_interval_ms: Number(e.target.value) },
                })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-retries">Max Bounded Retries</label>
            <input
              id="set-retries"
              type="number"
              min={0}
              max={5}
              value={form.transport.max_retries}
              onChange={(e) =>
                setForm({
                  ...form,
                  transport: { ...form.transport, max_retries: Number(e.target.value) },
                })
              }
            />
          </div>
        </div>

        <div className="checkbox-row" style={{ marginTop: 8 }}>
          <input
            id="set-idemp"
            type="checkbox"
            checked={form.transport.device_supports_idempotency}
            onChange={(e) =>
              setForm({
                ...form,
                transport: { ...form.transport, device_supports_idempotency: e.target.checked },
              })
            }
          />
          <label htmlFor="set-idemp">
            Device supports command_id idempotency (ONLY enable retries when firmware deduplicates command IDs)
          </label>
        </div>

        {form.transport.protocol === 'mqtt' ? (
          <div className="form-grid" style={{ marginTop: 10 }}>
            <div className="field">
              <label htmlFor="set-mqtt-host">MQTT Broker Host</label>
              <input
                id="set-mqtt-host"
                type="text"
                value={form.transport.mqtt_host}
                onChange={(e) =>
                  setForm({
                    ...form,
                    transport: { ...form.transport, mqtt_host: e.target.value },
                  })
                }
              />
            </div>
            <div className="field">
              <label htmlFor="set-mqtt-port">MQTT Broker Port</label>
              <input
                id="set-mqtt-port"
                type="number"
                value={form.transport.mqtt_port}
                onChange={(e) =>
                  setForm({
                    ...form,
                    transport: { ...form.transport, mqtt_port: Number(e.target.value) },
                  })
                }
              />
            </div>
            <div className="field">
              <label htmlFor="set-mqtt-pref">MQTT Topic Prefix</label>
              <input
                id="set-mqtt-pref"
                type="text"
                value={form.transport.mqtt_topic_prefix}
                onChange={(e) =>
                  setForm({
                    ...form,
                    transport: { ...form.transport, mqtt_topic_prefix: e.target.value },
                  })
                }
              />
            </div>
          </div>
        ) : null}
      </fieldset>

      <fieldset>
        <legend>Hardware Safety Limits &amp; Power Budget</legend>
        <div className="form-grid">
          <div className="field">
            <label htmlFor="set-gmin">Global Min Angle (°)</label>
            <input
              id="set-gmin"
              type="number"
              min={0}
              max={179}
              value={form.safety.global_min_angle}
              onChange={(e) =>
                setForm({
                  ...form,
                  safety: { ...form.safety, global_min_angle: Number(e.target.value) },
                })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-gmax">Global Max Angle (°)</label>
            <input
              id="set-gmax"
              type="number"
              min={1}
              max={180}
              value={form.safety.global_max_angle}
              onChange={(e) =>
                setForm({
                  ...form,
                  safety: { ...form.safety, global_max_angle: Number(e.target.value) },
                })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-simul">Max Simultaneous Servos (1–8)</label>
            <input
              id="set-simul"
              type="number"
              min={1}
              max={8}
              value={form.safety.max_simultaneous_moving_servos}
              onChange={(e) =>
                setForm({
                  ...form,
                  safety: {
                    ...form.safety,
                    max_simultaneous_moving_servos: Number(e.target.value),
                  },
                })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-pwr">Power Budget Cap (mA)</label>
            <input
              id="set-pwr"
              type="number"
              min={200}
              max={20000}
              value={form.safety.max_power_budget_ma}
              onChange={(e) =>
                setForm({
                  ...form,
                  safety: { ...form.safety, max_power_budget_ma: Number(e.target.value) },
                })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-ttl">Stale Command TTL (ms)</label>
            <input
              id="set-ttl"
              type="number"
              min={200}
              max={60000}
              value={form.safety.command_ttl_ms}
              onChange={(e) =>
                setForm({
                  ...form,
                  safety: { ...form.safety, command_ttl_ms: Number(e.target.value) },
                })
              }
            />
          </div>
          <div className="field">
            <label htmlFor="set-streak-exp">Streak Expiration (s)</label>
            <input
              id="set-streak-exp"
              type="number"
              step="0.5"
              min={0.5}
              max={120}
              value={form.streak.expiration_seconds}
              onChange={(e) =>
                setForm({
                  ...form,
                  streak: { ...form.streak, expiration_seconds: Number(e.target.value) },
                })
              }
            />
          </div>
        </div>
      </fieldset>

      <fieldset>
        <legend>Per-Channel Servo Limits &amp; Queue Policies (CH 1 – CH 8)</legend>
        <div className="table-wrapper" tabIndex={0} role="region" aria-labelledby="ch-cfg-cap">
          <table className="data-table">
            <caption id="ch-cfg-cap" className="visually-hidden">
              Per-channel servo limits and queue policies
            </caption>
            <thead>
              <tr>
                <th scope="col">CH</th>
                <th scope="col">Label</th>
                <th scope="col">Min °</th>
                <th scope="col">Max °</th>
                <th scope="col">Safe °</th>
                <th scope="col">Cooldown ms</th>
                <th scope="col">Max Queue</th>
                <th scope="col">Queue Policy</th>
                <th scope="col">Est. mA</th>
              </tr>
            </thead>
            <tbody>
              {form.servos.map((s, idx) => (
                <tr key={s.channel}>
                  <td className="mono" style={{ fontWeight: 700 }}>
                    CH {s.channel}
                  </td>
                  <td>
                    <input
                      aria-label={`Channel ${s.channel} label`}
                      type="text"
                      value={s.label}
                      onChange={(e) => {
                        const next = [...form.servos];
                        next[idx] = { ...s, label: e.target.value };
                        setForm({ ...form, servos: next });
                      }}
                      style={{ width: 170 }}
                    />
                  </td>
                  <td>
                    <input
                      aria-label={`Channel ${s.channel} min angle`}
                      type="number"
                      value={s.min_angle}
                      onChange={(e) => {
                        const next = [...form.servos];
                        next[idx] = { ...s, min_angle: Number(e.target.value) };
                        setForm({ ...form, servos: next });
                      }}
                      style={{ width: 64 }}
                    />
                  </td>
                  <td>
                    <input
                      aria-label={`Channel ${s.channel} max angle`}
                      type="number"
                      value={s.max_angle}
                      onChange={(e) => {
                        const next = [...form.servos];
                        next[idx] = { ...s, max_angle: Number(e.target.value) };
                        setForm({ ...form, servos: next });
                      }}
                      style={{ width: 64 }}
                    />
                  </td>
                  <td>
                    <input
                      aria-label={`Channel ${s.channel} safe angle`}
                      type="number"
                      value={s.safe_angle}
                      onChange={(e) => {
                        const next = [...form.servos];
                        next[idx] = { ...s, safe_angle: Number(e.target.value) };
                        setForm({ ...form, servos: next });
                      }}
                      style={{ width: 64 }}
                    />
                  </td>
                  <td>
                    <input
                      aria-label={`Channel ${s.channel} cooldown ms`}
                      type="number"
                      value={s.cooldown_ms}
                      onChange={(e) => {
                        const next = [...form.servos];
                        next[idx] = { ...s, cooldown_ms: Number(e.target.value) };
                        setForm({ ...form, servos: next });
                      }}
                      style={{ width: 72 }}
                    />
                  </td>
                  <td>
                    <input
                      aria-label={`Channel ${s.channel} max queue size`}
                      type="number"
                      min={1}
                      max={256}
                      value={s.max_queue_size}
                      onChange={(e) => {
                        const next = [...form.servos];
                        next[idx] = { ...s, max_queue_size: Number(e.target.value) };
                        setForm({ ...form, servos: next });
                      }}
                      style={{ width: 62 }}
                    />
                  </td>
                  <td>
                    <select
                      aria-label={`Channel ${s.channel} queue policy`}
                      value={s.queue_policy}
                      onChange={(e) => {
                        const next = [...form.servos];
                        next[idx] = { ...s, queue_policy: e.target.value as QueuePolicy };
                        setForm({ ...form, servos: next });
                      }}
                    >
                      <option value="fifo">fifo</option>
                      <option value="drop_newest">drop_newest</option>
                      <option value="replace_pending">replace_pending</option>
                      <option value="coalesce">coalesce</option>
                    </select>
                  </td>
                  <td>
                    <input
                      aria-label={`Channel ${s.channel} estimated current mA`}
                      type="number"
                      min={50}
                      max={5000}
                      value={s.estimated_current_ma}
                      onChange={(e) => {
                        const next = [...form.servos];
                        next[idx] = { ...s, estimated_current_ma: Number(e.target.value) };
                        setForm({ ...form, servos: next });
                      }}
                      style={{ width: 70 }}
                    />
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      </fieldset>

      <fieldset style={{ marginBottom: 0 }}>
        <legend>Configuration Backups &amp; Restore ({backups.length})</legend>
        <div className="inline-actions" style={{ marginBottom: 8 }}>
          <input
            type="text"
            aria-label="Backup label"
            value={backupLabel}
            onChange={(e) => setBackupLabel(e.target.value)}
            placeholder="Backup label (e.g. Before live show)"
            style={{ minWidth: 240, padding: '5px 8px', border: '1px solid var(--border-strong)', borderRadius: 4 }}
          />
          <button type="button" className="btn btn--sm" onClick={handleCreateBackup}>
            Create Backup Snapshot
          </button>
          <span className="field-hint">
            Automatic backups are also saved before every settings save or JSON import.
          </span>
        </div>
        {backups.length > 0 ? (
          <div className="table-wrapper" style={{ maxBlockSize: 180 }} tabIndex={0} role="region" aria-label="Configuration backups">
            <table className="data-table">
              <thead>
                <tr>
                  <th scope="col">ID</th>
                  <th scope="col">Label</th>
                  <th scope="col">Saved At</th>
                  <th scope="col">Action</th>
                </tr>
              </thead>
              <tbody>
                {backups.slice(0, 8).map((b) => (
                  <tr key={b.id}>
                    <td className="mono">#{b.id}</td>
                    <td>{b.label}</td>
                    <td className="mono">{new Date(b.created_at * 1000).toLocaleString()}</td>
                    <td>
                      <button
                        type="button"
                        className="btn btn--sm"
                        onClick={() => handleRestore(b.id, b.label)}
                      >
                        <ArchiveRestore size={12} aria-hidden="true" />
                        Restore
                      </button>
                    </td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        ) : (
          <span className="field-hint">No backups stored yet.</span>
        )}
      </fieldset>
    </form>
  );
};
