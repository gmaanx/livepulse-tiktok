import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  FlaskConical,
  ListFilter,
  Settings,
  Sliders,
  Workflow,
  X,
} from 'lucide-react';
import { api } from './api/client';
import { EventMonitor } from './components/EventMonitor';
import { OverviewPanel } from './components/OverviewPanel';
import { RuleManager } from './components/RuleManager';
import { ServoGrid } from './components/ServoGrid';
import { SettingsPanel } from './components/SettingsPanel';
import { SimulationLab } from './components/SimulationLab';
import { TopBar } from './components/TopBar';
import type { AppConfig, OverviewSnapshot } from './types';

type ViewId = 'overview' | 'servos' | 'rules' | 'events' | 'simulation' | 'settings';

const NAV_ITEMS: { id: ViewId; label: string; icon: React.ReactNode }[] = [
  { id: 'overview', label: 'Overview', icon: <Activity size={16} strokeWidth={1.5} aria-hidden="true" /> },
  { id: 'servos', label: '8-Servo Control', icon: <Sliders size={16} strokeWidth={1.5} aria-hidden="true" /> },
  { id: 'rules', label: 'Event Mapping', icon: <Workflow size={16} strokeWidth={1.5} aria-hidden="true" /> },
  { id: 'events', label: 'Event Monitor', icon: <ListFilter size={16} strokeWidth={1.5} aria-hidden="true" /> },
  { id: 'simulation', label: 'Simulation Lab', icon: <FlaskConical size={16} strokeWidth={1.5} aria-hidden="true" /> },
  { id: 'settings', label: 'Settings', icon: <Settings size={16} strokeWidth={1.5} aria-hidden="true" /> },
];

const formatTikTokState = (state?: string) => {
  switch (state) {
    case 'connected':
      return 'Connected';
    case 'connecting':
      return 'Connecting';
    case 'reconnecting':
      return 'Reconnecting';
    case 'offline':
      return 'Offline';
    case 'rate_limited':
      return 'Rate limited';
    case 'error':
      return 'Error';
    default:
      return 'Idle';
  }
};

export default function App() {
  const [view, setView] = useState<ViewId>('overview');
  const [sidebarOpen, setSidebarOpen] = useState(false);
  const [snapshot, setSnapshot] = useState<OverviewSnapshot | null>(null);
  const [config, setConfig] = useState<AppConfig | null>(null);
  const [wsConnected, setWsConnected] = useState(false);
  const [busyStop, setBusyStop] = useState(false);
  const [banner, setBanner] = useState<{ text: string; isError: boolean } | null>(null);

  const notify = useCallback((text: string, isError = false) => {
    setBanner({ text, isError });
  }, []);

  const loadConfig = useCallback(async () => {
    try {
      const cfg = await api.getConfig();
      setConfig(cfg);
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Could not load configuration', true);
    }
  }, [notify]);

  const loadSnapshot = useCallback(async () => {
    try {
      const snap = await api.getOverview();
      setSnapshot(snap);
    } catch {
      // Reflected in telemetry rail
    }
  }, []);

  const activeNav = NAV_ITEMS.find((item) => item.id === view) ?? NAV_ITEMS[0];

  useEffect(() => {
    document.title = `${activeNav.label} — LivePulse`;
  }, [activeNav.label]);

  useEffect(() => {
    loadConfig();
    loadSnapshot();
  }, [loadConfig, loadSnapshot]);

  // Persistent telemetry WebSocket with reconnect + fallback HTTP polling
  useEffect(() => {
    let ws: WebSocket | null = null;
    let closed = false;
    let reconnectTimer: number | undefined;

    const connect = () => {
      if (closed) return;
      const proto = window.location.protocol === 'https:' ? 'wss:' : 'ws:';
      const wsUrl = `${proto}//${window.location.host}/ws/telemetry`;
      ws = new WebSocket(wsUrl);
      ws.onopen = () => setWsConnected(true);
      ws.onmessage = (ev) => {
        try {
          const msg = JSON.parse(ev.data);
          if (msg.type === 'snapshot' && msg.data) {
            setSnapshot(msg.data as OverviewSnapshot);
          }
        } catch {
          // Ignore malformed telemetry frame
        }
      };
      ws.onclose = () => {
        setWsConnected(false);
        if (!closed) {
          reconnectTimer = window.setTimeout(connect, 1500);
        }
      };
      ws.onerror = () => {
        ws?.close();
      };
    };

    connect();
    const poll = window.setInterval(() => {
      if (!ws || ws.readyState !== WebSocket.OPEN) {
        loadSnapshot();
      }
    }, 2000);

    return () => {
      closed = true;
      window.clearTimeout(reconnectTimer);
      window.clearInterval(poll);
      ws?.close();
    };
  }, [loadSnapshot]);

  const handleEmergencyStop = async () => {
    setBusyStop(true);
    try {
      const res = await api.emergencyStop('Operator triggered emergency stop');
      notify(
        `Emergency stop active — cleared ${res.pending_commands_cleared} pending command(s)`,
        true
      );
      await loadSnapshot();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Emergency stop request failed', true);
    } finally {
      setBusyStop(false);
    }
  };

  const handleResetStop = async () => {
    setBusyStop(true);
    try {
      await api.resetEmergencyStop(true);
      notify('Emergency stop cleared and safe-position commands submitted');
      await loadSnapshot();
    } catch (err) {
      notify(err instanceof Error ? err.message : 'Reset failed', true);
    } finally {
      setBusyStop(false);
    }
  };

  const handleManualMove = async (channel: number, angle: number, durationMs: number) => {
    try {
      await api.manualMove(channel, {
        target_angle: angle,
        movement_duration_ms: durationMs,
      });
      notify(`Channel ${String(channel).padStart(2, '0')} moved to ${angle}° (${durationMs} ms)`);
    } catch (err) {
      notify(err instanceof Error ? err.message : `Channel ${channel} command rejected`, true);
    }
  };

  const mode = snapshot?.connections.mode ?? 'simulation';
  const tiktok = snapshot?.connections.tiktok;
  const device = snapshot?.connections.device;

  const isLiveActive =
    mode === 'live' &&
    ['connected', 'connecting', 'reconnecting'].includes(tiktok?.state ?? '');

  const tiktokToneClass =
    tiktok?.state === 'connected'
      ? 'rail-val--ok'
      : tiktok?.state === 'reconnecting' || tiktok?.state === 'connecting' || tiktok?.state === 'offline'
        ? 'rail-val--warn'
        : tiktok?.state === 'error' || tiktok?.state === 'rate_limited'
          ? 'rail-val--danger'
          : '';

  const deviceToneClass = device?.connected
    ? device.simulated
      ? 'rail-val--warn'
      : 'rail-val--ok'
    : 'rail-val--danger';

  const navCounts: Partial<Record<ViewId, number>> = {
    servos: snapshot?.servos.length ?? 8,
    rules: config?.rules.length,
    events: snapshot?.recent_events.length,
  };

  return (
    <div className="app-shell">
      <a href="#main-workspace" className="skip-link visually-hidden">
        Skip to main workspace
      </a>

      {sidebarOpen ? (
        <div
          className="sidebar-backdrop"
          aria-hidden="true"
          onClick={() => setSidebarOpen(false)}
        />
      ) : null}

      <aside className={`sidebar ${sidebarOpen ? 'sidebar--open' : ''}`} aria-label="Console navigation">
        <div className="sidebar-brand">
          <span className="brand-mark" aria-hidden="true">
            <svg width="14" height="14" viewBox="0 0 16 16" fill="none">
              <path
                d="M1.5 8.5H4.2L6.2 3.5L9.4 12.5L11.6 8.5H14.5"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinecap="round"
                strokeLinejoin="round"
              />
            </svg>
          </span>
          <span className="brand-wordmark">LivePulse</span>
        </div>

        <div className="sidebar-nav-wrap">
          <p className="sidebar-section-label">Console</p>
          <nav className="sidebar-nav" aria-label="Workspace views">
            {NAV_ITEMS.map((item) => {
              const count = navCounts[item.id];
              return (
                <button
                  key={item.id}
                  type="button"
                  className="nav-item"
                  aria-current={view === item.id ? 'page' : undefined}
                  onClick={() => {
                    setView(item.id);
                    setSidebarOpen(false);
                  }}
                >
                  <span className="nav-item-icon">{item.icon}</span>
                  <span>{item.label}</span>
                  {count !== undefined ? <span className="nav-item-count">{count}</span> : null}
                </button>
              );
            })}
          </nav>
        </div>

        <div className="sidebar-telemetry" aria-label="Live hardware status">
          <div className="rail-row">
            <span className="rail-key">Mode</span>
            <span className={`rail-val ${mode === 'live' ? 'rail-val--ok' : 'rail-val--warn'}`}>
              <span
                className={`live-dot ${mode === 'live' ? 'live-dot--active' : ''}`}
                aria-hidden="true"
              />
              {mode === 'live' ? 'Live' : 'Simulation'}
            </span>
          </div>

          <div className="rail-row">
            <span className="rail-key">TikTok</span>
            <span className={`rail-val ${tiktokToneClass}`} title={tiktok?.username ? `@${tiktok.username}` : undefined}>
              {formatTikTokState(tiktok?.state)}
            </span>
          </div>

          <div className="rail-row">
            <span className="rail-key">Device</span>
            <span className={`rail-val ${deviceToneClass}`}>
              {device?.connected
                ? `${device.simulated ? 'Virtual' : 'Hardware'} · ${device.protocol.toUpperCase()}`
                : 'Offline'}
            </span>
          </div>

          <div className="rail-row">
            <span className="rail-key">Link RTT</span>
            <span className="rail-val">
              {device?.heartbeat_latency_ms != null ? `${device.heartbeat_latency_ms.toFixed(1)} ms` : '—'}
            </span>
          </div>

          <div className="rail-row">
            <span className="rail-key">Telemetry</span>
            <span className={`rail-val ${wsConnected ? 'rail-val--ok' : 'rail-val--danger'}`}>
              <span
                className={`live-dot ${wsConnected ? 'live-dot--active' : ''}`}
                aria-hidden="true"
              />
              {wsConnected ? 'Streaming' : 'Reconnecting'}
            </span>
          </div>
        </div>
      </aside>

      <div className="workspace-col">
        <TopBar
          pageTitle={activeNav.label}
          snapshot={snapshot}
          onEmergencyStop={handleEmergencyStop}
          onResetStop={handleResetStop}
          onToggleSidebar={() => setSidebarOpen((open) => !open)}
          busyStop={busyStop}
        />

        <main id="main-workspace" className="main-content">
          {banner ? (
            <div
              role={banner.isError ? 'alert' : 'status'}
              aria-live={banner.isError ? 'assertive' : 'polite'}
              className={`feedback-banner ${
                banner.isError ? 'feedback-banner--err' : 'feedback-banner--ok'
              }`}
            >
              <span>{banner.text}</span>
              <button
                type="button"
                className="btn btn--ghost btn--sm btn--icon"
                onClick={() => setBanner(null)}
                aria-label="Dismiss notification"
              >
                <X size={14} strokeWidth={1.5} aria-hidden="true" />
              </button>
            </div>
          ) : null}

          {!snapshot ? (
            <div className="panel">
              <p style={{ margin: 0, color: 'var(--ink-secondary)' }}>
                Connecting to LivePulse backend at <code>/api/overview</code>
              </p>
            </div>
          ) : (
            <>
              {view === 'overview' ? (
                <OverviewPanel
                  snapshot={snapshot}
                  onConnectTikTok={async (u) => {
                    try {
                      await api.connectTikTok(u);
                      notify(`Connecting to TikTok LIVE @${u}`);
                      await loadSnapshot();
                    } catch (err) {
                      notify(err instanceof Error ? err.message : 'Connect failed', true);
                    }
                  }}
                  onDisconnectTikTok={async () => {
                    await api.disconnectTikTok();
                    notify('Disconnected from TikTok LIVE and returned to simulation mode');
                    await loadSnapshot();
                  }}
                  onHeartbeat={async () => {
                    await api.deviceHeartbeat();
                    await loadSnapshot();
                    notify('Microcontroller heartbeat refreshed');
                  }}
                />
              ) : null}

              {view === 'servos' ? (
                <ServoGrid
                  servos={snapshot.servos}
                  emergencyStopped={snapshot.safety.emergency_stopped}
                  onManualMove={handleManualMove}
                />
              ) : null}

              {view === 'rules' && config ? (
                <RuleManager
                  config={config}
                  onReloadConfig={loadConfig}
                  onNotify={notify}
                />
              ) : null}

              {view === 'events' ? <EventMonitor liveEvents={snapshot.recent_events} /> : null}

              {view === 'simulation' ? (
                <SimulationLab isLiveActive={Boolean(isLiveActive)} onNotify={notify} />
              ) : null}

              {view === 'settings' && config ? (
                <SettingsPanel
                  config={config}
                  onSaved={(updated) => setConfig(updated)}
                  onNotify={notify}
                />
              ) : null}
            </>
          )}
        </main>
      </div>
    </div>
  );
}
