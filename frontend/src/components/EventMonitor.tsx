import React, { useEffect, useState } from 'react';
import { RefreshCw, Search } from 'lucide-react';
import { api } from '../api/client';
import type { EventLogEntry } from '../types';

interface EventMonitorProps {
  liveEvents: EventLogEntry[];
}

export const EventMonitor: React.FC<EventMonitorProps> = ({ liveEvents }) => {
  const [search, setSearch] = useState('');
  const [eventType, setEventType] = useState('');
  const [status, setStatus] = useState('');
  const [channel, setChannel] = useState('');
  const [liveTail, setLiveTail] = useState(true);
  const [queriedEvents, setQueriedEvents] = useState<EventLogEntry[]>([]);
  const [loading, setLoading] = useState(false);

  const fetchFiltered = async () => {
    setLoading(true);
    try {
      const rows = await api.listEvents({
        limit: 200,
        event_type: eventType || undefined,
        status: status || undefined,
        channel: channel || undefined,
        search: search || undefined,
      });
      setQueriedEvents(rows);
    } finally {
      setLoading(false);
    }
  };

  useEffect(() => {
    if (!liveTail) {
      fetchFiltered();
    }
  }, [liveTail]);

  const displayed = liveTail
    ? liveEvents.filter((ev) => {
        if (eventType && ev.event_type !== eventType) return false;
        if (status && ev.command_status !== status) return false;
        if (channel && String(ev.target_channel ?? '') !== channel) return false;
        if (search.trim()) {
          const q = search.trim().toLowerCase();
          const hay = [
            ev.username,
            ev.gift_name,
            ev.matched_rule,
            ev.command_status,
            ev.detail,
            ev.event_type,
          ]
            .filter(Boolean)
            .join(' ')
            .toLowerCase();
          if (!hay.includes(q)) return false;
        }
        return true;
      })
    : queriedEvents;

  const statusTagClass = (st: string | null) => {
    if (!st) return 'tag';
    if (['queued', 'completed', 'acknowledged', 'dispatched', 'scheduled'].includes(st)) return 'tag tag--ok';
    if (['duplicate', 'streaking', 'unmatched', 'coalesced', 'replaced'].includes(st)) return 'tag tag--sim';
    if (['rejected', 'failed', 'expired', 'dropped', 'cancelled', 'execution_unknown'].includes(st)) return 'tag tag--err';
    return 'tag';
  };

  return (
    <section className="panel">
      <div className="panel-header">
        <div>
          <h2 className="panel-title">Event and command log</h2>
          <p className="panel-subtitle">
            Live trace from event ingestion through streak processing, rule matching, and final servo outcome
          </p>
        </div>
        <div className="inline-actions">
          <label htmlFor="ev-live-tail" className="checkbox-row">
            <input
              id="ev-live-tail"
              type="checkbox"
              checked={liveTail}
              onChange={(e) => setLiveTail(e.target.checked)}
            />
            <span>Live memory tail</span>
          </label>
          {!liveTail ? (
            <button type="button" className="btn btn--sm" onClick={fetchFiltered} disabled={loading}>
              <RefreshCw size={14} strokeWidth={1.5} aria-hidden="true" />
              Query SQLite
            </button>
          ) : null}
        </div>
      </div>

      <search>
        <form
          className="form-grid"
          style={{ marginBottom: 16 }}
          onSubmit={(e) => {
            e.preventDefault();
            if (!liveTail) fetchFiltered();
          }}
        >
          <div className="field">
            <label htmlFor="ev-search">Search</label>
            <input
              id="ev-search"
              name="search"
              type="search"
              value={search}
              onChange={(e) => setSearch(e.target.value)}
              placeholder="Search"
            />
          </div>
          <div className="field">
            <label htmlFor="ev-type-filter">Event type</label>
            <select
              id="ev-type-filter"
              value={eventType}
              onChange={(e) => setEventType(e.target.value)}
            >
              <option value="">All types</option>
              <option value="gift">gift</option>
              <option value="like">like</option>
              <option value="comment">comment</option>
              <option value="follow">follow</option>
              <option value="share">share</option>
              <option value="connect">connect</option>
              <option value="disconnect">disconnect</option>
              <option value="live_end">live_end</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="ev-status-filter">Outcome status</label>
            <select
              id="ev-status-filter"
              value={status}
              onChange={(e) => setStatus(e.target.value)}
            >
              <option value="">All statuses</option>
              <option value="completed">completed</option>
              <option value="acknowledged">acknowledged</option>
              <option value="queued">queued</option>
              <option value="coalesced">coalesced</option>
              <option value="replaced">replaced</option>
              <option value="streaking">streaking</option>
              <option value="duplicate">duplicate</option>
              <option value="dropped">dropped</option>
              <option value="unmatched">unmatched</option>
              <option value="rejected">rejected</option>
              <option value="expired">expired</option>
              <option value="cancelled">cancelled</option>
              <option value="failed">failed</option>
              <option value="execution_unknown">execution_unknown</option>
            </select>
          </div>
          <div className="field">
            <label htmlFor="ev-ch-filter">Target servo</label>
            <select
              id="ev-ch-filter"
              value={channel}
              onChange={(e) => setChannel(e.target.value)}
            >
              <option value="">All channels</option>
              {[1, 2, 3, 4, 5, 6, 7, 8].map((ch) => (
                <option key={ch} value={String(ch)}>
                  Channel {String(ch).padStart(2, '0')}
                </option>
              ))}
            </select>
          </div>
          {!liveTail ? (
            <div className="field" style={{ justifyContent: 'flex-end' }}>
              <button type="submit" className="btn btn--primary">
                <Search size={16} strokeWidth={1.5} aria-hidden="true" />
                Search history
              </button>
            </div>
          ) : null}
        </form>
      </search>

      <div className="table-wrapper" tabIndex={0} role="region" aria-labelledby="events-table-cap">
        <table className="data-table">
          <caption id="events-table-cap">
            {displayed.length} {liveTail ? 'live buffer' : 'persisted SQLite'} events
          </caption>
          <thead>
            <tr>
              <th scope="col">Time</th>
              <th scope="col">Source</th>
              <th scope="col">Type</th>
              <th scope="col">User</th>
              <th scope="col">Gift</th>
              <th scope="col" className="num-col">Qty</th>
              <th scope="col">Matched rule</th>
              <th scope="col">Channel</th>
              <th scope="col">Status</th>
              <th scope="col" className="num-col">Latency</th>
              <th scope="col">Detail</th>
            </tr>
          </thead>
          <tbody>
            {displayed.length === 0 ? (
              <tr>
                <td colSpan={11} className="empty-cell">
                  No events recorded yet — send a test interaction from Simulation Lab or connect a live stream
                </td>
              </tr>
            ) : (
              displayed.map((ev, idx) => (
                <tr key={`${ev.event_id}-${ev.command_id ?? idx}`}>
                  <td className="mono" style={{ color: 'var(--ink-secondary)' }}>
                    {new Date(ev.timestamp * 1000).toLocaleTimeString([], {
                      hour12: false,
                      hour: '2-digit',
                      minute: '2-digit',
                      second: '2-digit',
                    })}
                  </td>
                  <td>
                    <span className={`tag ${ev.source_mode === 'live' ? 'tag--live' : 'tag--sim'}`}>
                      {ev.source_mode === 'live' ? 'Live' : 'Sim'}
                    </span>
                  </td>
                  <td className="mono">{ev.event_type}</td>
                  <td>{ev.username || '—'}</td>
                  <td>{ev.gift_name || '—'}</td>
                  <td className="num-col">{ev.quantity}</td>
                  <td style={{ color: 'var(--ink-secondary)' }}>{ev.matched_rule || '—'}</td>
                  <td>
                    {ev.target_channel ? (
                      <span className="ch-keycap">{String(ev.target_channel).padStart(2, '0')}</span>
                    ) : (
                      <span style={{ color: 'var(--ink-muted)' }}>—</span>
                    )}
                  </td>
                  <td>
                    <span className={statusTagClass(ev.command_status)}>
                      {ev.command_status || '—'}
                    </span>
                  </td>
                  <td className="num-col">{ev.latency_ms.toFixed(2)} ms</td>
                  <td
                    style={{
                      maxWidth: 260,
                      overflow: 'hidden',
                      textOverflow: 'ellipsis',
                      whiteSpace: 'nowrap',
                      color: 'var(--ink-secondary)',
                    }}
                    title={ev.detail || undefined}
                  >
                    {ev.detail || '—'}
                  </td>
                </tr>
              ))
            )}
          </tbody>
        </table>
      </div>
    </section>
  );
};
