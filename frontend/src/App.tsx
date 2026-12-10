import React, { useCallback, useEffect, useState } from 'react';
import {
  Activity,
  FlaskConical,
  ListFilter,
  Settings,
  Sliders,
  Workflow,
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
  { id: 'overview', label: 'Overview', icon: <Activity size={14} aria-hidden="true" /> },
  { id: 'servos', label: '8-Servo Control', icon: <Sliders size={14} aria-hidden="true" /> },
  { id: 'rules', label: 'Event Mapping', icon: <Workflow size={14} aria-hidden="true" /> },
  { id: 'events', label: 'Event Monitor', icon: <ListFilter size={14} aria-hidden="true" /> },
  { id: 'simulation', label: 'Simulation Lab', icon: <FlaskConical size={14} aria-hidden="true" /> },
  { id: 'settings', label: 'Settings', icon: <Settings size={14} aria-hidden="true" /> },
];

export default function App() {
  const [view, setView] = useState<ViewId>('overview');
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
      // Handled via wsConnected banner
    }
  }, []);

  useEffect(() => {
    const active = NAV_ITEMS.find((item) => item.id === view);
    document.title = `${active?.label ?? 'Dashboard'} | LivePulse`;
  }, [view]);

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
      const res = await api.emergencyStop('Operator clicked EMERGENCY STOP');
      notify(
        `EMERGENCY STOP activated. Cleared ${res.pending_commands_cleared} pending command(s).`,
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
      notify('Emergency stop cleared; safe-position commands submitted.');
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
      notify(`Channel ${channel} test command sent (${angle}°, ${durationMs}ms).`);
    } catch (err) {
      notify(err instanceof Error ? err.message : `Channel ${channel} move rejected`, true);
    }
  };

  const isLiveActive =
    snapshot?.connections.mode === 'live' &&
    ['connected', 'connecting', 'reconnecting'].includes(
      snapshot.connections.tiktok.state
    );

  return (
    <div className="app-shell">
      <a href="#main-workspace" className="skip-link visually-hidden">
        Skip to main workspace
      </a>

      <TopBar
        snapshot={snapshot}
        wsConnected={wsConnected}
        onEmergencyStop={handleEmergencyStop}
        onResetStop={handleResetStop}
        busyStop={busyStop}
      />

      <nav className="nav-bar" aria-label="Workspace views">
        {NAV_ITEMS.map((item) => (
          <button
            key={item.id}
            type="button"
            className="nav-tab"
            aria-current={view === item.id ? 'page' : undefined}
            onClick={() => setView(item.id)}
          >
            {item.icon}
            <span>{item.label}</span>
          </button>
        ))}
      </nav>

      <main id="main-workspace" className="main-content">
        <h1 className="visually-hidden">LivePulse Real-Time TikTok LIVE to 8-Servo Control Console</h1>

        {banner ? (
          <div
            role={banner.isError ? 'alert' : 'status'}
            aria-live={banner.isError ? 'assertive' : 'polite'}
            className={`feedback-banner ${
              banner.isError ? 'feedback-banner--err' : 'feedback-banner--ok'
            }`}
            style={{ display: 'flex', justifyContent: 'space-between', alignItems: 'center' }}
          >
            <span>{banner.text}</span>
            <button
              type="button"
              className="btn btn--sm"
              onClick={() => setBanner(null)}
              aria-label="Dismiss notification"
            >
              Dismiss
            </button>
          </div>
        ) : null}

        {!snapshot ? (
          <div className="panel">
            <p style={{ margin: 0 }}>
              Connecting to LivePulse backend API at <code>/api/overview</code>...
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
                    notify(`Connecting to TikTok LIVE @${u}...`);
                    await loadSnapshot();
                  } catch (err) {
                    notify(err instanceof Error ? err.message : 'Connect failed', true);
                  }
                }}
                onDisconnectTikTok={async () => {
                  await api.disconnectTikTok();
                  notify('Disconnected from TikTok LIVE and returned to Simulation Mode.');
                  await loadSnapshot();
                }}
                onHeartbeat={async () => {
                  await api.deviceHeartbeat();
                  await loadSnapshot();
                  notify('Microcontroller heartbeat requested.');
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
  );
}
