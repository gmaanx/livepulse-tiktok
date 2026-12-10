export type EventType =
  | 'gift'
  | 'like'
  | 'comment'
  | 'follow'
  | 'share'
  | 'connect'
  | 'disconnect'
  | 'live_end';

export type SourceMode = 'live' | 'simulation';
export type StreakPolicy = 'on_complete' | 'on_increment' | 'on_threshold';
export type QueuePolicy = 'fifo' | 'drop_newest' | 'replace_pending' | 'coalesce';
export type FeedbackLevel =
  | 'unknown'
  | 'requested_only'
  | 'controller_acknowledged'
  | 'simulated_acknowledged'
  | 'physically_verified';

export interface LatencySummary {
  count: number;
  p50_ms: number;
  p95_ms: number;
  p99_ms: number;
  avg_ms: number;
  max_ms: number;
}

export interface ChannelSnapshot {
  channel: number;
  label: string;
  requested_angle: number | null;
  acknowledged_angle: number | null;
  physically_verified_angle: number | null;
  feedback_level: FeedbackLevel;
  simulated_device: boolean;
  current_command_id: string | null;
  current_command_status: string | null;
  queue_depth: number;
  max_queue_size: number;
  queue_policy: QueuePolicy;
  cooldown_remaining_ms: number;
  in_cooldown: boolean;
  last_command_timestamp: number | null;
  connection_status: string;
  error_state: string | null;
  min_angle: number;
  max_angle: number;
  safe_angle: number;
  commands_dispatched: number;
  commands_acknowledged: number;
  commands_failed: number;
  commands_execution_unknown?: number;
  commands_dropped: number;
  commands_replaced?: number;
  commands_coalesced?: number;
  commands_cancelled?: number;
}

export interface EventLogEntry {
  id?: number;
  event_id: string;
  timestamp: number;
  source_mode: SourceMode;
  event_type: EventType;
  username: string;
  gift_id: string | null;
  gift_name: string | null;
  quantity: number;
  matched_rule: string | null;
  target_channel: number | null;
  command_id: string | null;
  command_status: string | null;
  latency_ms: number;
  detail: string;
}

export interface TikTokStatus {
  provider: string;
  mode: SourceMode;
  unofficial_api: boolean;
  state: string;
  username: string;
  room_id: string | null;
  connected_at: number | null;
  last_event_at: number | null;
  reconnect_attempt: number;
  next_retry_in_s: number | null;
  last_error: string | null;
  last_error_code: string | null;
  connector_version: string;
  disclosure: string;
}

export interface DeviceCapabilities {
  supports_ack: boolean;
  supports_heartbeat: boolean;
  supports_idempotency: boolean;
  supports_emergency_stop: boolean;
  supports_physical_feedback: boolean;
  channels: number;
  firmware_version: string;
  simulated: boolean;
}

export interface DeviceStatus {
  connected: boolean;
  simulated: boolean;
  device_id: string;
  protocol: 'http' | 'websocket' | 'mqtt';
  firmware_version: string;
  emergency_stopped: boolean;
  uptime_seconds: number;
  last_heartbeat_at: number | null;
  heartbeat_latency_ms: number | null;
  capabilities: DeviceCapabilities;
  error: string | null;
}

export interface SafetyStatus {
  emergency_stopped: boolean;
  emergency_stop_reason: string | null;
  emergency_stop_at: number | null;
  active_moving_channels: number[];
  max_simultaneous_moving_servos: number;
  power_budget_enabled: boolean;
  active_power_ma: number;
  max_power_budget_ma: number;
  allow_stale_replay_on_reconnect: boolean;
}

export interface DiagnosticsCheck {
  id: string;
  status: 'ok' | 'warn' | 'error';
  title: string;
  detail: string;
}

export interface DiagnosticsReport {
  overall: 'ok' | 'warn' | 'error';
  timestamp: number;
  checks: DiagnosticsCheck[];
  device: DeviceStatus;
  command_reconciliation: CommandReconciliation;
}

export interface ConfigBackupItem {
  id: number;
  label: string;
  created_at: number;
}

export interface CommandReconciliation {
  created: number;
  terminal_total: number;
  active_total: number;
  accounted: number;
  unaccounted: number;
  reconciled: boolean;
  breakdown: {
    acknowledged: number;
    rejected_safety: number;
    dropped_queue: number;
    replaced: number;
    coalesced: number;
    expired: number;
    failed: number;
    cancelled: number;
    execution_unknown: number;
    in_flight: number;
    queued: number;
    scheduled_delayed: number;
  };
}

export interface OverviewSnapshot {
  timestamp: number;
  connections: {
    mode: SourceMode;
    tiktok: TikTokStatus;
    device: DeviceStatus;
  };
  safety: SafetyStatus;
  metrics: {
    uptime_seconds: number;
    counters: {
      events_received: number;
      events_deduplicated: number;
      events_matched: number;
      events_unmatched?: number;
      events_dropped: number;
      commands_created: number;
      commands_dispatched: number;
      commands_acknowledged: number;
      commands_failed: number;
      commands_rejected: number;
      commands_rejected_safety?: number;
      commands_dropped_queue?: number;
      commands_replaced?: number;
      commands_coalesced?: number;
      commands_cancelled?: number;
      commands_execution_unknown?: number;
      commands_in_flight?: number;
      commands_expired: number;
      duplicate_acks_ignored?: number;
      current_queue_depth: number;
      peak_queue_depth: number;
    };
    command_reconciliation?: CommandReconciliation;
    latencies: {
      normalization: LatencySummary;
      rule_evaluation: LatencySummary;
      queue_wait: LatencySummary;
      command_dispatch: LatencySummary;
      acknowledgement: LatencySummary;
      end_to_end_software: LatencySummary;
    };
    resources: {
      cpu_percent: number;
      memory_rss_mb: number;
    };
  };
  servos: ChannelSnapshot[];
  active_streaks: number;
  recent_events: EventLogEntry[];
  storage: {
    pending_writes: number;
    dropped_writes: number;
    db_errors: number;
    memory_events: number;
    db_size_bytes?: number;
  };
  dashboard_clients: number;
  config_notice: string;
}

export interface ServoActionSpec {
  channel: number;
  target_angle: number;
  movement_duration_ms: number;
  hold_duration_ms: number;
  return_angle: number | null;
  delay_ms: number;
}

export interface Rule {
  id: string;
  name: string;
  description: string;
  is_example: boolean;
  enabled: boolean;
  event_type: EventType;
  gift_id: string | null;
  gift_name: string | null;
  comment_contains: string | null;
  quantity_threshold: number;
  streak_policy: StreakPolicy;
  target_channel: number;
  target_angle: number;
  movement_duration_ms: number;
  hold_duration_ms: number;
  return_angle: number | null;
  actions: ServoActionSpec[];
  cooldown_ms: number;
  priority: number;
}

export interface ServoChannelConfig {
  channel: number;
  label: string;
  min_angle: number;
  max_angle: number;
  safe_angle: number;
  cooldown_ms: number;
  max_queue_size: number;
  queue_policy: QueuePolicy;
  estimated_current_ma: number;
}

export interface AppConfig {
  config_notice: string;
  tiktok: {
    username: string;
    auto_connect: boolean;
    reconnect_base_delay_s: number;
    reconnect_max_delay_s: number;
    reconnect_max_attempts: number;
    sign_api_key: string;
    fetch_room_info_timeout_s: number;
  };
  transport: {
    protocol: 'http' | 'websocket' | 'mqtt';
    host: string;
    port: number;
    auth_token: string;
    timeout_ms: number;
    heartbeat_interval_ms: number;
    device_supports_idempotency: boolean;
    max_retries: number;
    retry_backoff_ms: number;
    mqtt_host: string;
    mqtt_port: number;
    mqtt_username: string;
    mqtt_password: string;
    mqtt_topic_prefix: string;
    mqtt_qos: number;
  };
  safety: {
    global_min_angle: number;
    global_max_angle: number;
    min_movement_duration_ms: number;
    max_movement_duration_ms: number;
    max_commands_per_second_per_servo: number;
    max_commands_per_second_global: number;
    default_cooldown_ms: number;
    command_ttl_ms: number;
    max_simultaneous_moving_servos: number;
    power_budget_enabled: boolean;
    max_power_budget_ma: number;
    move_to_safe_on_reset: boolean;
    clear_queues_on_disconnect: boolean;
    allow_stale_replay_on_reconnect: boolean;
  };
  streak: {
    expiration_seconds: number;
    dedup_ttl_seconds: number;
    dedup_max_entries: number;
    default_policy: StreakPolicy;
    flush_on_disconnect: boolean;
  };
  servos: ServoChannelConfig[];
  rules: Rule[];
}
