use anyhow::Result;
use archive_common::*;
use clap::Parser;
use serde_json::json;
use std::{
    fs::OpenOptions,
    io::Write,
    sync::atomic::Ordering,
    thread,
    time::{Duration, Instant},
};

#[derive(Clone, Copy)]
struct Debounce {
    stable: bool,
    candidate: bool,
    since: Duration,
}
impl Debounce {
    fn new(pressed: bool) -> Self {
        Self {
            stable: pressed,
            candidate: pressed,
            since: Duration::ZERO,
        }
    }
    fn sample(&mut self, pressed: bool, at: Duration, delay: Duration) -> Option<bool> {
        if pressed != self.candidate {
            self.candidate = pressed;
            self.since = at;
        }
        if self.candidate != self.stable && at.saturating_sub(self.since) >= delay {
            self.stable = self.candidate;
            return Some(self.stable);
        }
        None
    }
}
trait Source {
    fn read(&self, elapsed: Duration) -> Result<[bool; 4]>;
}
struct Simulated;
impl Source for Simulated {
    fn read(&self, t: Duration) -> Result<[bool; 4]> {
        let ms = t.as_millis() as u64;
        Ok(std::array::from_fn(|i| {
            let phase = (ms + i as u64 * 100) % 2000;
            (500..700).contains(&phase)
        }))
    }
}
#[cfg(target_os = "linux")]
struct Hardware {
    request: gpiocdev::Request,
    offsets: [u32; 4],
}
#[cfg(target_os = "linux")]
impl Hardware {
    fn open(c: &GpioConfig) -> Result<Self> {
        let chip = c.chip.as_ref().ok_or_else(|| {
            anyhow::anyhow!("gpio.chip must be explicitly configured after checking gpioinfo")
        })?;
        let request = gpiocdev::Request::builder()
            .on_chip(chip)
            .with_consumer("family-archive")
            .as_input()
            .with_bias(gpiocdev::line::Bias::PullUp)
            .with_lines(&c.offsets)
            .request()?;
        Ok(Self {
            request,
            offsets: c.offsets,
        })
    }
}
#[cfg(target_os = "linux")]
impl Source for Hardware {
    fn read(&self, _: Duration) -> Result<[bool; 4]> {
        let mut states = [false; 4];
        for (i, line) in self.offsets.iter().enumerate() {
            states[i] = self.request.value(*line)? == gpiocdev::line::Value::Inactive;
        }
        Ok(states)
    }
}

fn run(args: &Args, c: &Config, s: &mut Status) -> Result<()> {
    let stop = stop_flag()?;
    let start = Instant::now();
    let source: Box<dyn Source> = if args.simulate {
        Box::new(Simulated)
    } else {
        #[cfg(target_os = "linux")]
        {
            Box::new(Hardware::open(&c.gpio)?)
        }
        #[cfg(not(target_os = "linux"))]
        {
            anyhow::bail!("GPIO hardware requires Linux; use --simulate");
        }
    };
    // Refuse an existing log: restart in a new session and preserve partial lines.
    let mut log = OpenOptions::new()
        .create_new(true)
        .append(true)
        .open(args.session.join("gpio/events.jsonl"))?;
    let initial = source.read(start.elapsed())?;
    let mut states = initial.map(Debounce::new);
    let mut presses = [0u64; 4];
    let mut releases = [0u64; 4];
    let mut seq = 0;
    s.data["simulated"] = json!(args.simulate);
    s.data["chip"] = json!(c.gpio.chip);
    s.data["offsets"] = json!(c.gpio.offsets);
    s.data["initial_states"] = json!(initial);
    s.data["last_transition_time"] = json!(null);
    s.data["most_recent_event"] = json!(null);
    s.data["state"] = json!("recording");
    s.publish()?;
    let result = (|| -> Result<()> {
        while !stop.load(Ordering::Acquire) && !expired(start, args.duration) {
            let elapsed = start.elapsed();
            let raw = source.read(elapsed)?;
            let mut changed = false;
            for i in 0..4 {
                if let Some(pressed) =
                    states[i].sample(raw[i], elapsed, Duration::from_millis(c.gpio.debounce_ms))
                {
                    seq += 1;
                    let timestamp = now();
                    let event = json!({"sequence":seq,"timestamp":timestamp,"button":i+1,"event":if pressed{"pressed"}else{"released"}});
                    serde_json::to_writer(&mut log, &event)?;
                    log.write_all(b"\n")?;
                    log.flush()?;
                    if c.durable {
                        log.sync_data()?;
                    }
                    if pressed {
                        presses[i] += 1;
                    } else {
                        releases[i] += 1;
                    }
                    s.data["last_transition_time"] = json!(timestamp);
                    s.data["most_recent_event"] = event;
                    changed = true;
                }
            }
            s.data["buttons"] = json!(states.map(|v| v.stable));
            s.data["press_counts"] = json!(presses);
            s.data["release_counts"] = json!(releases);
            s.data["event_count"] = json!(seq);
            s.data["bytes_finalized"] = json!(log.metadata()?.len());
            if changed {
                s.publish()?;
            } else {
                s.tick()?;
            }
            thread::sleep(Duration::from_millis(c.gpio.poll_ms));
        }
        Ok(())
    })();
    s.data["state"] = json!("stopping");
    s.publish()?;
    log.flush()?;
    if c.durable {
        log.sync_all()?;
    }
    result
}
fn main() -> Result<()> {
    let args = Args::parse();
    let c = config(&args.session)?;
    if c.gpio.poll_ms == 0 {
        anyhow::bail!("GPIO poll_ms must be positive");
    }
    let mut s = Status::new(&args.session, "gpio", &c)?;
    let result = run(&args, &c, &mut s);
    s.finish(&result)?;
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn bounce_held_overlap_and_initial_press() {
        let mut b = [Debounce::new(false); 4];
        b[3] = Debounce::new(true);
        let mut events = vec![];
        for ms in 0..200 {
            let raw = [
                matches!(ms,10..=12|16..=18|22..=90),
                (25..100).contains(&ms),
                (30..35).contains(&ms),
                ms < 120,
            ];
            for i in 0..4 {
                if let Some(p) =
                    b[i].sample(raw[i], Duration::from_millis(ms), Duration::from_millis(20))
                {
                    events.push((i, p, ms));
                }
            }
        }
        assert_eq!(
            events,
            vec![
                (0, true, 42),
                (1, true, 45),
                (0, false, 111),
                (1, false, 120),
                (3, false, 140)
            ]
        );
    }
}
