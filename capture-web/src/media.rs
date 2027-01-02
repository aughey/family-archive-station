//! Browser hardware boundary. Own every stream, audio graph and callback here.
//! No samples or frames leave the page; this module does not record or upload.

use std::{cell::RefCell, rc::Rc};

use gloo_events::EventListener;
use gloo_timers::callback::Interval;
use js_sys::{Array, Function, Reflect};
use leptos::prelude::*;
use serde_json::{Value, json};
use wasm_bindgen::{JsCast, JsValue};
use wasm_bindgen_futures::{JsFuture, spawn_local};
use web_sys::{
    AnalyserNode, AudioContext, AudioContextState, CanvasRenderingContext2d, HtmlCanvasElement,
    HtmlVideoElement, MediaDeviceInfo, MediaDeviceKind, MediaDevices, MediaStream,
    MediaStreamAudioSourceNode, MediaStreamTrack,
};

use crate::focus::{audio_levels, laplacian_variance};

#[derive(Clone, Debug, PartialEq)]
pub struct Device {
    pub id: String,
    pub label: String,
    pub camera: bool,
}

#[derive(Clone, Debug, Default, PartialEq)]
pub struct CameraState {
    pub settings: Value,
    pub capabilities: Value,
}

impl CameraState {
    pub fn modes(&self, key: &str) -> Vec<String> {
        self.capabilities[key]
            .as_array()
            .map(|v| {
                v.iter()
                    .filter_map(|v| v.as_str().map(str::to_owned))
                    .collect()
            })
            .unwrap_or_default()
    }

    pub fn mode(&self, key: &str) -> String {
        self.settings[key].as_str().unwrap_or("").to_owned()
    }

    pub fn range(&self, key: &str) -> Option<(f64, f64, f64)> {
        let v = &self.capabilities[key];
        let min = v["min"].as_f64()?;
        let max = v["max"].as_f64()?;
        if !min.is_finite() || !max.is_finite() || max <= min {
            return None;
        }
        let step = v["step"]
            .as_f64()
            .filter(|s| *s > 0.0)
            .unwrap_or((max - min) / 1000.0);
        Some((min, max, step))
    }

    pub fn number(&self, key: &str) -> Option<f64> {
        self.settings[key].as_f64()
    }

    pub fn can_lock(&self, mode: &str, value: &str) -> bool {
        self.modes(mode).iter().any(|s| s == "manual") && self.number(value).is_some()
    }
}

#[derive(Clone, Default)]
pub struct Snapshot {
    pub devices: Vec<Device>,
    pub busy: bool,
    pub controls_busy: bool,
    pub connected: bool,
    pub error: String,
    pub notice: String,
    pub camera: CameraState,
    pub camera_label: String,
    pub microphone_label: String,
    pub audio_settings: String,
    pub audio_status: String,
    pub video_status: String,
    pub rms: Option<f64>,
    pub peak: Option<f64>,
    pub focus: Option<f64>,
    pub focus_peak: Option<f64>,
    pub focus_error: String,
    pub frame_width: u32,
    pub frame_height: u32,
    pub roi_width: u32,
    pub roi_height: u32,
}

#[derive(Clone)]
pub struct ConnectOptions {
    pub camera: String,
    pub microphone: String,
    pub largest: bool,
    pub width: u32,
    pub height: u32,
    pub fps: f64,
}

struct Session {
    stream: MediaStream,
    audio: AudioContext,
    source: Option<MediaStreamAudioSourceNode>,
    analyser: Option<AnalyserNode>,
    video: HtmlVideoElement,
    canvas: Option<HtmlCanvasElement>,
    pixels: Option<CanvasRenderingContext2d>,
    samples: Vec<f32>,
    last_video_time: f64,
    last_frame_at: f64,
    ticks: u32,
}

impl Drop for Session {
    fn drop(&mut self) {
        stop_tracks(&self.stream);
        detach_video(&self.video, &self.stream);
        if let Some(source) = &self.source {
            source.disconnect().ok();
        }
        if let Some(analyser) = &self.analyser {
            analyser.disconnect().ok();
        }
        close_audio(&self.audio);
    }
}

#[derive(Default)]
struct Inner {
    generation: u64,
    disposed: bool,
    session: Option<Session>,
    pending_audio: Option<AudioContext>,
    pending_stream: Option<MediaStream>,
    interval: Option<Interval>,
    device_listener: Option<EventListener>,
    page_listener: Option<EventListener>,
    before_disconnect: Option<Rc<dyn Fn()>>,
}

#[derive(Clone)]
pub struct MediaController {
    inner: Rc<RefCell<Inner>>,
    pub state: RwSignal<Snapshot>,
}

impl MediaController {
    pub fn new() -> Self {
        let this = Self {
            inner: Rc::new(RefCell::new(Inner::default())),
            state: RwSignal::new(Snapshot::default()),
        };
        if let Some(window) = web_sys::window() {
            let weak = Rc::downgrade(&this.inner);
            let state = this.state;
            this.inner.borrow_mut().page_listener =
                Some(EventListener::new(&window, "pagehide", move |_| {
                    if let Some(inner) = weak.upgrade() {
                        Self { inner, state }.disconnect();
                    }
                }));
        }
        match devices() {
            Ok(devices) => {
                let weak = Rc::downgrade(&this.inner);
                let state = this.state;
                let listener = EventListener::new(&devices, "devicechange", move |_| {
                    if let Some(inner) = weak.upgrade() {
                        Self { inner, state }.refresh_devices();
                    }
                });
                this.inner.borrow_mut().device_listener = Some(listener);
                this.refresh_devices();
            }
            Err(error) => this.state.update(|s| s.error = error_text(error)),
        }
        this
    }

    pub fn refresh_devices(&self) {
        let this = self.clone();
        spawn_local(async move {
            let result = async {
                let list = JsFuture::from(devices()?.enumerate_devices()?).await?;
                let mut result = Vec::new();
                for v in Array::from(&list).iter() {
                    let device: MediaDeviceInfo = v.dyn_into()?;
                    let camera = device.kind() == MediaDeviceKind::Videoinput;
                    if camera || device.kind() == MediaDeviceKind::Audioinput {
                        let label = device.label();
                        result.push(Device {
                            id: device.device_id(),
                            label: if label.is_empty() {
                                format!(
                                    "{} {} (permission needed)",
                                    if camera { "Camera" } else { "Microphone" },
                                    result
                                        .iter()
                                        .filter(|d: &&Device| d.camera == camera)
                                        .count()
                                        + 1
                                )
                            } else {
                                label
                            },
                            camera,
                        });
                    }
                }
                Ok::<_, JsValue>(result)
            }
            .await;
            if this.inner.borrow().disposed {
                return;
            }
            match result {
                Ok(list) => this.state.update(|s| s.devices = list),
                Err(e) => this.state.update(|s| s.error = error_text(e)),
            }
        });
    }

    pub fn disconnect(&self) {
        let callback = self.inner.borrow().before_disconnect.clone();
        if let Some(callback) = callback {
            callback();
        }
        let mut inner = self.inner.borrow_mut();
        inner.generation += 1;
        inner.interval = None;
        inner.session = None;
        if let Some(stream) = inner.pending_stream.take() {
            stop_tracks(&stream);
            if let Some(video) = preview_element() {
                detach_video(&video, &stream);
            }
        }
        if let Some(audio) = inner.pending_audio.take() {
            close_audio(&audio);
        }
        drop(inner);
        self.state.update(|s| {
            let devices = std::mem::take(&mut s.devices);
            *s = Snapshot {
                devices,
                ..Snapshot::default()
            };
        });
    }

    pub fn on_disconnect(&self, callback: Rc<dyn Fn()>) {
        self.inner.borrow_mut().before_disconnect = Some(callback);
    }

    pub fn stream(&self) -> Option<MediaStream> {
        self.inner
            .borrow()
            .session
            .as_ref()
            .map(|s| s.stream.clone())
    }

    pub fn dispose(&self) {
        self.disconnect();
        let mut inner = self.inner.borrow_mut();
        inner.disposed = true;
        inner.device_listener = None;
        inner.page_listener = None;
    }

    fn current(&self, generation: u64) -> bool {
        let inner = self.inner.borrow();
        !inner.disposed && inner.generation == generation
    }

    pub fn connect(&self, options: ConnectOptions) {
        if !(16..=16384).contains(&options.width)
            || !(16..=16384).contains(&options.height)
            || !options.fps.is_finite()
            || !(0.5..=120.0).contains(&options.fps)
        {
            self.state.update(|s| {
                s.error =
                    "Choose dimensions from 16–16384 and a frame rate from 0.5–120 fps.".into()
            });
            return;
        }
        self.disconnect();
        // Create/resume inside the click gesture, before the permission await.
        let audio = match AudioContext::new() {
            Ok(audio) => audio,
            Err(e) => {
                self.state.update(|s| s.error = error_text(e));
                return;
            }
        };
        audio.resume().ok();
        let generation = self.inner.borrow().generation;
        self.inner.borrow_mut().pending_audio = Some(audio.clone());
        self.state.update(|s| s.busy = true);
        let this = self.clone();
        spawn_local(async move {
            let result = this.open(options, generation, audio).await;
            if !this.current(generation) {
                return;
            }
            match result {
                Ok(session) => {
                    let camera_track =
                        first_track(&session.stream, true).expect("validated video track");
                    let mic = first_track(&session.stream, false).expect("validated audio track");
                    let camera = camera_state(&camera_track);
                    let audio_settings = read_method(&mic, "getSettings");
                    this.state.update(|s| {
                        s.busy = false;
                        s.connected = true;
                        s.camera = camera;
                        s.camera_label = camera_track.label();
                        s.microphone_label = mic.label();
                        s.audio_settings = format!(
                            "{} Hz · {} channel(s)",
                            audio_settings["sampleRate"]
                                .as_u64()
                                .map(|n| n.to_string())
                                .unwrap_or("unknown rate".into()),
                            audio_settings["channelCount"]
                                .as_u64()
                                .map(|n| n.to_string())
                                .unwrap_or("unknown".into())
                        );
                        s.notice = "Devices connected · start a collection to record locally. Uploads disabled.".into();
                    });
                    let weak = Rc::downgrade(&this.inner);
                    let state = this.state;
                    let mut inner = this.inner.borrow_mut();
                    inner.pending_audio = None;
                    inner.pending_stream = None;
                    inner.session = Some(session);
                    inner.interval = Some(Interval::new(100, move || {
                        if let Some(inner) = weak.upgrade() {
                            Self { inner, state }.tick();
                        }
                    }));
                    drop(inner);
                    this.refresh_devices();
                }
                Err(e) => {
                    this.disconnect();
                    this.state.update(|s| s.error = error_text(e));
                }
            }
        });
    }

    async fn open(
        &self,
        options: ConnectOptions,
        generation: u64,
        audio: AudioContext,
    ) -> Result<Session, JsValue> {
        let mut video = json!({
            "width": {"ideal": if options.largest { 16384 } else { options.width }},
            "height": {"ideal": if options.largest { 16384 } else { options.height }},
            "frameRate": {"ideal": options.fps},
            "resizeMode": {"ideal": "none"}
        });
        let mut microphone = json!({"echoCancellation": {"ideal": false}, "noiseSuppression": {"ideal": false}, "autoGainControl": {"ideal": false}});
        if !options.camera.is_empty() {
            video["deviceId"] = json!({"exact": options.camera});
        }
        if !options.microphone.is_empty() {
            microphone["deviceId"] = json!({"exact": options.microphone});
        }
        let constraints = js_value(&json!({"video": video, "audio": microphone}))?;
        let stream: MediaStream = JsFuture::from(
            devices()?.get_user_media_with_constraints(constraints.unchecked_ref())?,
        )
        .await?
        .dyn_into()?;
        if !self.current(generation) {
            stop_tracks(&stream);
            return Err(JsValue::from_str("Connection cancelled"));
        }
        // Own the stream immediately: every later error drops it and closes the graph.
        self.inner.borrow_mut().pending_stream = Some(stream.clone());
        let video = match preview_element() {
            Some(element) => element,
            None => {
                stop_tracks(&stream);
                return Err(JsValue::from_str("Preview element unavailable"));
            }
        };
        let mut session = Session {
            stream,
            audio,
            video,
            source: None,
            analyser: None,
            canvas: None,
            pixels: None,
            samples: vec![0.0; 2048],
            last_video_time: -1.0,
            last_frame_at: js_sys::Date::now(),
            ticks: 0,
        };
        first_track(&session.stream, true)
            .ok_or_else(|| JsValue::from_str("No camera track was returned"))?;
        first_track(&session.stream, false)
            .ok_or_else(|| JsValue::from_str("No microphone track was returned"))?;
        let source = session.audio.create_media_stream_source(&session.stream)?;
        let analyser = session.audio.create_analyser()?;
        analyser.set_fft_size(2048);
        source.connect_with_audio_node(&analyser)?;
        // Deliberately never connect this graph to speakers (no microphone feedback).
        session.source = Some(source);
        session.analyser = Some(analyser);
        let canvas: HtmlCanvasElement = web_sys::window()
            .unwrap()
            .document()
            .unwrap()
            .create_element("canvas")?
            .dyn_into()?;
        let context: CanvasRenderingContext2d = canvas
            .get_context_with_context_options(
                "2d",
                &js_value(&json!({"willReadFrequently": true}))?,
            )?
            .ok_or_else(|| JsValue::from_str("Canvas 2D unavailable"))?
            .dyn_into()?;
        session.canvas = Some(canvas);
        session.pixels = Some(context);
        session.video.set_muted(true);
        session.video.set_src_object(Some(&session.stream));
        JsFuture::from(session.video.play()?).await?;
        if !self.current(generation) {
            return Err(JsValue::from_str("Connection cancelled"));
        }
        Ok(session)
    }

    fn tick(&self) {
        let mut inner = self.inner.borrow_mut();
        let Some(session) = inner.session.as_mut() else {
            return;
        };
        let ended = session.stream.get_tracks().iter().any(|v| {
            Reflect::get(&v, &"readyState".into())
                .ok()
                .and_then(|s| s.as_string())
                .as_deref()
                == Some("ended")
        });
        if ended {
            drop(inner);
            self.disconnect();
            self.state.update(|s| s.error = "A camera or microphone disconnected or its permission was revoked. Reconnect to continue.".into());
            self.refresh_devices();
            return;
        }
        let muted = |camera| {
            first_track(&session.stream, camera)
                .map(|t| t.muted())
                .unwrap_or(true)
        };
        let audio_live = session.audio.state() == AudioContextState::Running && !muted(false);
        let (rms, peak) = if audio_live {
            session
                .analyser
                .as_ref()
                .unwrap()
                .get_float_time_domain_data(&mut session.samples);
            let (rms, peak) = audio_levels(&session.samples);
            (Some(rms), Some(peak))
        } else {
            (None, None)
        };
        let video_time = session.video.current_time();
        let now = js_sys::Date::now();
        let fresh = video_time != session.last_video_time
            && session.video.ready_state() >= 2
            && !muted(true);
        if fresh {
            session.last_video_time = video_time;
            session.last_frame_at = now;
        }
        let video_live = now - session.last_frame_at < 1500.0
            && session.video.ready_state() >= 2
            && !muted(true);
        session.ticks += 1;
        let measure = if fresh && session.ticks % 3 == 0 {
            Some(measure_frame(session))
        } else {
            None
        };
        let settings = if session.ticks % 10 == 0 {
            first_track(&session.stream, true).map(|t| read_method(&t, "getSettings"))
        } else {
            None
        };
        self.state.update(|s| {
            if let Some(settings) = settings {
                s.camera.settings = settings;
            }
            s.rms = rms;
            s.peak = peak;
            s.audio_status = if audio_live {
                "Receiving audio"
            } else {
                "Microphone muted or audio context suspended"
            }
            .into();
            s.video_status = if video_live {
                "Live"
            } else {
                "Waiting for camera frames"
            }
            .into();
            if !video_live {
                s.focus = None;
            }
            if let Some(measure) = measure {
                match measure {
                    Ok((score, width, height, roi_width, roi_height)) => {
                        s.focus = score;
                        s.focus_peak = score.map(|v| s.focus_peak.unwrap_or(v).max(v));
                        s.frame_width = width;
                        s.frame_height = height;
                        s.roi_width = roi_width;
                        s.roi_height = roi_height;
                        s.focus_error.clear();
                    }
                    Err(e) => {
                        s.focus = None;
                        s.focus_error = error_text(e);
                    }
                }
            }
        });
    }

    pub fn resume_audio(&self) {
        if let Some(session) = self.inner.borrow().session.as_ref() {
            session.audio.resume().ok();
        }
    }

    pub fn reset_peak(&self) {
        self.state.update(|s| s.focus_peak = s.focus);
    }

    pub fn lock(&self, mode: &str, value: &str) {
        // Read at the button press: autofocus/autoexposure may have changed since connection.
        let camera = {
            let inner = self.inner.borrow();
            let Some(session) = &inner.session else {
                return;
            };
            camera_state(&first_track(&session.stream, true).unwrap())
        };
        if !camera.can_lock(mode, value) {
            return;
        }
        let mut change = json!({});
        change[mode] = json!("manual");
        change[value] = camera.settings[value].clone();
        self.apply(change);
    }

    pub fn apply(&self, change: Value) {
        if self.state.get_untracked().controls_busy {
            return;
        }
        let (track, generation) = {
            let inner = self.inner.borrow();
            let Some(session) = &inner.session else {
                return;
            };
            (
                first_track(&session.stream, true).unwrap(),
                inner.generation,
            )
        };
        self.state.update(|s| {
            s.controls_busy = true;
            s.error.clear();
        });
        let this = self.clone();
        spawn_local(async move {
            let result = async {
                // applyConstraints replaces the constraint set. Preserve stream size/rate
                // and earlier focus/exposure changes when applying another control.
                let constraints = js_value(&merge_constraints(
                    read_method(&track, "getConstraints"),
                    &change,
                ))?;
                JsFuture::from(
                    track.apply_constraints_with_constraints(constraints.unchecked_ref())?,
                )
                .await?;
                Ok::<_, JsValue>(camera_state(&track))
            }
            .await;
            if !this.current(generation) {
                return;
            }
            this.state.update(|s| {
                s.controls_busy = false;
                match result {
                    Ok(camera) => {
                        let mut unreported = false;
                        let mut mismatch = false;
                        for (key, wanted) in change.as_object().unwrap() {
                            let actual = &camera.settings[key];
                            if actual.is_null() { unreported = true; }
                            else if let (Some(a), Some(b)) = (actual.as_f64(), wanted.as_f64()) {
                                let tolerance = camera.range(key).map(|r| r.2 / 2.0).unwrap_or(0.000001).max(0.000001);
                                mismatch |= (a - b).abs() > tolerance;
                            } else { mismatch |= actual != wanted; }
                        }
                        s.camera = camera;
                        s.focus_peak = None;
                        if mismatch { s.error = "The camera did not apply the requested setting. The controls show its reported values.".into(); }
                        s.notice = if mismatch { "Camera setting was not confirmed." } else if unreported { "Browser accepted the request but cannot report its value. Verify camera behavior." } else { "Camera setting confirmed by device readback." }.into();
                    }
                    Err(e) => s.error = error_text(e),
                }
            });
        });
    }
}

fn devices() -> Result<MediaDevices, JsValue> {
    web_sys::window().ok_or_else(|| JsValue::from_str("Browser window unavailable"))?.navigator().media_devices().map_err(|_| JsValue::from_str("Media devices are unavailable. Open this app over HTTPS or localhost in a supported browser."))
}

fn first_track(stream: &MediaStream, camera: bool) -> Option<MediaStreamTrack> {
    let list = if camera {
        stream.get_video_tracks()
    } else {
        stream.get_audio_tracks()
    };
    list.get(0).dyn_into().ok()
}

fn stop_tracks(stream: &MediaStream) {
    for value in stream.get_tracks().iter() {
        if let Ok(track) = value.dyn_into::<MediaStreamTrack>() {
            track.stop();
        }
    }
}

fn preview_element() -> Option<HtmlVideoElement> {
    web_sys::window()?
        .document()?
        .get_element_by_id("camera-preview")?
        .dyn_into()
        .ok()
}

fn close_audio(audio: &AudioContext) {
    if audio.state() != AudioContextState::Closed {
        audio.close().ok();
    }
}

fn detach_video(video: &HtmlVideoElement, stream: &MediaStream) {
    // A cancelled async connection must not detach a newer stream.
    if video
        .src_object()
        .is_some_and(|current| current.id() == stream.id())
    {
        video.pause().ok();
        video.set_src_object(None);
    }
}

fn merge_constraints(mut base: Value, change: &Value) -> Value {
    if !base.is_object() {
        base = json!({});
    }
    let mut controls = serde_json::Map::new();
    if let Some(advanced) = base["advanced"].as_array() {
        for entry in advanced {
            if let Some(values) = entry.as_object() {
                controls.extend(values.clone());
            }
        }
    }
    controls.extend(change.as_object().unwrap().clone());
    for (mode, manual_value) in [
        ("focusMode", "focusDistance"),
        ("exposureMode", "exposureTime"),
    ] {
        if change
            .get(mode)
            .is_some_and(|v| v.as_str() != Some("manual"))
        {
            controls.remove(manual_value);
        }
    }
    base["advanced"] = json!([controls]);
    base
}

fn js_value(value: &Value) -> Result<JsValue, JsValue> {
    js_sys::JSON::parse(&value.to_string())
}

fn read_method(track: &MediaStreamTrack, name: &str) -> Value {
    let result = Reflect::get(track, &name.into())
        .and_then(|m| m.dyn_into::<Function>())
        .and_then(|m| m.call0(track));
    result
        .ok()
        .and_then(|v| serde_wasm_bindgen::from_value(v).ok())
        .unwrap_or(Value::Null)
}

fn camera_state(track: &MediaStreamTrack) -> CameraState {
    CameraState {
        settings: read_method(track, "getSettings"),
        capabilities: read_method(track, "getCapabilities"),
    }
}

type FrameMeasurement = (Option<f64>, u32, u32, u32, u32);

fn measure_frame(session: &Session) -> Result<FrameMeasurement, JsValue> {
    let (width, height) = (session.video.video_width(), session.video.video_height());
    let (rw, rh) = (width.min(512), height.min(512));
    if rw < 3 || rh < 3 {
        return Ok((None, width, height, rw, rh));
    }
    let canvas = session.canvas.as_ref().unwrap();
    if canvas.width() != rw {
        canvas.set_width(rw);
    }
    if canvas.height() != rh {
        canvas.set_height(rh);
    }
    let context = session.pixels.as_ref().unwrap();
    context.draw_image_with_html_video_element_and_sw_and_sh_and_dx_and_dy_and_dw_and_dh(
        &session.video,
        ((width - rw) / 2) as f64,
        ((height - rh) / 2) as f64,
        rw as f64,
        rh as f64,
        0.0,
        0.0,
        rw as f64,
        rh as f64,
    )?;
    let pixels = context
        .get_image_data(0.0, 0.0, rw as f64, rh as f64)?
        .data();
    Ok((
        laplacian_variance(&pixels.0, rw as usize, rh as usize),
        width,
        height,
        rw,
        rh,
    ))
}

pub fn error_text(error: JsValue) -> String {
    let name = Reflect::get(&error, &"name".into())
        .ok()
        .and_then(|v| v.as_string())
        .unwrap_or_default();
    let detail = Reflect::get(&error, &"message".into())
        .ok()
        .and_then(|v| v.as_string())
        .or_else(|| error.as_string())
        .unwrap_or_else(|| format!("{error:?}"));
    match name.as_str() {
        "NotAllowedError" => "Camera or microphone permission was denied. Allow access in the browser's site permissions, then reconnect.".into(),
        "NotFoundError" => "No matching camera or microphone was found. Connect both devices, refresh the list, and try again.".into(),
        "NotReadableError" => "A device could not be opened. Close other apps using it and reconnect.".into(),
        "OverconstrainedError" => format!("The selected device or setting is unavailable. Choose another device or a lower resolution/frame rate. {detail}"),
        _ => if name.is_empty() { detail } else { format!("{name}: {detail}") },
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn controls_preserve_stream_preferences_and_other_manual_controls() {
        let initial = json!({"width":{"ideal":3840},"frameRate":{"ideal":15},"advanced":[{"focusMode":"manual","focusDistance":2.0}]});
        let exposure = merge_constraints(
            initial.clone(),
            &json!({"exposureMode":"manual","exposureTime":100.0}),
        );
        assert_eq!(exposure["width"], initial["width"]);
        assert_eq!(exposure["frameRate"], initial["frameRate"]);
        assert_eq!(exposure["advanced"][0]["focusDistance"], 2.0);
        let auto = merge_constraints(exposure, &json!({"focusMode":"continuous"}));
        assert!(auto["advanced"][0].get("focusDistance").is_none());
        assert_eq!(auto["advanced"][0]["exposureTime"], 100.0);
    }

    #[test]
    fn manual_controls_require_real_capabilities_and_readback() {
        let mut camera = CameraState {
            settings: json!({"focusMode":"continuous"}),
            capabilities: json!({"focusMode":["continuous","manual"], "focusDistance":{"min":0,"max":10,"step":0.1}}),
        };
        assert!(!camera.can_lock("focusMode", "focusDistance"));
        camera.settings["focusDistance"] = json!(2.5);
        assert!(camera.can_lock("focusMode", "focusDistance"));
        assert_eq!(camera.range("focusDistance"), Some((0.0, 10.0, 0.1)));
        assert!(camera.modes("exposureMode").is_empty());
    }
}
