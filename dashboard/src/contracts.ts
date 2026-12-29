export type State = 'starting' | 'recording' | 'stopping' | 'stopped' | 'error';
export interface Common {
  schema_version: 1; collector: string; session_id: string; state: State;
  started_at: string; updated_at: string; bytes_finalized: number; error_count: number;
  last_error: { timestamp: string; message: string } | null; simulated?: boolean;
}
export interface Audio extends Common {
  document_id?: string | null; page_id?: string | null; integrated?: boolean;
  device?: string; sample_rate_hz?: number; channels?: number; bits_per_sample?: number;
  elapsed_seconds?: number; samples_acquired?: number; bytes_acquired?: number;
  samples_finalized?: number; segments_finalized?: number; current_segment?: number | null;
  last_segment?: number | null; peak_dbfs?: number | null; overflows?: number;
  lost_samples?: number; device_errors?: number;
}
export interface Camera extends Common {
  capture_mode?: 'continuous' | 'triggered'; armed?: boolean;
  document_workflow?: boolean; documents_started?: number; current_document?: string | null; current_page?: string | null;
  current_document_number?: number; current_page_number?: number; pages_capture_requested?: number;
  pre_trigger_seconds?: number; post_trigger_seconds?: number;
  captures_requested?: number; captures_complete?: number; captures_incomplete?: number; captures_pending?: number;
  frames_selected?: number; burst_buffer_bytes?: number; burst_buffer_peak_bytes?: number; burst_buffer_limit_bytes?: number;
  buffer_overruns?: number;
  live_preview?: boolean; preview_only?: boolean; preview_timestamp?: string | null;
  preview_fps?: number; preview_frames?: number; focus_pixel_source?: string;
  archive_format?: 'PNG' | 'JPEG'; lossless?: boolean; pixel_format?: string;
  bits_per_channel?: number; preview_format?: 'JPEG';
  preview_sequence?: number | null;
  focus_score?: number | null; focus_sequence?: number | null;
  focus_timestamp?: string | null; focus_method?: string;
  focus_roi?: { x: number; y: number; width: number; height: number } | null;
  width?: number; height?: number; configured_fps?: number; observed_fps?: number;
  frames_acquired?: number; frames_finalized?: number; frames_dropped?: number;
  cadence_missed?: number; queue_depth?: number; latest_sequence?: number | null;
  latest_image?: string | null; last_acquisition_time?: string | null;
}
export interface Gpio extends Common {
  labels?: string[]; source?: string;
  buttons?: boolean[]; initial_states?: boolean[]; press_counts?: number[];
  release_counts?: number[]; event_count?: number; last_transition_time?: string | null;
  most_recent_event?: { sequence: number; timestamp: string; button: number; event: 'pressed' | 'released' } | null;
  chip?: string; offsets?: number[];
}
export interface Session extends Common {
  box_id?: string; free_bytes?: number; min_free_bytes?: number; warn_free_bytes?: number;
  low_space?: boolean; ended_at?: string; outcome?: string;
  process_exits?: Record<string, number | null>;
  process_ids?: Record<string, number>;
  collector_error_counts?: Record<string, number>;
  simulation?: Record<string, boolean>;
  enabled_collectors?: Array<'audio' | 'camera' | 'gpio' | 'keyboard'>;
}
export interface Streams { audio: Audio; camera: Camera; gpio: Gpio; keyboard: Gpio; session: Session }

// Validate the fields used to establish health. Malformed JSON is unavailable,
// never an implicitly healthy recorder. Optional metrics tolerate startup.
export function validCommon(value: unknown, name: string): value is Common {
  if (!value || typeof value !== 'object') return false;
  const v = value as Partial<Common>;
  const fields = value as Record<string, unknown>;
  for (const key of ['focus_score', 'focus_sequence']) {
    if (fields[key] !== undefined && fields[key] !== null && (typeof fields[key] !== 'number' || !Number.isFinite(fields[key]) || fields[key] < 0)) return false;
  }
  if (fields.focus_timestamp !== undefined && fields.focus_timestamp !== null && (typeof fields.focus_timestamp !== 'string' || !Number.isFinite(Date.parse(fields.focus_timestamp)))) return false;
  if (fields.focus_roi !== undefined && fields.focus_roi !== null) {
    const roi = fields.focus_roi as Record<string, unknown>;
    if (typeof roi !== 'object' || !['x', 'y', 'width', 'height'].every(key => typeof roi[key] === 'number' && Number.isFinite(roi[key]) && (roi[key] as number) >= 0)) return false;
  }
  if (fields.enabled_collectors !== undefined && (!Array.isArray(fields.enabled_collectors) || !fields.enabled_collectors.every((v: unknown) => typeof v === 'string' && ['audio', 'camera', 'gpio', 'keyboard'].includes(v)))) return false;
  if (fields.last_error !== null && fields.last_error !== undefined) {
    if (typeof fields.last_error !== 'object' || typeof (fields.last_error as Record<string, unknown>).message !== 'string') return false;
  }
  for (const key of ['buttons', 'initial_states']) {
    if (fields[key] !== undefined && (!Array.isArray(fields[key]) || (name === 'keyboard' ? fields[key].length < 1 : fields[key].length !== 4) || !fields[key].every((v: unknown) => typeof v === 'boolean'))) return false;
  }
  for (const key of ['press_counts', 'release_counts']) {
    if (fields[key] !== undefined && (!Array.isArray(fields[key]) || (name === 'keyboard' ? fields[key].length < 1 : fields[key].length !== 4) || !fields[key].every((v: unknown) => typeof v === 'number' && Number.isFinite(v) && v >= 0))) return false;
  }
  for (const key of ['bytes_finalized', 'error_count', 'sample_rate_hz', 'channels', 'bits_per_sample', 'elapsed_seconds', 'samples_acquired', 'bytes_acquired', 'samples_finalized', 'segments_finalized', 'current_segment', 'last_segment', 'peak_dbfs', 'overflows', 'lost_samples', 'device_errors', 'width', 'height', 'configured_fps', 'observed_fps', 'frames_acquired', 'frames_finalized', 'frames_dropped', 'cadence_missed', 'queue_depth', 'latest_sequence', 'event_count', 'free_bytes', 'min_free_bytes', 'warn_free_bytes']) {
    if (fields[key] !== undefined && fields[key] !== null && (typeof fields[key] !== 'number' || !Number.isFinite(fields[key]))) return false;
  }
  for (const key of ['device', 'box_id', 'latest_image', 'last_acquisition_time', 'ended_at', 'outcome', 'archive_format', 'pixel_format', 'preview_format']) {
    if (fields[key] !== undefined && fields[key] !== null && typeof fields[key] !== 'string') return false;
  }
  return v.schema_version === 1 && v.collector === name && typeof v.session_id === 'string'
    && typeof v.started_at === 'string' && Number.isFinite(Date.parse(v.started_at))
    && typeof v.updated_at === 'string' && Number.isFinite(Date.parse(v.updated_at))
    && ['starting','recording','stopping','stopped','error'].includes(v.state ?? '')
    && typeof v.error_count === 'number' && Number.isFinite(v.error_count);
}
