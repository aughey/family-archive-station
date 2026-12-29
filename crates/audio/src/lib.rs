mod ffi;
use anyhow::{bail, Context, Result};
use archive_common::*;
use chrono::{DateTime, Utc};
use clap::Parser;
use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use crossbeam_channel::{bounded, Receiver, Sender, TrySendError};
use serde_json::{json, Value};
use std::{
    fs::{self, File},
    io::BufWriter,
    path::PathBuf,
    sync::{
        atomic::{AtomicBool, AtomicU64, Ordering},
        Arc,
    },
    thread,
    time::{Duration, Instant},
};

struct Block {
    clock_ns: u64,
    at: DateTime<Utc>,
    samples: Vec<i16>,
    offset: u64,
}
#[derive(Default)]
struct Counters {
    acquired: AtomicU64,
    lost: AtomicU64,
    overflows: AtomicU64,
    device_errors: AtomicU64,
}
fn enqueue(tx: &Sender<Block>, counters: &Counters, at: DateTime<Utc>, samples: Vec<i16>) {
    let count = samples.len() as u64;
    let offset = counters.acquired.fetch_add(count, Ordering::Relaxed);
    if let Err(TrySendError::Full(_) | TrySendError::Disconnected(_)) = tx.try_send(Block {
        clock_ns: ffi::boot_ns()
            .saturating_sub((Utc::now() - at).num_nanoseconds().unwrap_or(0).max(0) as u64),
        at,
        samples,
        offset,
    }) {
        counters.lost.fetch_add(count, Ordering::Relaxed);
        counters.overflows.fetch_add(1, Ordering::Relaxed);
    }
}
fn stream(
    tx: Sender<Block>,
    counters: Arc<Counters>,
    c: &AudioConfig,
    errors: Sender<String>,
) -> Result<(cpal::Stream, String)> {
    let host = cpal::default_host();
    let device = if let Some(name) = &c.device {
        host.input_devices()?
            .find(|d| d.name().ok().as_ref() == Some(name))
            .context("configured audio device not found (name must match exactly)")?
    } else {
        host.default_input_device()
            .context("no default microphone; attach an input device")?
    };
    let name = device.name()?;
    let formats = device.supported_input_configs().with_context(|| format!("cannot query capture formats for audio input '{name}'; check audio.device and its ALSA/PipeWire configuration (the system default may be playback-only)"))?;
    let supported=formats.into_iter().find(|f| f.channels()==1 && f.min_sample_rate().0<=c.sample_rate_hz && f.max_sample_rate().0>=c.sample_rate_hz && matches!(f.sample_format(),cpal::SampleFormat::I16|cpal::SampleFormat::U16|cpal::SampleFormat::F32)).with_context(|| format!("audio input '{name}' does not support mono at {} Hz; explicitly configure a supported rate/device (try 48000 Hz)", c.sample_rate_hz))?;
    let format = supported.sample_format();
    let config = supported
        .with_sample_rate(cpal::SampleRate(c.sample_rate_hz))
        .config();
    let ec = counters.clone();
    let err = move |e: cpal::StreamError| {
        ec.device_errors.fetch_add(1, Ordering::Relaxed);
        let _ = errors.try_send(e.to_string());
    };
    // Callback arrival approximates the last sample; subtract block duration to
    // timestamp its first sample. No I/O, waiting, or unbounded queue here.
    let rate = c.sample_rate_hz;
    let make_at = move |len: usize| {
        Utc::now() - chrono::Duration::microseconds((len as u64 * 1_000_000 / rate as u64) as i64)
    };
    let s = match format {
        cpal::SampleFormat::I16 => device.build_input_stream(
            &config,
            move |d: &[i16], _| enqueue(&tx, &counters, make_at(d.len()), d.to_vec()),
            err,
            None,
        )?,
        cpal::SampleFormat::U16 => device.build_input_stream(
            &config,
            move |d: &[u16], _| {
                enqueue(
                    &tx,
                    &counters,
                    make_at(d.len()),
                    d.iter().map(|v| (*v as i32 - 32768) as i16).collect(),
                )
            },
            err,
            None,
        )?,
        cpal::SampleFormat::F32 => device.build_input_stream(
            &config,
            move |d: &[f32], _| {
                enqueue(
                    &tx,
                    &counters,
                    make_at(d.len()),
                    d.iter()
                        .map(|v| (v.clamp(-1.0, 1.0) * 32767.0) as i16)
                        .collect(),
                )
            },
            err,
            None,
        )?,
        _ => bail!("unsupported sample format"),
    };
    Ok((s, name))
}

struct Segment {
    writer: hound::WavWriter<BufWriter<File>>,
    path: PathBuf,
    sequence: u64,
    start: DateTime<Utc>,
    count: u64,
    gaps: Vec<Value>,
}
struct Writer {
    dir: PathBuf,
    config: AudioConfig,
    durable: bool,
    next: u64,
    segment: Option<Segment>,
    expected: u64,
    pending: Vec<Value>,
    finalized: u64,
    last_finalized: Option<u64>,
    samples: u64,
    bytes: u64,
}
impl Writer {
    fn new(args: &Args, c: &Config) -> Result<Self> {
        let dir = args.session.join("audio");
        let next = next_sequence(&dir)?;
        Ok(Self {
            dir,
            config: c.audio.clone(),
            durable: c.durable,
            next,
            segment: None,
            expected: 0,
            pending: vec![],
            finalized: 0,
            last_finalized: None,
            samples: 0,
            bytes: 0,
        })
    }
    fn gap(&mut self, value: Value) -> Result<()> {
        if let Some(s) = &mut self.segment {
            s.gaps.push(value.clone());
        }
        self.finish()?;
        self.pending.push(value);
        Ok(())
    }
    fn finish(&mut self) -> Result<()> {
        if let Some(s) = self.segment.take() {
            s.writer.finalize()?;
            let filename = format!("{:06}.wav", s.sequence);
            let dest = self.dir.join(&filename);
            publish_new(&s.path, &dest, self.durable)?;
            immutable_json(
                &self.dir.join(format!("{:06}.json", s.sequence)),
                &json!({"sequence":s.sequence,"filename":filename,"start_time":stamp(s.start),"sample_rate_hz":self.config.sample_rate_hz,"channels":1,"bits_per_sample":16,"sample_count":s.count,"duration_seconds":s.count as f64/self.config.sample_rate_hz as f64,"discontinuities":s.gaps}),
                self.durable,
            )?;
            self.finalized += 1;
            self.last_finalized = Some(s.sequence);
            self.samples += s.count;
            self.bytes += fs::metadata(dest)?.len();
        }
        Ok(())
    }
    fn block(&mut self, block: Block) -> Result<()> {
        if block.offset != self.expected {
            self.gap(json!({"timestamp":stamp(block.at),"reason":"queue_overflow","lost_samples":block.offset.saturating_sub(self.expected)}))?;
        }
        self.expected = block.offset + block.samples.len() as u64;
        let limit =
            (self.config.segment_seconds * self.config.sample_rate_hz as f64).round() as u64;
        if limit == 0 {
            bail!("segment must contain at least one sample");
        }
        let mut offset = 0;
        while offset < block.samples.len() {
            if self.segment.is_none() {
                let n = self.next;
                self.next += 1;
                let path = self.dir.join(format!("{n:06}.{}.part", std::process::id()));
                let f = File::options().write(true).create_new(true).open(&path)?;
                let writer = hound::WavWriter::new(
                    BufWriter::new(f),
                    hound::WavSpec {
                        channels: 1,
                        sample_rate: self.config.sample_rate_hz,
                        bits_per_sample: 16,
                        sample_format: hound::SampleFormat::Int,
                    },
                )?;
                let start = block.at
                    + chrono::Duration::microseconds(
                        (offset as u64 * 1_000_000 / self.config.sample_rate_hz as u64) as i64,
                    );
                self.segment = Some(Segment {
                    writer,
                    path,
                    sequence: n,
                    start,
                    count: 0,
                    gaps: std::mem::take(&mut self.pending),
                });
            }
            let s = self.segment.as_mut().unwrap();
            let n = ((limit - s.count) as usize).min(block.samples.len() - offset);
            for sample in &block.samples[offset..offset + n] {
                s.writer.write_sample(*sample)?;
            }
            s.count += n as u64;
            offset += n;
            if s.count == limit {
                self.finish()?;
            }
        }
        if self.config.writer_delay_ms > 0 {
            thread::sleep(Duration::from_millis(self.config.writer_delay_ms));
        }
        Ok(())
    }
    fn metrics(&self, s: &mut Status, c: &Counters, peak: Option<f64>) {
        s.data["samples_acquired"] = json!(c.acquired.load(Ordering::Relaxed));
        s.data["bytes_acquired"] = json!(c.acquired.load(Ordering::Relaxed) * 2);
        s.data["samples_finalized"] = json!(self.samples);
        s.data["bytes_finalized"] = json!(self.bytes);
        s.data["segments_finalized"] = json!(self.finalized);
        s.data["elapsed_seconds"] =
            json!(c.acquired.load(Ordering::Relaxed) as f64 / self.config.sample_rate_hz as f64);
        s.data["current_segment"] = json!(self.segment.as_ref().map(|v| v.sequence));
        s.data["last_segment"] = json!(self.last_finalized);
        s.data["peak_dbfs"] = json!(peak);
        s.data["overflows"] = json!(c.overflows.load(Ordering::Relaxed));
        s.data["lost_samples"] = json!(c.lost.load(Ordering::Relaxed));
        s.data["device_errors"] = json!(c.device_errors.load(Ordering::Relaxed));
    }
}
fn consume(
    rx: Receiver<Block>,
    errors: Receiver<String>,
    counters: Arc<Counters>,
    args: &Args,
    c: &Config,
    s: &mut Status,
    stop: Arc<AtomicBool>,
) -> Result<()> {
    let mut w = Writer::new(args, c)?;
    let mut peak = None;
    let mut peak_at = Instant::now();
    let mut reported = 0;
    let result = (|| -> Result<()> {
        loop {
            for error in errors.try_iter() {
                s.error(&error);
                w.gap(json!({"timestamp":now(),"reason":"device_error","message":error}))?;
                stop.store(true, Ordering::Release);
            }
            let drops = counters.overflows.load(Ordering::Relaxed);
            if drops > reported {
                s.error(format!(
                    "audio queue overflow: {} blocks lost",
                    drops - reported
                ));
                reported = drops;
            }
            match rx.recv_timeout(Duration::from_millis(40)) {
                Ok(b) => {
                    let p = b
                        .samples
                        .iter()
                        .map(|v| (*v as f64).abs() / 32768.0)
                        .fold(0.0_f64, f64::max);
                    peak = if p > 0.0 {
                        Some(20.0 * p.log10())
                    } else {
                        Some(-96.0)
                    };
                    peak_at = Instant::now();
                    w.block(b)?;
                }
                Err(crossbeam_channel::RecvTimeoutError::Timeout) => {}
                Err(crossbeam_channel::RecvTimeoutError::Disconnected) => break,
            }
            w.metrics(
                s,
                &counters,
                if peak_at.elapsed() < Duration::from_secs(2) {
                    peak
                } else {
                    None
                },
            );
            s.tick()?;
        }
        let missing = counters
            .acquired
            .load(Ordering::Relaxed)
            .saturating_sub(w.expected);
        if missing > 0 {
            w.gap(json!({"timestamp":now(),"reason":"queue_overflow_at_shutdown","lost_samples":missing}))?;
        }
        Ok(())
    })();
    s.data["state"] = json!("stopping");
    s.publish()?;
    let final_result = w.finish();
    w.metrics(s, &counters, peak);
    result.and(final_result)?;
    if counters.device_errors.load(Ordering::Relaxed) > 0 {
        bail!("audio device stream failed; discontinuity recorded");
    }
    Ok(())
}
pub fn run() -> Result<()> {
    let args = Args::parse();
    let c = config(&args.session)?;
    let stop = stop_flag()?;
    let mut s = Status::new(&args.session, "audio", &c)?;
    s.data["sample_rate_hz"] = json!(c.audio.sample_rate_hz);
    s.data["channels"] = json!(1);
    s.data["bits_per_sample"] = json!(16);
    s.data["simulated"] = json!(args.simulate);
    s.data["device"] = json!(c.audio.device.as_deref().unwrap_or("system default"));
    let result = (|| -> Result<()> {
        let (tx, rx) = bounded(c.audio.queue_blocks);
        let (etx, erx) = bounded(16);
        let counters = Arc::new(Counters::default());
        let mut sim = None;
        let mut live = None;
        if args.simulate {
            s.data["device"] = json!("simulation (silence)");
            let st = stop.clone();
            let ct = counters.clone();
            let rate = c.audio.sample_rate_hz;
            sim = Some(thread::spawn(move || {
                let count = (rate / 100).max(1) as usize;
                let period = Duration::from_secs_f64(count as f64 / rate as f64);
                let mut next = Instant::now();
                while !st.load(Ordering::Acquire) {
                    enqueue(&tx, &ct, Utc::now(), vec![0; count]);
                    next += period;
                    thread::sleep(next.saturating_duration_since(Instant::now()));
                }
            }));
        } else {
            let (stream, name) = stream(tx, counters.clone(), &c.audio, etx)?;
            s.data["device"] = json!(name);
            stream.play()?;
            live = Some(stream);
        }
        s.data["state"] = json!("recording");
        s.publish()?;
        let st = stop.clone();
        let duration = args.duration;
        let watchdog = thread::spawn(move || {
            let start = Instant::now();
            while !st.load(Ordering::Acquire) {
                if expired(start, duration) {
                    st.store(true, Ordering::Release);
                    break;
                }
                thread::sleep(Duration::from_millis(20));
            }
        });
        thread::scope(|scope| -> Result<()> {
            let worker =
                scope.spawn(|| consume(rx, erx, counters, &args, &c, &mut s, stop.clone()));
            while !stop.load(Ordering::Acquire) && !worker.is_finished() {
                thread::sleep(Duration::from_millis(20));
            }
            stop.store(true, Ordering::Release);
            drop(live);
            if let Some(h) = sim {
                h.join()
                    .map_err(|_| anyhow::anyhow!("simulator panicked"))?;
            }
            worker
                .join()
                .map_err(|_| anyhow::anyhow!("writer panicked"))?
        })?;
        watchdog
            .join()
            .map_err(|_| anyhow::anyhow!("watchdog panicked"))?;
        Ok(())
    })();
    stop.store(true, Ordering::Release);
    s.finish(&result)?;
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn sample_boundary_rotation_and_reanchor() -> Result<()> {
        let dir = std::env::temp_dir().join(format!("archive-audio-test-{}", std::process::id()));
        fs::create_dir_all(dir.join("audio"))?;
        let mut c: Config = serde_json::from_str(include_str!("../../../config.example.json"))?;
        c.audio.sample_rate_hz = 100;
        c.audio.segment_seconds = 0.6;
        let args = Args {
            session: dir.clone(),
            simulate: true,
            duration: None,
        };
        let mut w = Writer::new(&args, &c)?;
        let at = Utc::now();
        w.block(Block {
            clock_ns: 0,
            at,
            samples: (0..135).collect(),
            offset: 0,
        })?;
        w.finish()?;
        let mut combined = vec![];
        assert_eq!(w.last_finalized, Some(3));
        for (i, count) in [(1, 60), (2, 60), (3, 15)] {
            let mut r = hound::WavReader::open(dir.join(format!("audio/{i:06}.wav")))?;
            assert_eq!(r.duration(), count);
            combined.extend(
                r.samples::<i16>()
                    .collect::<std::result::Result<Vec<_>, _>>()?,
            );
        }
        assert_eq!(combined, (0..135).collect::<Vec<i16>>());
        let side: Value = serde_json::from_slice(&fs::read(dir.join("audio/000002.json"))?)?;
        assert_eq!(
            side["start_time"],
            stamp(at + chrono::Duration::milliseconds(600))
        );
        fs::remove_dir_all(dir)?;
        Ok(())
    }

    #[test]
    fn lost_blocks_split_files_and_reanchor() -> Result<()> {
        let dir = std::env::temp_dir().join(format!("archive-gap-test-{}", std::process::id()));
        fs::create_dir_all(dir.join("audio"))?;
        let mut c: Config = serde_json::from_str(include_str!("../../../config.example.json"))?;
        c.audio.sample_rate_hz = 100;
        c.audio.segment_seconds = 60.0;
        let args = Args {
            session: dir.clone(),
            simulate: true,
            duration: None,
        };
        let mut w = Writer::new(&args, &c)?;
        let at = Utc::now();
        w.block(Block {
            clock_ns: 0,
            at,
            samples: vec![1; 20],
            offset: 0,
        })?;
        let later = at + chrono::Duration::seconds(3);
        w.block(Block {
            clock_ns: 0,
            at: later,
            samples: vec![2; 20],
            offset: 40,
        })?;
        w.finish()?;
        let first: Value = serde_json::from_slice(&fs::read(dir.join("audio/000001.json"))?)?;
        let second: Value = serde_json::from_slice(&fs::read(dir.join("audio/000002.json"))?)?;
        assert_eq!(first["sample_count"], 20);
        assert_eq!(first["discontinuities"][0]["lost_samples"], 20);
        assert_eq!(second["start_time"], stamp(later));
        assert_eq!(second["discontinuities"][0]["lost_samples"], 20);
        fs::remove_dir_all(dir)?;
        Ok(())
    }
}
