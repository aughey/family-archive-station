//! In-process, bounded CPAL input. Python polls owned PCM blocks; the realtime
//! callback never calls Python, touches the filesystem, or waits for a writer.
use super::*;
use std::ffi::{c_char, CStr};

pub(super) fn boot_ns() -> u64 {
    #[cfg(target_os = "linux")]
    {
        #[repr(C)]
        struct Timespec {
            seconds: std::os::raw::c_long,
            nanos: std::os::raw::c_long,
        }
        extern "C" {
            fn clock_gettime(id: i32, out: *mut Timespec) -> i32;
        }
        let mut value = Timespec {
            seconds: 0,
            nanos: 0,
        };
        // Linux CLOCK_BOOTTIME, shared with input and camera SensorTimestamp.
        if unsafe { clock_gettime(7, &mut value) } == 0 {
            return value.seconds as u64 * 1_000_000_000 + value.nanos as u64;
        }
    }
    0 // Native integrated capture is supported only on Linux.
}

pub struct Handle {
    rx: Receiver<Block>,
    errors: Receiver<String>,
    counters: Arc<Counters>,
    stop: Arc<AtomicBool>,
    thread: Option<thread::JoinHandle<()>>,
    pending: Option<Block>,
}

unsafe fn message(destination: *mut c_char, capacity: usize, value: &str) {
    if destination.is_null() || capacity == 0 {
        return;
    }
    let count = value.len().min(capacity - 1);
    std::ptr::copy_nonoverlapping(value.as_ptr(), destination.cast(), count);
    *destination.add(count) = 0;
}

/// Arguments are borrowed UTF-8 JSON and writable error storage. Returned
/// handles are polled from one owner thread and freed exactly once with close.
#[no_mangle]
pub unsafe extern "C" fn archive_audio_open(
    config: *const c_char,
    error: *mut c_char,
    capacity: usize,
) -> *mut Handle {
    let result = std::panic::catch_unwind(|| -> Result<Handle> {
        if config.is_null() {
            bail!("missing audio configuration");
        }
        if boot_ns() == 0 {
            bail!("integrated native audio requires Linux CLOCK_BOOTTIME");
        }
        let config: AudioConfig = serde_json::from_str(CStr::from_ptr(config).to_str()?)?;
        if config.queue_blocks == 0 || config.queue_blocks > 4096 || config.sample_rate_hz == 0 {
            bail!("invalid audio queue or sample rate");
        }
        let (tx, rx) = bounded(config.queue_blocks);
        let (etx, erx) = bounded(16);
        let (ready_tx, ready_rx) = bounded(1);
        let counters = Arc::new(Counters::default());
        let stop = Arc::new(AtomicBool::new(false));
        let ct = counters.clone();
        let st = stop.clone();
        let worker = thread::spawn(move || {
            let input = stream(tx, ct, &config, etx).and_then(|(input, _)| {
                input.play()?;
                Ok(input)
            });
            match input {
                Ok(input) => {
                    let _ = ready_tx.send(Ok(()));
                    while !st.load(Ordering::Acquire) {
                        thread::sleep(Duration::from_millis(10));
                    }
                    drop(input);
                }
                Err(error) => {
                    let _ = ready_tx.send(Err(error.to_string()));
                }
            }
        });
        match ready_rx.recv_timeout(Duration::from_secs(15)) {
            Ok(Ok(())) => Ok(Handle {
                rx,
                errors: erx,
                counters,
                stop,
                thread: Some(worker),
                pending: None,
            }),
            value => {
                stop.store(true, Ordering::Release);
                // Do not wait forever for a hardware open that did not return.
                if worker.is_finished() {
                    let _ = worker.join();
                }
                bail!("audio input could not start: {:?}", value);
            }
        }
    });
    match result {
        Ok(Ok(handle)) => Box::into_raw(Box::new(handle)),
        Ok(Err(problem)) => {
            message(error, capacity, &problem.to_string());
            std::ptr::null_mut()
        }
        Err(_) => {
            message(error, capacity, "native audio input panicked");
            std::ptr::null_mut()
        }
    }
}

/// n>0: PCM samples copied; 0: timeout; -1: drained; -2: destination too small.
#[no_mangle]
pub unsafe extern "C" fn archive_audio_read(
    handle: *mut Handle,
    output: *mut i16,
    capacity: usize,
    clock_ns: *mut u64,
    offset: *mut u64,
    timeout_ms: u32,
) -> i32 {
    if handle.is_null() || output.is_null() || clock_ns.is_null() || offset.is_null() {
        return -3;
    }
    let handle = &mut *handle;
    let block = match handle.pending.take() {
        Some(block) => block,
        None => match handle
            .rx
            .recv_timeout(Duration::from_millis(timeout_ms as u64))
        {
            Ok(block) => block,
            Err(crossbeam_channel::RecvTimeoutError::Timeout) => return 0,
            Err(crossbeam_channel::RecvTimeoutError::Disconnected) => return -1,
        },
    };
    if block.samples.len() > capacity {
        handle.pending = Some(block);
        return -2;
    }
    std::ptr::copy_nonoverlapping(block.samples.as_ptr(), output, block.samples.len());
    *clock_ns = block.clock_ns;
    *offset = block.offset;
    block.samples.len() as i32
}

#[no_mangle]
pub unsafe extern "C" fn archive_audio_stats(handle: *mut Handle, output: *mut u64) {
    if handle.is_null() || output.is_null() {
        return;
    }
    let counters = &(*handle).counters;
    for (index, count) in [
        &counters.acquired,
        &counters.lost,
        &counters.overflows,
        &counters.device_errors,
    ]
    .iter()
    .enumerate()
    {
        *output.add(index) = count.load(Ordering::Relaxed);
    }
}

#[no_mangle]
pub unsafe extern "C" fn archive_audio_error(
    handle: *mut Handle,
    output: *mut c_char,
    capacity: usize,
) -> i32 {
    if handle.is_null() {
        return -1;
    }
    if let Ok(value) = (*handle).errors.try_recv() {
        message(output, capacity, &value);
        1
    } else {
        0
    }
}

#[no_mangle]
pub unsafe extern "C" fn archive_audio_stop(handle: *mut Handle) {
    if handle.is_null() {
        return;
    }
    let handle = &mut *handle;
    handle.stop.store(true, Ordering::Release);
    if let Some(worker) = handle.thread.take() {
        let _ = worker.join();
    }
}

#[no_mangle]
pub unsafe extern "C" fn archive_audio_close(handle: *mut Handle) {
    if handle.is_null() {
        return;
    }
    archive_audio_stop(handle);
    drop(Box::from_raw(handle));
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn ffi_preserves_packet_clock_offset_and_retry_without_a_microphone() {
        let (tx, rx) = bounded(2);
        let (_, errors) = bounded(1);
        tx.send(Block {
            clock_ns: 123456789,
            at: Utc::now(),
            samples: vec![10, -20, 30],
            offset: 42,
        })
        .unwrap();
        let handle = Box::into_raw(Box::new(Handle {
            rx,
            errors,
            counters: Arc::new(Counters::default()),
            stop: Arc::new(AtomicBool::new(false)),
            thread: None,
            pending: None,
        }));
        let mut output = [0i16; 3];
        let (mut stamp, mut offset) = (0, 0);
        unsafe {
            assert_eq!(
                archive_audio_read(handle, output.as_mut_ptr(), 2, &mut stamp, &mut offset, 0),
                -2
            );
            assert_eq!(
                archive_audio_read(handle, output.as_mut_ptr(), 3, &mut stamp, &mut offset, 0),
                3
            );
            assert_eq!(output, [10, -20, 30]);
            assert_eq!((stamp, offset), (123456789, 42));
            assert_eq!(
                archive_audio_read(handle, output.as_mut_ptr(), 3, &mut stamp, &mut offset, 0),
                0
            );
            drop(tx);
            assert_eq!(
                archive_audio_read(handle, output.as_mut_ptr(), 3, &mut stamp, &mut offset, 0),
                -1
            );
            archive_audio_close(handle);
        }
    }
}
