import React, { useEffect, useRef, useState } from 'react';
import { createRoot } from 'react-dom/client';
import { Common, Streams, validCommon } from './contracts';
import './style.css';
import { Results } from './Results';

type Name = keyof Streams;
type Snapshot<T> = { value: T | null; failed: boolean };
const interval = 250;
const staleMs = Math.max(1000, Number(new URLSearchParams(location.search).get('stale_ms')) || 3000);

function useStatus<K extends Name>(name: K, enabled = true): Snapshot<Streams[K]> {
  const [snapshot, set] = useState<Snapshot<Streams[K]>>({ value: null, failed: false });
  useEffect(() => {
    if (!enabled) { set({ value: null, failed: false }); return; }
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let controller: AbortController | null = null;
    async function poll() {
      controller = new AbortController();
      const requestController = controller;
      const timeout = setTimeout(() => requestController.abort(), 2000);
      try {
        const response = await fetch(`status/${name}.json?t=${Date.now()}`, { cache: 'no-store', signal: requestController.signal });
        if (!response.ok) throw new Error('Status unavailable');
        const value: unknown = await response.json();
        if (!validCommon(value, name)) throw new Error('Invalid status contract');
        if (active) set({ value: value as Streams[K], failed: false });
      } catch {
        if (active) set(old => ({ ...old, failed: true }));
      } finally {
        clearTimeout(timeout);
        if (active) timer = setTimeout(poll, interval);
      }
    }
    void poll();
    return () => { active = false; clearTimeout(timer); controller?.abort(); };
  }, [name, enabled]);
  return snapshot;
}

function usePreview(session: string | undefined, sequence: number | null | undefined, live = false) {
  const [url, setUrl] = useState<string | null>(null);
  const [failed, setFailed] = useState(false);
  const current = useRef<string | null>(null);
  const wanted = useRef('');
  wanted.current = `${session}:${sequence}`;
  useEffect(() => {
    let active = true;
    let timer: ReturnType<typeof setTimeout>;
    let controller: AbortController | null = null;
    let shown = '';
    if (live && session) {
      setUrl(`live.mjpg?session=${encodeURIComponent(session)}`);
      setFailed(false);
      return () => { active = false; };
    }
    async function poll() {
      const key = wanted.current;
      if (key === shown) { timer = setTimeout(poll, interval); return; }
      controller = new AbortController();
      const requestController = controller;
      const timeout = setTimeout(() => requestController.abort(), 4000);
      try {
        const response = await fetch(`latest.jpg?t=${Date.now()}`, { cache: 'no-store', signal: requestController.signal });
        if (!response.ok) throw new Error('No complete preview');
        const blob = await response.blob();
        // Decode before replacing the last good image.
        const bitmap = await createImageBitmap(blob);
        bitmap.close();
        // Serialized downloads cannot overtake each other. A newer requested
        // sequence may arrive while downloading; still show this complete image
        // to avoid starvation on slow links, unless the session changed.
        if (active && key.split(':')[0] === wanted.current.split(':')[0]) {
          const next = URL.createObjectURL(blob);
          const old = current.current;
          current.current = next; setUrl(next); setFailed(false); shown = key;
          if (old) URL.revokeObjectURL(old);
        }
      } catch { if (active) setFailed(true); }
      finally { clearTimeout(timeout); if (active) timer = setTimeout(poll, interval); }
    }
    void poll();
    return () => { active = false; clearTimeout(timer); controller?.abort(); if (current.current) URL.revokeObjectURL(current.current); };
  }, [live, session]);
  return { url, failed };
}

const num = (v: number | undefined | null) => typeof v === 'number' && Number.isFinite(v) ? v.toLocaleString(undefined, { maximumFractionDigits: 1 }) : '—';
const gb = (v: number | undefined) => v === undefined ? '—' : `${(v / 1e9).toFixed(1)} GB`;
const duration = (seconds: number) => {
  if (!Number.isFinite(seconds)) return '—';
  const total = Math.max(0, Math.floor(seconds));
  return [Math.floor(total / 3600), Math.floor(total / 60) % 60, total % 60].map(v => String(v).padStart(2, '0')).join(':');
};
function health(snapshot: Snapshot<Common>, now: number) {
  const v = snapshot.value;
  if (!v) return 'unavailable';
  if (snapshot.failed) return 'unavailable';
  if (v.state === 'error') return 'error';
  if (v.state === 'stopped') return v.error_count > 0 ? 'error' : 'stopped';
  const allowedAge = v.state === 'starting' ? Math.max(staleMs, 15000) : staleMs;
  if (now - Date.parse(v.updated_at) > allowedAge || Date.parse(v.updated_at) - now > allowedAge) return 'stale';
  if (v.error_count > 0) return 'error';
  return v.state;
}
function Badge({ label }: { label: string }) { return <span className={`badge ${label}`}>{label}</span>; }
function Metric({ label, value }: { label: string; value: React.ReactNode }) { return <div className="metric"><span>{label}</span><strong>{value}</strong></div>; }

function App() {
  const session = useStatus('session');
  const [view, setView] = useState(location.hash === '#results' ? 'results' : 'live');
  const gpioEnabled = session.value ? (session.value.enabled_collectors?.includes('gpio') ?? true) : false;
  const keyboardEnabled = session.value?.enabled_collectors?.includes('keyboard') ?? false;
  const keyboard = useStatus('keyboard', keyboardEnabled);
  const audio = useStatus('audio'), camera = useStatus('camera'), gpio = useStatus('gpio', gpioEnabled);
  const a = audio.value, c = camera.value, g = keyboardEnabled ? keyboard.value : gpio.value, s = session.value;
  const [clock, setClock] = useState(Date.now());
  const [flashes, setFlashes] = useState<number[]>([0,0,0,0]);
  const prior = useRef<{ session: string; counts: number[] } | null>(null);
  const live = !!c?.live_preview && c.state !== 'stopped' && c.state !== 'error';
  const preview = usePreview(c?.session_id, c?.preview_sequence ?? c?.latest_sequence, live);
  const [focusPeak, setFocusPeak] = useState<{ session: string; score: number } | null>(null);
  useEffect(() => {
    if (c?.focus_score == null) return;
    const score = c.focus_score, session = c.session_id;
    setFocusPeak(old => ({ session, score: old?.session === session ? Math.max(old.score, score) : score }));
  }, [c?.session_id, c?.focus_sequence, c?.focus_score]);
  const focusAge = c?.focus_timestamp ? Math.max(0, (clock - Date.parse(c.focus_timestamp)) / 1000) : null;
  const focusDelayed = focusAge !== null && focusAge > Math.max(5, 3 / (c?.configured_fps || 1));
  useEffect(() => { const t = setInterval(() => setClock(Date.now()), 100); return () => clearInterval(t); }, []);
  useEffect(() => {
    if (!g?.press_counts) return;
    const last = prior.current;
    const counts = g.press_counts;
    if (last?.session === g.session_id) setFlashes(old => counts.map((v, i) => v > (last.counts[i] ?? 0) ? Date.now() + 800 : old[i]));
    prior.current = { session: g.session_id, counts: [...counts] };
  }, [g]);
  const snapshots = { audio, camera, gpio, keyboard, session };
  const warnings = Object.entries(snapshots).flatMap(([name, snapshot]) => {
    if (name === 'gpio' && !gpioEnabled || name === 'keyboard' && !keyboardEnabled) return [];
    const state = health(snapshot, clock);
    const v = snapshot.value;
    const messages = ['unavailable','stale','error','stopped'].includes(state) ? [`${name}: ${state}${v?.last_error ? ` — ${v.last_error.message}` : ''}`] : [];
    if (v && c && name !== 'camera' && v.session_id !== c.session_id) messages.push(`${name}: session mismatch`);
    return messages;
  });
  if (s?.low_space || (s?.free_bytes !== undefined && s.warn_free_bytes !== undefined && s.free_bytes < s.warn_free_bytes)) warnings.push('SSD free space is low');
  const elapsed = s ? ((s.ended_at ? Date.parse(s.ended_at) : clock) - Date.parse(s.started_at)) / 1000 : 0;
  const simulated = s?.simulation && Object.entries(s.simulation).filter(([, yes]) => yes).map(([name]) => name);
  return <main>
    <header><div><div className="eyebrow">FAMILY ARCHIVE / ACQUISITION STATION</div><h1>{s?.box_id ?? 'Waiting for session'} <span>{s?.session_id ?? 'Connecting to local files…'}</span></h1></div><div className="session-clock">{duration(elapsed)}<small>SESSION ELAPSED</small></div></header>
    {simulated && simulated.length > 0 && <div className="simulation">SIMULATED SOURCES: {simulated.join(', ')} · Test data</div>}
    <nav className="view-tabs" aria-label="Session views"><button type="button" aria-pressed={view === 'live'} onClick={() => { setView('live'); location.hash = 'live'; }}>Live capture</button><button type="button" aria-pressed={view === 'results'} onClick={() => { setView('results'); location.hash = 'results'; }}>Session results</button></nav>
    {view === 'results' ? <Results/> : <>
    {warnings.length > 0 && <div className="warnings" role="alert">{warnings.join(' · ')}</div>}
    <div className="layout"><section className="document"><div className="panel-heading"><h2>Document camera</h2><Badge label={health(camera, clock)} /></div><div className="preview">{preview.url ? <div className="preview-stage"><img src={preview.url} alt="Latest complete overhead camera capture"/>{c?.focus_roi && c.width && c.height && <svg className="focus-overlay" viewBox={`0 0 ${c.width} ${c.height}`} aria-label="Central focus measurement area"><rect {...c.focus_roi} vectorEffect="non-scaling-stroke"/></svg>}</div> : <div className="waiting">Waiting for the first complete image<span>Acquisition runs independently of this display.</span></div>}</div><div className="preview-caption"><span>FRAME {num(c?.preview_sequence ?? c?.latest_sequence)} · {live ? 'LIVE VIEW' : 'JPEG VIEW'} · {c?.preview_only ? 'PREVIEW ONLY' : 'ARCHIVE'} {c?.width ?? '—'} × {c?.height ?? '—'}</span><span>{c?.preview_timestamp ? `${num(Math.max(0, (clock-Date.parse(c.preview_timestamp))/1000))} s since preview capture` : c?.last_acquisition_time ?? 'No image timestamp'}{preview.failed ? ' · Preview unavailable; retaining last image' : ''}</span></div></section>
    <aside><section className="focus-panel"><div className="panel-heading"><h2>Focus calibration</h2><span className="quiet">HIGHER IS SHARPER</span></div><div className={`focus-reading${focusDelayed || camera.failed ? ' delayed' : ''}`} aria-live="polite" aria-atomic="true"><strong>{num(c?.focus_score)}</strong><span>Laplacian variance</span></div><div className="focus-reference"><span>Peak {num(focusPeak?.session === c?.session_id ? focusPeak?.score : null)}</span><button type="button" onClick={() => setFocusPeak(c?.focus_score == null ? null : { session: c.session_id, score: c.focus_score })}>Reset peak</button></div><p className="footnote">Place a high-contrast target inside the marked center box. Turn the focus ring slowly and aim for the highest reading. Keep the target, lighting and exposure fixed.</p><p className="footnote">{c?.focus_roi ? `${c.focus_roi.width} × ${c.focus_roi.height} ${c.focus_pixel_source === 'preview' ? 'preview area' : 'original pixels'}` : 'Waiting for focus measurement'}{c?.focus_sequence != null ? ` · Frame ${num(c.focus_sequence)}` : ''}{focusAge !== null ? ` · ${num(focusAge)} s ago` : ''}{focusDelayed ? ' · Reading delayed' : ''}{camera.failed ? ' · Status unavailable' : ''}{c?.simulated ? ' · SIMULATED' : ''}</p></section>
    {c?.capture_mode === 'triggered' && <section><div className="panel-heading"><h2>{c.document_workflow ? 'Document / page capture' : 'Enter capture'}</h2><span className="quiet">{c.state === 'stopped' ? 'STOPPED' : c.document_workflow && !c.current_document ? 'PRESS 0 TO START' : !c.armed ? 'BUFFERING HISTORY' : c.captures_pending ? 'SAVING' : 'READY'}</span></div><p className="footnote">{c.document_workflow ? '0: new document · 1: capture landscape · 2: capture portrait. Narrate before capture. Each capture starts the next page; starting a new document or stopping discards its uncaptured page and narration.' : 'Keypad Enter captures; other keys mark annotations.'} Save up to 5 frames before and 5 after the press, within ±0.5 s.</p><div className="metrics">{c.document_workflow && <><Metric label="Current document" value={c.current_document_number || '—'}/><Metric label="Narrating page" value={c.current_page_number || '—'}/></>}<Metric label="Complete / requested" value={`${num(c.captures_complete)} / ${num(c.captures_requested)}`}/><Metric label="Pending / incomplete" value={`${num(c.captures_pending)} / ${num(c.captures_incomplete)}`}/><Metric label="Selected / saved frames" value={`${num(c.frames_selected)} / ${num(c.frames_finalized)}`}/><Metric label="Buffered RAM" value={`${num((c.burst_buffer_bytes ?? 0)/1048576)} MB`}/></div></section>}
    <section><div className="panel-heading"><h2>{c?.preview_only ? 'Preview only — no images saved' : 'Image archive'}</h2><span className="quiet">{c?.archive_format ? `${c.archive_format}${c.lossless ? ' · LOSSLESS' : ''}` : '—'}</span></div><div className="metrics"><Metric label="Observed / set FPS" value={`${num(c?.observed_fps)} / ${num(c?.configured_fps)}`}/><Metric label="Acquired / saved" value={`${num(c?.frames_acquired)} / ${num(c?.frames_finalized)}`}/><Metric label="Dropped / missed cadence" value={`${num(c?.frames_dropped)} / ${num(c?.cadence_missed)}`}/><Metric label="Images saved" value={gb(c?.bytes_finalized)}/></div></section>
    <section><div className="panel-heading"><h2>Narration audio</h2><Badge label={health(audio, clock)}/></div><p className="device">{a?.device ?? 'Waiting for audio device'}{a?.document_id ? ` · ${a.document_id} / ${a.page_id}` : c?.document_workflow ? ' · Waiting for document; narration preserved as unassigned' : ''}</p><div className="level" aria-label="Audio peak level"><div style={{width: `${a?.peak_dbfs == null ? 0 : Math.max(0, Math.min(100, (a.peak_dbfs+60)/60*100))}%`}}/></div><div className="level-caption"><span>{a?.simulated ? 'SIMULATED' : `${num(a?.sample_rate_hz)} Hz · mono PCM`}</span><span>{a?.peak_dbfs == null ? 'No level' : `${num(a.peak_dbfs)} dBFS`}</span></div><div className="metrics"><Metric label="Audio elapsed" value={a?.elapsed_seconds === undefined ? '—' : duration(a.elapsed_seconds)}/><Metric label="WAV segments" value={num(a?.segments_finalized)}/><Metric label="Lost samples" value={num(a?.lost_samples)}/><Metric label="Queue overflows" value={num(a?.overflows)}/></div></section>
    {(gpioEnabled || keyboardEnabled) && <section><div className="panel-heading"><h2>Operator buttons</h2><Badge label={health(keyboardEnabled ? keyboard : gpio, clock)}/></div><div className="buttons">{Array.from({length: g?.buttons?.length ?? (keyboardEnabled ? 11 : 4)}, (_, i) => i).map(i => <div key={i} className={`button ${g?.buttons?.[i] ? 'held' : ''} ${flashes[i] > clock ? 'flash' : ''}`}><b>{g?.labels?.[i] ?? i+1}</b><span>{g?.buttons?.[i] === undefined ? 'UNKNOWN' : g.buttons[i] ? 'PRESSED' : 'RELEASED'}</span><strong>{num(g?.press_counts?.[i])}</strong><small>presses</small></div>)}</div><p className="footnote">Raw events only · {num(g?.event_count)} transitions {g?.simulated ? '· SIMULATED' : ''}</p></section>}
    <section><div className="panel-heading"><h2>Local storage</h2><Badge label={health(session, clock)}/></div><div className="storage">{gb(s?.free_bytes)}<small>FREE</small></div><p className="footnote">Warning {gb(s?.warn_free_bytes)} · Stop {gb(s?.min_free_bytes)}</p></section></aside></div>
    </>}
    <footer><span>LOCAL ACQUISITION · ORIGINAL EVIDENCE · UTC TIMESTAMPS</span><span>Read-only monitor · Stop with Ctrl+C in the launcher</span></footer>
  </main>;
}
createRoot(document.getElementById('root')!).render(<App/>);
