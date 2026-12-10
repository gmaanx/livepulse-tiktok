import React, { useRef, useState } from 'react';
import {
  CheckCircle2,
  Download,
  FlaskConical,
  Plus,
  Trash2,
  Upload,
} from 'lucide-react';
import { api } from '../api/client';
import type { AppConfig, EventType, Rule, ServoActionSpec, StreakPolicy } from '../types';

interface RuleManagerProps {
  config: AppConfig;
  onReloadConfig: () => Promise<void>;
  onNotify: (msg: string, isError?: boolean) => void;
}

const emptyRule = (): Rule => ({
  id: `rule-${Date.now().toString(36)}`,
  name: 'New servo mapping',
  description: '',
  is_example: false,
  enabled: true,
  event_type: 'gift',
  gift_id: null,
  gift_name: 'Rose',
  comment_contains: null,
  quantity_threshold: 1,
  streak_policy: 'on_complete',
  target_channel: 1,
  target_angle: 135,
  movement_duration_ms: 400,
  hold_duration_ms: 500,
  return_angle: 90,
  actions: [],
  cooldown_ms: 500,
  priority: 100,
});

export const RuleManager: React.FC<RuleManagerProps> = ({
  config,
  onReloadConfig,
  onNotify,
}) => {
  const [draft, setDraft] = useState<Rule>(emptyRule());
  const [editingId, setEditingId] = useState<string | null>(null);
  const [validationResult, setValidationResult] = useState<{
    valid: boolean;
    errors: string[];
    warnings: string[];
  } | null>(null);
  const [testOutput, setTestOutput] = useState<string | null>(null);
  const [saving, setSaving] = useState(false);
  const fileInputRef = useRef<HTMLInputElement>(null);

  const hasExamples = config.rules.some((r) => r.is_example);

  const startEdit = (rule: Rule) => {
    setDraft(structuredClone(rule));
    setEditingId(rule.id);
    setValidationResult(null);
    setTestOutput(null);
  };

  const resetForm = () => {
    setDraft(emptyRule());
    setEditingId(null);
    setValidationResult(null);
    setTestOutput(null);
  };

  const handleValidate = async () => {
    try {
      const res = await api.validateRule(draft);
      setValidationResult(res);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Validation failed', true);
    }
  };

  const handleDryRunTest = async () => {
    try {
      const sample: Record<string, unknown> = {
        event_type: draft.event_type,
        username: 'dry_run_tester',
      };
      if (draft.event_type === 'gift') {
        sample.gift_id = draft.gift_id || '5655';
        sample.gift_name = draft.gift_name || 'Rose';
        sample.repeat_count = draft.quantity_threshold;
        sample.streakable = true;
        sample.repeat_end = true;
      } else if (draft.event_type === 'like') {
        sample.like_count = draft.quantity_threshold;
      } else if (draft.event_type === 'comment') {
        sample.comment_text = draft.comment_contains || '!pulse test';
      }
      const res = await api.testRule(draft, sample);
      setValidationResult(res.validation);
      setTestOutput(
        res.matched
          ? `Matched — ${res.actions.length} servo action(s) planned in ${res.evaluation_latency_ms} ms`
          : `Not matched (${JSON.stringify(res.skipped_reasons)})`
      );
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Dry-run test failed', true);
    }
  };

  const handleSave = async (e: React.FormEvent) => {
    e.preventDefault();
    setSaving(true);
    try {
      await api.saveRule(draft);
      await onReloadConfig();
      onNotify(`Saved rule "${draft.name}" and hot-reloaded`);
      resetForm();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed saving rule', true);
    } finally {
      setSaving(false);
    }
  };

  const handleToggle = async (id: string) => {
    try {
      await api.toggleRule(id);
      await onReloadConfig();
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed toggling rule', true);
    }
  };

  const handleDelete = async (id: string, name: string) => {
    try {
      await api.deleteRule(id);
      await onReloadConfig();
      if (editingId === id) resetForm();
      onNotify(`Deleted rule "${name}"`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Failed deleting rule', true);
    }
  };

  const addMultiAction = () => {
    const next: ServoActionSpec = {
      channel: Math.min(8, (draft.actions.length % 8) + 1),
      target_angle: 135,
      movement_duration_ms: 400,
      hold_duration_ms: 400,
      return_angle: 90,
      delay_ms: draft.actions.length * 150,
    };
    setDraft({ ...draft, actions: [...draft.actions, next] });
  };

  const handleExport = () => {
    const blob = new Blob([JSON.stringify(config, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    a.download = 'livepulse-config.json';
    a.click();
    URL.revokeObjectURL(url);
  };

  const handleImportFile = async (e: React.ChangeEvent<HTMLInputElement>) => {
    const file = e.target.files?.[0];
    if (!file) return;
    try {
      const parsed = JSON.parse(await file.text());
      await api.importConfig(parsed);
      await onReloadConfig();
      onNotify(`Imported configuration from ${file.name}`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : 'Invalid JSON configuration file', true);
    } finally {
      if (fileInputRef.current) fileInputRef.current.value = '';
    }
  };

  return (
    <div>
      {hasExamples ? (
        <div className="feedback-banner feedback-banner--warn">
          <span>
            <strong style={{ fontWeight: 500 }}>Example templates active:</strong> rules tagged{' '}
            <code>Example</code> are demonstration mappings, not confirmed show rules. Edit or remove
            them before going live.
          </span>
        </div>
      ) : null}

      <section className="panel">
        <div className="panel-header">
          <div>
            <h2 className="panel-title">Event-to-servo rules ({config.rules.length})</h2>
            <p className="panel-subtitle">
              Validated against hardware safety limits and hot-reloaded without restarting
            </p>
          </div>
          <div className="inline-actions">
            <button type="button" className="btn btn--sm" onClick={handleExport}>
              <Download size={14} strokeWidth={1.5} aria-hidden="true" />
              Export JSON
            </button>
            <button
              type="button"
              className="btn btn--sm"
              onClick={() => fileInputRef.current?.click()}
            >
              <Upload size={14} strokeWidth={1.5} aria-hidden="true" />
              Import JSON
            </button>
            <input
              ref={fileInputRef}
              type="file"
              accept="application/json,.json"
              className="visually-hidden"
              aria-label="Import configuration JSON file"
              onChange={handleImportFile}
            />
            <button type="button" className="btn btn--primary btn--sm" onClick={resetForm}>
              <Plus size={14} strokeWidth={1.5} aria-hidden="true" />
              New rule
            </button>
          </div>
        </div>

        <div className="table-wrapper" tabIndex={0} role="region" aria-labelledby="rules-cap">
          <table className="data-table">
            <caption id="rules-cap" className="visually-hidden">
              Event to servo automation rules
            </caption>
            <thead>
              <tr>
                <th scope="col">On</th>
                <th scope="col">Rule name</th>
                <th scope="col">Event and match</th>
                <th scope="col">Policy and qty</th>
                <th scope="col">Servo action</th>
                <th scope="col" className="num-col">Cooldown</th>
                <th scope="col" className="num-col">Priority</th>
                <th scope="col">Actions</th>
              </tr>
            </thead>
            <tbody>
              {config.rules.length === 0 ? (
                <tr>
                  <td colSpan={8} className="empty-cell">
                    No rules configured yet — create a mapping below or import a JSON preset
                  </td>
                </tr>
              ) : (
                config.rules.map((r) => (
                  <tr key={r.id}>
                    <td>
                      <input
                        type="checkbox"
                        checked={r.enabled}
                        onChange={() => handleToggle(r.id)}
                        aria-label={`Enable rule ${r.name}`}
                      />
                    </td>
                    <td>
                      <div className="rule-name-cell">
                        <span>{r.name}</span>
                        {r.is_example ? <span className="tag tag--sim">Example</span> : null}
                      </div>
                    </td>
                    <td className="mono" style={{ color: 'var(--ink-secondary)' }}>
                      {r.event_type}
                      {r.gift_name || r.gift_id
                        ? ` (${r.gift_name ?? ''}${r.gift_id ? ` #${r.gift_id}` : ''})`
                        : ''}
                      {r.comment_contains ? ` ~"${r.comment_contains}"` : ''}
                    </td>
                    <td className="mono" style={{ color: 'var(--ink-secondary)' }}>
                      {r.streak_policy} · ≥{r.quantity_threshold}
                    </td>
                    <td>
                      <div className="servo-action-list">
                        {r.actions.length > 0 ? (
                          r.actions.map((a, idx) => (
                            <span key={idx} className="servo-action-chip">
                              <span className="ch-keycap">{String(a.channel).padStart(2, '0')}</span>
                              <span className="mono" style={{ fontSize: 12 }}>
                                {a.target_angle}°
                              </span>
                            </span>
                          ))
                        ) : (
                          <span className="servo-action-chip">
                            <span className="ch-keycap">{String(r.target_channel).padStart(2, '0')}</span>
                            <span className="mono" style={{ fontSize: 12 }}>
                              {r.target_angle}° · {r.movement_duration_ms} ms
                            </span>
                          </span>
                        )}
                      </div>
                    </td>
                    <td className="num-col" style={{ whiteSpace: 'nowrap' }}>{r.cooldown_ms} ms</td>
                    <td className="num-col">{r.priority}</td>
                    <td>
                      <div className="table-actions-cell">
                        <button
                          type="button"
                          className="btn btn--sm"
                          onClick={() => startEdit(r)}
                          aria-label={`Edit rule ${r.name}`}
                        >
                          Edit
                        </button>
                        <button
                          type="button"
                          className="btn btn--sm btn--icon btn--ghost"
                          onClick={() => handleDelete(r.id, r.name)}
                          aria-label={`Delete rule ${r.name}`}
                        >
                          <Trash2 size={14} strokeWidth={1.5} aria-hidden="true" />
                        </button>
                      </div>
                    </td>
                  </tr>
                ))
              )}
            </tbody>
          </table>
        </div>
      </section>

      <section className="panel" style={{ marginTop: 16 }}>
        <div className="panel-header">
          <div>
            <h2 className="panel-title">
              {editingId ? `Edit rule: ${draft.name}` : 'Create automation rule'}
            </h2>
            <p className="panel-subtitle">
              Validate against channel safety bounds and run a dry-run check before saving
            </p>
          </div>
        </div>

        {validationResult ? (
          <div
            className={`feedback-banner ${
              validationResult.valid ? 'feedback-banner--ok' : 'feedback-banner--err'
            }`}
          >
            <div>
              <strong style={{ fontWeight: 500 }}>
                {validationResult.valid ? 'Rule valid' : 'Validation failed'}
              </strong>
              {validationResult.errors.length > 0 ? (
                <ul style={{ margin: '4px 0 0 16px', padding: 0 }}>
                  {validationResult.errors.map((err, i) => (
                    <li key={i}>{err}</li>
                  ))}
                </ul>
              ) : null}
              {validationResult.warnings.length > 0 ? (
                <div style={{ marginTop: 4, color: 'var(--warn)' }}>
                  Warnings: {validationResult.warnings.join(' · ')}
                </div>
              ) : null}
            </div>
          </div>
        ) : null}

        {testOutput ? (
          <div className="feedback-banner feedback-banner--ok">
            <span>
              <strong style={{ fontWeight: 500 }}>Dry-run result:</strong> {testOutput}
            </span>
          </div>
        ) : null}

        <form onSubmit={handleSave}>
          <div className="form-grid">
            <div className="field">
              <label htmlFor="r-name">Rule name</label>
              <input
                id="r-name"
                type="text"
                required
                value={draft.name}
                onChange={(e) => setDraft({ ...draft, name: e.target.value })}
              />
            </div>

            <div className="field">
              <label htmlFor="r-event">Event type</label>
              <select
                id="r-event"
                value={draft.event_type}
                onChange={(e) => setDraft({ ...draft, event_type: e.target.value as EventType })}
              >
                <option value="gift">gift</option>
                <option value="like">like</option>
                <option value="comment">comment</option>
                <option value="follow">follow</option>
                <option value="share">share</option>
              </select>
            </div>

            {draft.event_type === 'gift' ? (
              <>
                <div className="field">
                  <label htmlFor="r-gift-id">Gift ID (optional)</label>
                  <input
                    id="r-gift-id"
                    type="text"
                    value={draft.gift_id ?? ''}
                    onChange={(e) => setDraft({ ...draft, gift_id: e.target.value || null })}
                    placeholder="5655"
                  />
                </div>
                <div className="field">
                  <label htmlFor="r-gift-name">Gift name (optional)</label>
                  <input
                    id="r-gift-name"
                    type="text"
                    value={draft.gift_name ?? ''}
                    onChange={(e) => setDraft({ ...draft, gift_name: e.target.value || null })}
                    placeholder="Rose"
                  />
                </div>
                <div className="field">
                  <label htmlFor="r-policy">Gift streak policy</label>
                  <select
                    id="r-policy"
                    value={draft.streak_policy}
                    onChange={(e) =>
                      setDraft({ ...draft, streak_policy: e.target.value as StreakPolicy })
                    }
                  >
                    <option value="on_complete">Once per completed streak</option>
                    <option value="on_increment">On each confirmed increment</option>
                    <option value="on_threshold">When threshold is reached</option>
                  </select>
                </div>
              </>
            ) : null}

            {draft.event_type === 'comment' ? (
              <div className="field">
                <label htmlFor="r-comment-match">Comment contains (optional)</label>
                <input
                  id="r-comment-match"
                  type="text"
                  value={draft.comment_contains ?? ''}
                  onChange={(e) =>
                    setDraft({ ...draft, comment_contains: e.target.value || null })
                  }
                  placeholder="!pulse"
                />
              </div>
            ) : null}

            <div className="field">
              <label htmlFor="r-qty">Quantity threshold</label>
              <input
                id="r-qty"
                type="number"
                min={1}
                value={draft.quantity_threshold}
                onChange={(e) =>
                  setDraft({ ...draft, quantity_threshold: Math.max(1, Number(e.target.value)) })
                }
              />
            </div>

            <div className="field">
              <label htmlFor="r-ch">Target channel (1–8)</label>
              <select
                id="r-ch"
                value={draft.target_channel}
                onChange={(e) => setDraft({ ...draft, target_channel: Number(e.target.value) })}
              >
                {[1, 2, 3, 4, 5, 6, 7, 8].map((ch) => (
                  <option key={ch} value={ch}>
                    Channel {String(ch).padStart(2, '0')}
                  </option>
                ))}
              </select>
            </div>

            <div className="field">
              <label htmlFor="r-angle">Target angle (°)</label>
              <input
                id="r-angle"
                type="number"
                min={0}
                max={180}
                value={draft.target_angle}
                onChange={(e) => setDraft({ ...draft, target_angle: Number(e.target.value) })}
              />
            </div>

            <div className="field">
              <label htmlFor="r-dur">Movement duration (ms)</label>
              <input
                id="r-dur"
                type="number"
                min={50}
                max={30000}
                value={draft.movement_duration_ms}
                onChange={(e) =>
                  setDraft({ ...draft, movement_duration_ms: Number(e.target.value) })
                }
              />
            </div>

            <div className="field">
              <label htmlFor="r-hold">Hold duration (ms)</label>
              <input
                id="r-hold"
                type="number"
                min={0}
                max={60000}
                value={draft.hold_duration_ms}
                onChange={(e) => setDraft({ ...draft, hold_duration_ms: Number(e.target.value) })}
              />
            </div>

            <div className="field">
              <label htmlFor="r-ret">Return angle (blank for none)</label>
              <input
                id="r-ret"
                type="number"
                min={0}
                max={180}
                value={draft.return_angle ?? ''}
                onChange={(e) =>
                  setDraft({
                    ...draft,
                    return_angle: e.target.value === '' ? null : Number(e.target.value),
                  })
                }
              />
            </div>

            <div className="field">
              <label htmlFor="r-cd">Cooldown (ms)</label>
              <input
                id="r-cd"
                type="number"
                min={0}
                value={draft.cooldown_ms}
                onChange={(e) => setDraft({ ...draft, cooldown_ms: Number(e.target.value) })}
              />
            </div>

            <div className="field">
              <label htmlFor="r-prio">Priority (higher runs first)</label>
              <input
                id="r-prio"
                type="number"
                min={0}
                max={10000}
                value={draft.priority}
                onChange={(e) => setDraft({ ...draft, priority: Number(e.target.value) })}
              />
            </div>

            <div className="field">
              <label htmlFor="r-enabled">State</label>
              <label htmlFor="r-enabled" className="checkbox-row">
                <input
                  id="r-enabled"
                  type="checkbox"
                  checked={draft.enabled}
                  onChange={(e) => setDraft({ ...draft, enabled: e.target.checked })}
                />
                <span>Rule enabled</span>
              </label>
            </div>
          </div>

          <fieldset style={{ marginTop: 16 }}>
            <legend>Optional multi-servo actions ({draft.actions.length})</legend>
            <div className="inline-actions" style={{ marginBottom: draft.actions.length > 0 ? 12 : 0 }}>
              <span className="field-hint">
                Leave empty for the single-servo action above, or add staggered steps across multiple channels
              </span>
              <button type="button" className="btn btn--sm" onClick={addMultiAction}>
                <Plus size={14} strokeWidth={1.5} aria-hidden="true" />
                Add servo step
              </button>
            </div>
            {draft.actions.map((act, idx) => (
              <div key={idx} className="form-grid" style={{ marginBottom: 8 }}>
                <div className="field">
                  <label htmlFor={`act-ch-${idx}`}>Channel</label>
                  <input
                    id={`act-ch-${idx}`}
                    type="number"
                    min={1}
                    max={8}
                    value={act.channel}
                    onChange={(e) => {
                      const next = [...draft.actions];
                      next[idx] = { ...act, channel: Number(e.target.value) };
                      setDraft({ ...draft, actions: next });
                    }}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`act-ang-${idx}`}>Target angle (°)</label>
                  <input
                    id={`act-ang-${idx}`}
                    type="number"
                    min={0}
                    max={180}
                    value={act.target_angle}
                    onChange={(e) => {
                      const next = [...draft.actions];
                      next[idx] = { ...act, target_angle: Number(e.target.value) };
                      setDraft({ ...draft, actions: next });
                    }}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`act-dur-${idx}`}>Duration (ms)</label>
                  <input
                    id={`act-dur-${idx}`}
                    type="number"
                    min={50}
                    max={30000}
                    value={act.movement_duration_ms}
                    onChange={(e) => {
                      const next = [...draft.actions];
                      next[idx] = { ...act, movement_duration_ms: Number(e.target.value) };
                      setDraft({ ...draft, actions: next });
                    }}
                  />
                </div>
                <div className="field">
                  <label htmlFor={`act-del-${idx}`}>Stagger delay (ms)</label>
                  <input
                    id={`act-del-${idx}`}
                    type="number"
                    min={0}
                    max={10000}
                    value={act.delay_ms}
                    onChange={(e) => {
                      const next = [...draft.actions];
                      next[idx] = { ...act, delay_ms: Number(e.target.value) };
                      setDraft({ ...draft, actions: next });
                    }}
                  />
                </div>
                <div className="field" style={{ justifyContent: 'flex-end' }}>
                  <button
                    type="button"
                    className="btn btn--sm"
                    onClick={() =>
                      setDraft({
                        ...draft,
                        actions: draft.actions.filter((_, i) => i !== idx),
                      })
                    }
                  >
                    Remove
                  </button>
                </div>
              </div>
            ))}
          </fieldset>

          <div className="inline-actions">
            <button type="button" className="btn" onClick={handleValidate}>
              <CheckCircle2 size={16} strokeWidth={1.5} aria-hidden="true" />
              Validate rule
            </button>
            <button type="button" className="btn" onClick={handleDryRunTest}>
              <FlaskConical size={16} strokeWidth={1.5} aria-hidden="true" />
              Dry-run test
            </button>
            <button type="submit" className="btn btn--primary" disabled={saving}>
              {editingId ? 'Save changes' : 'Add rule'}
            </button>
            {editingId ? (
              <button type="button" className="btn btn--ghost" onClick={resetForm}>
                Cancel edit
              </button>
            ) : null}
          </div>
        </form>
      </section>
    </div>
  );
};
