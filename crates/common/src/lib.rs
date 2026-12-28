use anyhow::{bail, Context, Result};
use chrono::{DateTime, SecondsFormat, Utc};
use clap::Parser;
use serde::{Deserialize, Serialize};
use serde_json::{json, Value};
use std::{
    fs::{self, File},
    io::Write,
    path::{Path, PathBuf},
    sync::{
        atomic::{AtomicBool, Ordering},
        Arc,
    },
    time::{Duration, Instant},
};

pub fn stamp(t: DateTime<Utc>) -> String {
    t.to_rfc3339_opts(SecondsFormat::Millis, true)
}
pub fn now() -> String {
    stamp(Utc::now())
}

#[derive(Parser, Debug)]
pub struct Args {
    #[arg(long)]
    pub session: PathBuf,
    #[arg(long)]
    pub simulate: bool,
    #[arg(long)]
    pub duration: Option<f64>,
}

#[derive(Clone, Deserialize, Serialize)]
pub struct Config {
    pub status_interval_ms: u64,
    pub durable: bool,
    pub min_free_bytes: u64,
    pub warn_free_bytes: u64,
    pub audio: AudioConfig,
    pub camera: Value,
    #[serde(default)]
    pub gpio: GpioConfig,
}
#[derive(Clone, Deserialize, Serialize)]
pub struct AudioConfig {
    pub device: Option<String>,
    pub sample_rate_hz: u32,
    pub segment_seconds: f64,
    pub queue_blocks: usize,
    pub writer_delay_ms: u64,
}
#[derive(Clone, Deserialize, Serialize)]
#[serde(default)]
pub struct GpioConfig {
    pub chip: Option<String>,
    pub offsets: [u32; 4],
    pub debounce_ms: u64,
    pub poll_ms: u64,
}
impl Default for GpioConfig {
    fn default() -> Self {
        Self {
            chip: None,
            offsets: [17, 27, 22, 23],
            debounce_ms: 20,
            poll_ms: 2,
        }
    }
}

pub fn config(session: &Path) -> Result<Config> {
    let c: Config = serde_json::from_slice(&fs::read(session.join("config.json"))?)?;
    if c.status_interval_ms == 0
        || c.audio.queue_blocks == 0
        || c.audio.sample_rate_hz == 0
        || !c.audio.segment_seconds.is_finite()
        || c.audio.segment_seconds <= 0.0
    {
        bail!("invalid collector configuration");
    }
    Ok(c)
}
pub fn stop_flag() -> Result<Arc<AtomicBool>> {
    let stop = Arc::new(AtomicBool::new(false));
    let s = stop.clone();
    ctrlc::set_handler(move || {
        s.store(true, Ordering::Release);
    })?;
    Ok(stop)
}
pub fn expired(start: Instant, seconds: Option<f64>) -> bool {
    seconds.is_some_and(|s| start.elapsed().as_secs_f64() >= s)
}
pub fn sync_dir(path: &Path, durable: bool) -> Result<()> {
    #[cfg(unix)]
    if durable {
        File::open(path)?.sync_all()?;
    }
    #[cfg(not(unix))]
    let _ = (path, durable);
    Ok(())
}
// Linux renameat2 rejects collisions atomically. Windows simulation uses an atomic
// hard-link publication, since std::fs::rename replaces existing files on Unix.
pub fn publish_new(temp: &Path, dest: &Path, durable: bool) -> Result<()> {
    if durable {
        File::open(temp)?.sync_all()?;
    }
    #[cfg(target_os = "linux")]
    rustix::fs::renameat_with(
        rustix::fs::CWD,
        temp,
        rustix::fs::CWD,
        dest,
        rustix::fs::RenameFlags::NOREPLACE,
    )?;
    #[cfg(not(target_os = "linux"))]
    {
        fs::hard_link(temp, dest)?;
        fs::remove_file(temp)?;
    }
    sync_dir(dest.parent().context("missing parent")?, durable)
}
pub fn atomic_json(path: &Path, value: &Value, durable: bool) -> Result<()> {
    let parent = path.parent().context("missing parent")?;
    let mut tmp = tempfile::Builder::new()
        .prefix(".status-")
        .suffix(".part")
        .tempfile_in(parent)?;
    serde_json::to_writer(&mut tmp, value)?;
    tmp.write_all(b"\n")?;
    tmp.flush()?;
    if durable {
        tmp.as_file().sync_all()?;
    }
    tmp.persist(path).map_err(|e| e.error)?;
    sync_dir(parent, durable)
}
pub fn immutable_json(path: &Path, value: &Value, durable: bool) -> Result<()> {
    let mut tmp = tempfile::Builder::new()
        .prefix(".sidecar-")
        .suffix(".part")
        .tempfile_in(path.parent().unwrap())?;
    serde_json::to_writer(&mut tmp, value)?;
    tmp.flush()?;
    let (_, temp) = tmp.keep()?;
    publish_new(&temp, path, durable)
}
pub fn next_sequence(dir: &Path) -> Result<u64> {
    let mut max = 0;
    for e in fs::read_dir(dir)? {
        let name = e?.file_name().to_string_lossy().into_owned();
        // Include orphan binaries, sidecars and numbered .part files.
        if let Some(n) = name.split('.').next().and_then(|s| s.parse::<u64>().ok()) {
            max = max.max(n);
        }
    }
    Ok(max + 1)
}
pub struct Status {
    pub data: Value,
    path: PathBuf,
    durable: bool,
    last: Instant,
    interval: Duration,
}
impl Status {
    pub fn new(session: &Path, collector: &str, c: &Config) -> Result<Self> {
        let meta: Value = serde_json::from_slice(&fs::read(session.join("session.json"))?)?;
        let mut s = Self {
            data: json!({"schema_version":1,"collector":collector,"session_id":meta["session_id"],"state":"starting","started_at":now(),"updated_at":now(),"bytes_finalized":0,"error_count":0,"last_error":null}),
            path: session.join(format!("monitor/status/{collector}.json")),
            durable: c.durable,
            last: Instant::now(),
            interval: Duration::from_millis(c.status_interval_ms),
        };
        s.publish()?;
        Ok(s)
    }
    pub fn publish(&mut self) -> Result<()> {
        self.data["updated_at"] = json!(now());
        atomic_json(&self.path, &self.data, self.durable)?;
        self.last = Instant::now();
        Ok(())
    }
    pub fn tick(&mut self) -> Result<()> {
        if self.last.elapsed() >= self.interval {
            self.publish()?;
        }
        Ok(())
    }
    pub fn error(&mut self, message: impl ToString) {
        let m = message.to_string();
        eprintln!("{} {m}", now());
        self.data["error_count"] = json!(self.data["error_count"].as_u64().unwrap_or(0) + 1);
        self.data["last_error"] = json!({"timestamp":now(),"message":m});
    }
    pub fn finish(&mut self, result: &Result<()>) -> Result<()> {
        if let Err(e) = result {
            self.error(format!("{e:#}"));
            self.data["state"] = json!("error");
        } else {
            self.data["state"] = json!("stopped");
        }
        self.publish()
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn publication_never_overwrites() -> Result<()> {
        let d = tempfile::tempdir()?;
        let p = d.path().join("000001.json");
        immutable_json(&p, &json!({"a":1}), false)?;
        assert!(immutable_json(&p, &json!({"a":2}), false).is_err());
        assert_eq!(serde_json::from_slice::<Value>(&fs::read(p)?)?["a"], 1);
        Ok(())
    }
    #[test]
    fn sequence_counts_orphans() -> Result<()> {
        let d = tempfile::tempdir()?;
        fs::write(d.path().join("000042.wav.part"), b"partial")?;
        assert_eq!(next_sequence(d.path())?, 43);
        Ok(())
    }
    #[test]
    #[cfg(unix)]
    fn concurrent_status_reads() -> Result<()> {
        let d = tempfile::tempdir()?;
        let p = d.path().join("s.json");
        atomic_json(&p, &json!({"n":0}), false)?;
        let pp = p.clone();
        let t = std::thread::spawn(move || {
            for n in 0..300 {
                atomic_json(&pp, &json!({"n":n}), false).unwrap();
            }
        });
        for _ in 0..600 {
            let v: Value = serde_json::from_slice(&fs::read(&p)?)?;
            assert!(v["n"].is_u64());
        }
        t.join().unwrap();
        Ok(())
    }
}
