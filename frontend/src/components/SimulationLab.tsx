import React, { useState } from 'react';
import {
  Copy,
  FlaskConical,
  Gift,
  Heart,
  Layers,
  MessageSquare,
  Share2,
  UserPlus,
  WifiOff,
  Zap,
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
      onNotify(`[SIM] ${label}`);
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
          <strong>Live Mode Active:</strong> Simulation injection is locked while connected to a live
          TikTok stream to preserve strict separation between real and simulated events.
        </div>
      ) : (
        <div className="feedback-banner feedback-banner--warn">
          <strong>Simulation Laboratory:</strong> All events generated below traverse the real backend
          pipeline and real local network transport to the microcontroller, and are tagged{' '}
          <code>SIM</code>.
        </div>
      )}

      <div className="two-col">
        <section className="panel">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">
                <FlaskConical size={15} aria-hidden="true" />
                Event &amp; Gift Streak Generators
              </h2>
              <p className="panel-subtitle">
                Exercise single gifts, cumulative gift streaks, duplicates, out-of-order packets, and all interaction types.
              </p>
            </div>
          </div>

          <fieldset>
            <legend>Gift &amp; Cumulative Streak Simulator</legend>
            <div className="form-grid" style={{ marginBottom: 10 }}>
              <div className="field">
                <label htmlFor="sim-gift">Gift Preset</label>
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
                <label htmlFor="sim-streak-n">Cumulative Streak Total</label>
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
                <label htmlFor="sim-streak-int">Packet Interval (ms)</label>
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

            <div className="inline-actions" style={{ marginBottom: 10 }}>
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
                  run(`Sent single gift: ${gift.gift_name}`, () =>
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
                <Gift size={14} aria-hidden="true" />
                Single Gift
              </button>

              <button
                type="button"
                className="btn btn--primary"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run(`Emitted ${streakTotal}x ${gift.gift_name} streak`, () =>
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
                <Layers size={14} aria-hidden="true" />
                Run Gift Streak ({streakTotal}x)
              </button>

              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run('Sent 3x duplicate gift copies (only 1 should process)', () =>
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
                <Copy size={14} aria-hidden="true" />
                3x Duplicate Gift
              </button>
            </div>
          </fieldset>

          <fieldset>
            <legend>Likes, Comments, Follows, Shares</legend>
            <div className="form-grid" style={{ marginBottom: 10 }}>
              <div className="field">
                <label htmlFor="sim-likes">Like Batch Count</label>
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
                <label htmlFor="sim-comment">Comment Text</label>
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
                  run(`Sent ${likeCount} likes`, () =>
                    api.simEvent({ event_type: 'like', username: 'sim_liker', like_count: likeCount })
                  )
                }
              >
                <Heart size={14} aria-hidden="true" />
                Send Likes ({likeCount})
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run(`Sent comment "${commentText}"`, () =>
                    api.simEvent({
                      event_type: 'comment',
                      username: 'sim_chatter',
                      comment_text: commentText,
                    })
                  )
                }
              >
                <MessageSquare size={14} aria-hidden="true" />
                Send Comment
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run('Sent follow event', () =>
                    api.simEvent({ event_type: 'follow', username: 'sim_follower' })
                  )
                }
              >
                <UserPlus size={14} aria-hidden="true" />
                Follow
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run('Sent share event', () =>
                    api.simEvent({ event_type: 'share', username: 'sim_sharer' })
                  )
                }
              >
                <Share2 size={14} aria-hidden="true" />
                Share
              </button>
            </div>
          </fieldset>
        </section>

        <section className="panel">
          <div className="panel-header">
            <div>
              <h2 className="panel-title">
                <Zap size={15} aria-hidden="true" />
                Concurrency, Bursts &amp; Network Fault Injection
              </h2>
              <p className="panel-subtitle">
                Stress bounded queues and inject real network faults into the standalone Virtual Microcontroller.
              </p>
            </div>
          </div>

          <fieldset>
            <legend>Simultaneous &amp; Burst Load Tests</legend>
            <div className="form-grid" style={{ marginBottom: 10 }}>
              <div className="field">
                <label htmlFor="sim-burst-n">Burst Event Count</label>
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
                <label htmlFor="sim-burst-type">Burst Type</label>
                <select
                  id="sim-burst-type"
                  value={burstType}
                  onChange={(e) => setBurstType(e.target.value)}
                >
                  <option value="gift">Mixed Gifts</option>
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
                  run('Fired 8 simultaneous multi-channel events', () => api.simSimultaneous())
                }
              >
                Simultaneous All-Channel Burst
              </button>
              <button
                type="button"
                className="btn"
                disabled={busy || isLiveActive}
                onClick={() =>
                  run(`Fired ${burstCount}-event burst`, () =>
                    api.simBurst({ count: burstCount, event_type: burstType, duplicate_ratio: 0.1 })
                  )
                }
              >
                Fire Burst ({burstCount})
              </button>
            </div>
          </fieldset>

          <fieldset>
            <legend>Virtual Microcontroller Network Faults</legend>
            <div className="form-grid" style={{ marginBottom: 10 }}>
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
                <label htmlFor="fault-loss">Packet Loss (%)</label>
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
                <label htmlFor="fault-err">Device Error Rate (%)</label>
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
                  run('Simulated MCU network disconnect', () =>
                    api.simMcuFaults({ disconnect: true })
                  )
                }
              >
                <WifiOff size={13} aria-hidden="true" />
                Disconnect MCU
              </button>
              <button
                type="button"
                className="btn btn--sm"
                disabled={busy}
                onClick={() =>
                  run(`Applied ${ackDelayMs}ms ACK delay`, () =>
                    api.simMcuFaults({ ack_delay_ms: ackDelayMs })
                  )
                }
              >
                Inject ACK Delay
              </button>
              <button
                type="button"
                className="btn btn--sm"
                disabled={busy}
                onClick={() =>
                  run(`Applied ${packetLossPct}% packet loss & ${errorRatePct}% device errors`, () =>
                    api.simMcuFaults({
                      packet_loss_rate: packetLossPct / 100,
                      error_rate: errorRatePct / 100,
                    })
                  )
                }
              >
                Inject Loss / Errors
              </button>
              <button
                type="button"
                className="btn btn--ok btn--sm"
                disabled={busy}
                onClick={() =>
                  run('Recovered Virtual MCU (all faults cleared)', () =>
                    api.simMcuFaults({ reset_all: true })
                  )
                }
              >
                Recover Virtual MCU
              </button>
            </div>
          </fieldset>
        </section>
      </div>
    </div>
  );
};
