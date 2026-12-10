import React, { useState } from 'react';
import {
  Copy,
  Gift,
  Heart,
  Layers,
  MessageSquare,
  Share2,
  UserPlus,
  WifiOff,
} from 'lucide-react';
import { api } from '../api/client';

interface SimulationLabProps {
  isLiveActive: boolean;
  onNotify: (msg: string, isError?: boolean) => void;
}

const GIFT_PRESETS = [
  { gift_id: '5655', gift_name: 'Rose', diamond_count: 1, streakable: true },
  { gift_id: '5487', gift_name: 'Finger Heart', diamond_count: 5, streakable: true },
  { gift_id: '5827', gift_name: 'Ice Cream Cone', diamond_count: 1, streakable: true },
  { gift_id: '7032', gift_name: 'Galaxy', diamond_count: 1000, streakable: false },
];

export const SimulationLab: React.FC<SimulationLabProps> = ({ isLiveActive, onNotify }) => {
  const [selectedGiftIdx, setSelectedGiftIdx] = useState(0);
  const [streakTotal, setStreakTotal] = useState(5);
  const [streakInterval, setStreakInterval] = useState(120);
  const [streakDup, setStreakDup] = useState(true);
  const [streakOoo, setStreakOoo] = useState(true);
  const [streakInterrupt, setStreakInterrupt] = useState(false);

  const [likeCount, setLikeCount] = useState(25);
  const [commentText, setCommentText] = useState('Let us go !pulse');
  const [burstCount, setBurstCount] = useState(50);
  const [burstType, setBurstType] = useState('gift');

  const [ackDelayMs, setAckDelayMs] = useState(350);
  const [packetLossPct, setPacketLossPct] = useState(30);
  const [errorRatePct, setErrorRatePct] = useState(25);
  const [busy, setBusy] = useState(false);

  const run = async (label: string, fn: () => Promise<unknown>) => {
    setBusy(true);
    try {
      await fn();
      onNotify(`Simulation — ${label}`);
    } catch (err) {
      onNotify(err instanceof Error ? err.message : `${label} failed`, true);
    } finally {
      setBusy(false);
    }
  };

  const gift = GIFT_PRESETS[selectedGiftIdx];

  return (
    <div>
      {isLiveActive ? (
        <div className="feedback-banner feedback-banner--err">
          <span>
            <strong style={{ fontWeight: 500 }}>Live mode active:</strong> simulation controls are locked
            while connected to TikTok LIVE to keep live and simulated traffic strictly separated.
          </span>
        </div>
      ) : (
        <div className="feedback-banner feedback-banner--warn">
          <span>
            <strong style={{ fontWeight: 500 }}>Simulation mode:</strong> generated events pass through
            the real backend pipeline and local network transport, tagged <code>Sim</code>.
          </span>
        </div>
      )}

      <div className="two-col">
        <section className="panel">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">Event and gift streak generators</h2>
              <p className="panel-subtitle">
                Test single gifts, cumulative gift streaks, duplicates, out-of-order packets, and viewer interactions
              </p>
            </div>
          </div>

          <fieldset>
            <legend>Gift and cumulative streak simulator</legend>
            <div className="form-grid" style={{ marginBottom: 12 }}>
              <div className="field">
                <label htmlFor="sim-gift">Gift preset</label>
                <select
                  id="sim-gift"
                  value={selectedGiftIdx}
                  onChange={(e) => setSelectedGiftIdx(Number(e.target.value))}
                >
                  {GIFT_PRESETS.map((g, i) => (
                    <option key={g.gift_id} value={i}>
                      {g.gift_name} (#{g.gift_id}, {g.streakable ? 'streakable' : 'single'})
                    </option>
                  ))}
                </select>
              </div>
              <div className="field">
                <label htmlFor="sim-streak-n">Cumulative streak total</label>
                <input
                  id="sim-streak-n"
                  type="number"
                  min={1}
                  max={100}
                  value={streakTotal}
                  onChange={(e) => setStreakTotal(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label htmlFor="sim-streak-int">Packet interval (ms)</label>
                <input
                  id="sim-streak-int"
                  type="number"
                  min={0}
                  max={2000}
                  value={streakInterval}
                  onChange={(e) => setStreakInterval(Number(e.target.value))}
                />
              </div>
            </div>

            <div className="inline-actions" style={{ marginBottom: 12, gap: 16 }}>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={streakDup}
                  onChange={(e) => setStreakDup(e.target.checked)}
                />
                <span>Inject duplicate packet</span>
              </label>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={streakOoo}
                  onChange={(e) => setStreakOoo(e.target.checked)}
                />
                <span>Inject out-of-order packet</span>
              </label>
              <label className="checkbox-row">
                <input
                  type="checkbox"
                  checked={streakInterrupt}
                  onChange={(e) => setStreakInterrupt(e.target.checked)}
                />
                <span>Interrupt (omit repeat_end)</span>
              </label>
            </div>

            <div className="inline-actions">
              <button
                type="button"
                className="btn btn--primary"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run(`sent single gift (${gift.gift_name})`, () =>
                    api.simEvent({
                      event_type: 'gift',
                      username: 'sim_viewer',
                      gift_id: gift.gift_id,
                      gift_name: gift.gift_name,
                      diamond_count: gift.diamond_count,
                      repeat_count: 1,
                      streakable: gift.streakable,
                      repeat_end: true,
                    })
                  )
                }
              >
                <Gift size={16} strokeWidth={1.5} aria-hidden="true" />
                Single gift
              </button>

              <button
                type="button"
                className="btn btn--primary"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run(`emitted ${streakTotal}x ${gift.gift_name} streak`, () =>
                    api.simStreak({
                      username: 'sim_streaker',
                      gift_id: gift.gift_id,
                      gift_name: gift.gift_name,
                      diamond_count: gift.diamond_count,
                      total_repeats: streakTotal,
                      interval_ms: streakInterval,
                      include_duplicate: streakDup,
                      include_out_of_order: streakOoo,
                      interrupt_without_end: streakInterrupt,
                    })
                  )
                }
              >
                <Layers size={16} strokeWidth={1.5} aria-hidden="true" />
                Run gift streak ({streakTotal}x)
              </button>

              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run('sent 3 duplicate copies (1 should process)', () =>
                    api.simDuplicate(
                      {
                        event_type: 'gift',
                        username: 'dup_tester',
                        gift_id: gift.gift_id,
                        gift_name: gift.gift_name,
                        repeat_count: 1,
                        streakable: false,
                        repeat_end: true,
                        dedup_key: `manual-dup-${Date.now()}`,
                      },
                      3
                    )
                  )
                }
              >
                <Copy size={16} strokeWidth={1.5} aria-hidden="true" />
                3x duplicate gift
              </button>
            </div>
          </fieldset>

          <fieldset style={{ marginBottom: 0 }}>
            <legend>Likes, comments, follows, and shares</legend>
            <div className="form-grid" style={{ marginBottom: 12 }}>
              <div className="field">
                <label htmlFor="sim-likes">Like batch count</label>
                <input
                  id="sim-likes"
                  type="number"
                  min={1}
                  max={500}
                  value={likeCount}
                  onChange={(e) => setLikeCount(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label htmlFor="sim-comment">Comment text</label>
                <input
                  id="sim-comment"
                  type="text"
                  value={commentText}
                  onChange={(e) => setCommentText(e.target.value)}
                />
              </div>
            </div>
            <div className="inline-actions">
              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run(`sent ${likeCount} likes`, () =>
                    api.simEvent({ event_type: 'like', username: 'sim_liker', like_count: likeCount })
                  )
                }
              >
                <Heart size={16} strokeWidth={1.5} aria-hidden="true" />
                Send likes ({likeCount})
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run(`sent comment "${commentText}"`, () =>
                    api.simEvent({
                      event_type: 'comment',
                      username: 'sim_chatter',
                      comment_text: commentText,
                    })
                  )
                }
              >
                <MessageSquare size={16} strokeWidth={1.5} aria-hidden="true" />
                Send comment
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run('sent follow event', () =>
                    api.simEvent({ event_type: 'follow', username: 'sim_follower' })
                  )
                }
              >
                <UserPlus size={16} strokeWidth={1.5} aria-hidden="true" />
                Follow
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run('sent share event', () =>
                    api.simEvent({ event_type: 'share', username: 'sim_sharer' })
                  )
                }
              >
                <Share2 size={16} strokeWidth={1.5} aria-hidden="true" />
                Share
              </button>
            </div>
          </fieldset>
        </section>

        <section className="panel">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">Bursts and network fault injection</h2>
              <p className="panel-subtitle">
                Stress bounded channel queues and test failure recovery against the Virtual MCU
              </p>
            </div>
          </div>

          <fieldset>
            <legend>Simultaneous and burst load tests</legend>
            <div className="form-grid" style={{ marginBottom: 12 }}>
              <div className="field">
                <label htmlFor="sim-burst-n">Burst event count</label>
                <input
                  id="sim-burst-n"
                  type="number"
                  min={5}
                  max={2000}
                  value={burstCount}
                  onChange={(e) => setBurstCount(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label htmlFor="sim-burst-type">Burst type</label>
                <select
                  id="sim-burst-type"
                  value={burstType}
                  onChange={(e) => setBurstType(e.target.value)}
                >
                  <option value="gift">Mixed gifts</option>
                  <option value="like">Likes</option>
                  <option value="comment">Comments</option>
                  <option value="follow">Follows</option>
                  <option value="share">Shares</option>
                </select>
              </div>
            </div>
            <div className="inline-actions">
              <button
                type="button"
                className="btn btn--primary"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run('fired 8 simultaneous channel events', () => api.simSimultaneous())
                }
              >
                Simultaneous 8-channel burst
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run(`fired ${burstCount}-event burst`, () =>
                    api.simBurst({ count: burstCount, event_type: burstType, duplicate_ratio: 0.1 })
                  )
                }
              >
                Fire burst ({burstCount})
              </button>
            </div>
          </fieldset>

          <fieldset style={{ marginBottom: 0 }}>
            <legend>Virtual Microcontroller network faults</legend>
            <div className="form-grid" style={{ marginBottom: 12 }}>
              <div className="field">
                <label htmlFor="fault-delay">Delayed ACK (ms)</label>
                <input
                  id="fault-delay"
                  type="number"
                  min={0}
                  max={10000}
                  value={ackDelayMs}
                  onChange={(e) => setAckDelayMs(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label htmlFor="fault-loss">Packet loss (%)</label>
                <input
                  id="fault-loss"
                  type="number"
                  min={0}
                  max={100}
                  value={packetLossPct}
                  onChange={(e) => setPacketLossPct(Number(e.target.value))}
                />
              </div>
              <div className="field">
                <label htmlFor="fault-err">Device error rate (%)</label>
                <input
                  id="fault-err"
                  type="number"
                  min={0}
                  max={100}
                  value={errorRatePct}
                  onChange={(e) => setErrorRatePct(Number(e.target.value))}
                />
              </div>
            </div>
            <div className="inline-actions">
              <button
                type="button"
                className="btn btn--danger btn--sm"
                disabled={busy}
                onClick={() =>
                  run('simulated MCU disconnect', () =>
                    api.simMcuFaults({ disconnect: true })
                  )
                }
              >
                <WifiOff size={14} strokeWidth={1.5} aria-hidden="true" />
                Disconnect MCU
              </button>
              <button
                type="button"
                className="btn btn--sm"
                disabled={busy}
                onClick={() =>
                  run(`applied ${ackDelayMs} ms ACK delay`, () =>
                    api.simMcuFaults({ ack_delay_ms: ackDelayMs })
                  )
                }
              >
                Apply ACK delay
              </button>
              <button
                type="button"
                className="btn btn--sm"
                disabled={busy}
                onClick={() =>
                  run(`applied ${packetLossPct}% loss and ${errorRatePct}% device errors`, () =>
                    api.simMcuFaults({
                      packet_loss_rate: packetLossPct / 100,
                      error_rate: errorRatePct / 100,
                    })
                  )
                }
              >
                Apply loss and errors
              </button>
              <button
                type="button"
                className="btn btn--ok btn--sm"
                disabled={busy}
                onClick={() =>
                  run('recovered Virtual MCU', () =>
                    api.simMcuFaults({ reset_all: true })
                  )
                }
              >
                Recover MCU
              </button>
            </div>
          </fieldset>
        </section>
      </div>
    </div>
  );
};
