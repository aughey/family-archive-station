use leptos::prelude::*;
use serde_json::json;

use crate::capture::CaptureController;
use crate::capture_view::{
    CapturedPages, CollectionBar, LocalQueue, RotationSettings, install_keys,
};
use crate::media::{ConnectOptions, MediaController, Snapshot};

type MediaHandle = StoredValue<MediaController, LocalStorage>;

#[component]
pub fn App() -> impl IntoView {
    let media = StoredValue::new_local(MediaController::new());
    let state = media.with_value(|m| m.state);
    let capture = StoredValue::new_local(CaptureController::new(media.get_value()));
    let capture_state = capture.with_value(|c| c.state);
    let landscape = RwSignal::new(0_u16);
    let portrait = RwSignal::new(90_u16);
    let keys = StoredValue::new_local(Some(install_keys(
        capture,
        capture_state,
        landscape,
        portrait,
    )));
    let device_list = Memo::new(move |_| state.with(|s| s.devices.clone()));
    let settings_open = RwSignal::new(true);
    let camera = RwSignal::new(String::new());
    let microphone = RwSignal::new(String::new());
    let resolution = RwSignal::new("largest".to_owned());
    let width = RwSignal::new("1920".to_owned());
    let height = RwSignal::new("1080".to_owned());
    let fps = RwSignal::new("15".to_owned());
    on_cleanup(move || {
        keys.update_value(|k| {
            k.take();
        });
        capture.with_value(|c| c.dispose());
        media.with_value(|m| m.dispose());
    });

    let connect = move |_| {
        let size = resolution.get_untracked();
        let (w, h) = match size.as_str() {
            "1080" => (1920, 1080),
            "4k" => (3840, 2160),
            _ => (
                width.get_untracked().parse().unwrap_or(0),
                height.get_untracked().parse().unwrap_or(0),
            ),
        };
        media.with_value(|m| {
            m.connect(ConnectOptions {
                camera: camera.get_untracked(),
                microphone: microphone.get_untracked(),
                largest: size == "largest",
                width: w,
                height: h,
                fps: fps.get_untracked().parse().unwrap_or(f64::NAN),
            })
        });
    };

    view! {
        <div class="station">
            <header class="station-header">
                <div class="identity">
                    <span class="brand">"Family Archive"</span>
                    <h1>"Capture station"</h1>
                </div>
                <div class="header-actions">
                    <span class="badge">"Local prototype"</span>
                    <button type="button" aria-expanded=move || settings_open.get()
                        aria-controls="device-settings" on:click=move |_| settings_open.update(|v| *v = !*v)>
                        {move || if settings_open.get() { "Hide settings" } else { "Devices & settings" }}
                    </button>
                </div>
            </header>

            <main class="workspace" class:with-settings=move || settings_open.get() aria-label="Capture workspace">
                <section class="capture-stage" aria-labelledby="stage-title">
                    <div class="stage-heading">
                        <h2 id="stage-title">"Camera workspace"</h2>
                        <span class="stage-status" class:live=move || state.get().connected>
                            {move || { let s = state.get(); if s.busy { "Requesting devices…".into() } else if s.connected { s.video_status } else { "Not connected".into() } }}
                        </span>
                    </div>
                    <CollectionBar capture state=capture_state media=state landscape portrait />
                    <div class="preview" class:has-video=move || state.get().connected>
                        <video id="camera-preview" autoplay muted playsinline aria-label="Live camera preview"></video>
                        <svg class="focus-overlay" aria-label="Center focus measurement area" aria-hidden=move || !state.get().connected
                            viewBox=move || { let s = state.get(); format!("0 0 {} {}", s.frame_width.max(1), s.frame_height.max(1)) }>
                            <rect x=move || { let s = state.get(); (s.frame_width - s.roi_width) / 2 }
                                y=move || { let s = state.get(); (s.frame_height - s.roi_height) / 2 }
                                width=move || state.get().roi_width height=move || state.get().roi_height />
                        </svg>
                        <div class="stage-placeholder" hidden=move || state.get().connected>
                            <div class="viewfinder" aria-hidden="true"></div>
                            <p>"Connect your camera and microphone"</p>
                            <span>"Choose devices in settings, then allow access when your browser asks."</span>
                        </div>
                    </div>
                    <div class="preview-caption">
                        <span>{move || { let s = state.get(); if s.connected { format!("{} · {} × {} · {} fps negotiated", s.camera_label, s.camera.settings["width"], s.camera.settings["height"], s.camera.settings["frameRate"].as_f64().map(|v| format!("{v:.1}")).unwrap_or("unknown".into())) } else { "Connect devices to begin".into() } }}</span>
                    </div>
                    <div class="monitor-strip">
                        <section class="focus-monitor" aria-label="Focus calibration">
                            <div class="monitor-heading"><h2>"Focus"</h2><button type="button" class="small" disabled=move || !state.get().connected on:click=move |_| media.with_value(|m| m.reset_peak())>"Reset peak"</button></div>
                            <div class="focus-reading"><strong data-testid="focus-score">{move || number(state.get().focus)}</strong><span>"Laplacian variance"</span></div>
                            <p class="quiet">{move || { let s = state.get(); format!("Peak {} · {} × {} center pixels", number(s.focus_peak), s.roi_width, s.roi_height) }}</p>
                            <p class="hint">"Higher is sharper. Keep the target, lighting and exposure fixed."</p>
                            <p class="error-text" hidden=move || state.get().focus_error.is_empty()>{move || state.get().focus_error}</p>
                        </section>
                        <section class="audio-monitor" aria-label="Microphone monitor">
                            <div class="monitor-heading"><h2>"Microphone"</h2><span class="quiet">{move || state.get().peak.map(|p| if p >= -1.0 { "CLIPPING" } else { "" }).unwrap_or("")}</span></div>
                            <div class="vu" role="meter" aria-label="Microphone RMS level" aria-valuemin="-60" aria-valuemax="0"
                                aria-valuenow=move || state.get().rms.unwrap_or(-60.0).clamp(-60.0, 0.0)
                                aria-valuetext=move || state.get().rms.map(|n| format!("{n:.1} dBFS RMS")).unwrap_or("No audio signal available".into())>
                                <div class="vu-fill" style:width=move || format!("{}%", (state.get().rms.unwrap_or(-60.0) + 60.0).clamp(0.0, 60.0) / 60.0 * 100.0)></div>
                                <div class="vu-peak" style:left=move || format!("{}%", (state.get().peak.unwrap_or(-60.0) + 60.0).clamp(0.0, 60.0) / 60.0 * 100.0)></div>
                            </div>
                            <div class="vu-scale"><span>"−60"</span><span>"−30"</span><span>"0 dBFS"</span></div>
                            <p class="quiet" data-testid="audio-reading">{move || { let s = state.get(); format!("RMS {} · Peak {} dBFS", number(s.rms), number(s.peak)) }}</p>
                            <p class="hint">{move || { let s = state.get(); if s.connected { format!("{} · {}", s.microphone_label, s.audio_status) } else { "Microphone not connected".into() } }}</p>
                            <button type="button" class="small" hidden=move || !state.get().connected || state.get().rms.is_some() on:click=move |_| media.with_value(|m| m.resume_audio())>"Resume audio meter"</button>
                        </section>
                    </div>
                    <CapturedPages capture state=capture_state />
                </section>

                <aside id="device-settings" class="settings-panel" hidden=move || !settings_open.get() aria-label="Device settings">
                    <div class="panel-heading"><h2>"Devices & settings"</h2><button type="button" class="small" on:click=move |_| settings_open.set(false)>"Close"</button></div>
                    <p class="hint">"Connect opens the browser permission prompt. Device names may appear only after access is granted."</p>
                    <fieldset disabled=move || state.get().busy || capture_state.get().active || capture_state.get().busy>
                        <legend>"Sources"</legend>
                        <label for="camera-device">"Camera"</label>
                        <select id="camera-device" prop:value=move || camera.get() on:change=move |ev| camera.set(event_target_value(&ev))>
                            <option value="">"System default camera"</option>
                            {move || device_list.get().into_iter().filter(|d| d.camera && !d.id.is_empty()).map(|d| view! { <option value=d.id.clone() selected=move || camera.get() == d.id>{d.label}</option> }).collect_view()}
                        </select>
                        <label for="microphone-device">"Microphone"</label>
                        <select id="microphone-device" prop:value=move || microphone.get() on:change=move |ev| microphone.set(event_target_value(&ev))>
                            <option value="">"System default microphone"</option>
                            {move || device_list.get().into_iter().filter(|d| !d.camera && !d.id.is_empty()).map(|d| view! { <option value=d.id.clone() selected=move || microphone.get() == d.id>{d.label}</option> }).collect_view()}
                        </select>
                        <button type="button" class="small" on:click=move |_| media.with_value(|m| m.refresh_devices())>"Refresh devices"</button>
                        <label for="resolution">"Preferred resolution"</label>
                        <select id="resolution" prop:value=move || resolution.get() on:change=move |ev| resolution.set(event_target_value(&ev))>
                            <option value="largest">"Largest available"</option>
                            <option value="4k">"3840 × 2160 (4K)"</option>
                            <option value="1080">"1920 × 1080"</option>
                            <option value="custom">"Custom"</option>
                        </select>
                        <div class="dimension-fields" hidden=move || resolution.get() != "custom">
                            <label>"Width"<input type="number" min="16" max="16384" step="1" prop:value=move || width.get() on:input=move |ev| width.set(event_target_value(&ev)) /></label>
                            <label>"Height"<input type="number" min="16" max="16384" step="1" prop:value=move || height.get() on:input=move |ev| height.set(event_target_value(&ev)) /></label>
                        </div>
                        <label for="frame-rate">"Preferred frame rate (fps)"</label>
                        <input id="frame-rate" type="number" min="0.5" max="120" step="0.5" prop:value=move || fps.get() on:input=move |ev| fps.set(event_target_value(&ev)) />
                        <p class="hint">"These are preferences. The preview reports the negotiated result. Largest available favors native resolution; the browser may choose a different size or rate."</p>
                        <button type="button" class="primary" on:click=connect>{move || if state.get().connected { "Reconnect with these settings" } else { "Connect devices" }}</button>
                    </fieldset>
                    <button type="button" class="disconnect" disabled=move || !state.get().connected && !state.get().busy on:click=move |_| media.with_value(|m| m.disconnect())>{move || if state.get().busy { "Cancel connection" } else { "Disconnect devices" }}</button>
                    <p class="hint" hidden=move || !state.get().busy>"Waiting for permission. Cancel stops any stream returned later; dismiss the browser prompt separately if it stays open."</p>

                    <RotationSettings state=capture_state landscape portrait />
                    <LocalQueue capture state=capture_state />

                    <fieldset disabled=move || !state.get().connected || state.get().controls_busy>
                        <legend>"Camera controls"</legend>
                        <p class="hint">"Only settings exposed by this camera and browser are available. Values shown below are read back from the device."</p>
                        <ModeControl media state key="focusMode" title="Focus mode" />
                        <button type="button" class="small" disabled=move || !state.get().camera.can_lock("focusMode", "focusDistance") on:click=move |_| media.with_value(|m| m.lock("focusMode", "focusDistance"))>"Lock current focus"</button>
                        <NumericControl media state key="focusDistance" title="Focus distance" mode="focusMode" />
                        <ModeControl media state key="exposureMode" title="Exposure mode" />
                        <button type="button" class="small" disabled=move || !state.get().camera.can_lock("exposureMode", "exposureTime") on:click=move |_| media.with_value(|m| m.lock("exposureMode", "exposureTime"))>"Lock current exposure"</button>
                        <NumericControl media state key="exposureTime" title="Exposure time (100 µs units)" mode="exposureMode" />
                        <NumericControl media state key="exposureCompensation" title="Exposure compensation (EV)" mode="auto-exposure" />
                        <p class="hint">"Lock needs manual mode and a reported current value. An automatic camera may stop hunting only if its driver exposes these controls."</p>
                    </fieldset>
                    <details hidden=move || !state.get().connected>
                        <summary>"Reported device information"</summary>
                        <p class="hint">{move || state.get().audio_settings}</p>
                        <pre>{move || serde_json::to_string_pretty(&json!({"settings": state.get().camera.settings, "capabilities": state.get().camera.capabilities})).unwrap_or_default()}</pre>
                    </details>
                </aside>
            </main>
            <div class="messages">
                <p class="error-banner" role="alert" hidden=move || capture_state.get().error.is_empty()>{move || capture_state.get().error}</p>
                <p class="error-banner" role="alert" hidden=move || state.get().error.is_empty()>{move || state.get().error}</p>
                <p class="notice" role="status" hidden=move || { let s = state.get(); s.notice.is_empty() || (capture_state.get().active && s.notice.starts_with("Devices connected · start")) }>{move || state.get().notice}</p>
            </div>
            <footer class="station-footer" aria-label="Station status">
                <span class="runtime-status"><span class="status-dot" class:active=move || state.get().connected aria-hidden="true"></span>{move || if state.get().connected { "Devices connected" } else { "Browser app ready" }}</span>
                <span>{move || { let s = capture_state.get(); if s.uploaded_pages > 0 || s.uploading_pages > 0 { format!("{} queued · {} uploading · {} on network", s.queued_pages, s.uploading_pages, s.uploaded_pages) } else if s.local_pages > 0 { format!("{} queued · uploads off", s.queued_pages) } else { "Uploads disabled".into() } }}</span>
            </footer>
        </div>
    }
}

#[component]
fn ModeControl(
    media: MediaHandle,
    state: RwSignal<Snapshot>,
    key: &'static str,
    title: &'static str,
) -> impl IntoView {
    // Include operation state so even an ignored request restores the select
    // to device readback after the user has changed its DOM value.
    let camera_state = Memo::new(move |_| state.with(|s| (s.camera.clone(), s.controls_busy)));
    view! {
        <label for=key>{title}</label>
        <select id=key disabled=move || camera_state.get().0.modes(key).is_empty()
            prop:value=move || camera_state.get().0.mode(key)
            on:change=move |ev| { let value = event_target_value(&ev); media.with_value(|m| m.apply(json!({key: value}))); }>
            <option value="" disabled>{move || if camera_state.get().0.modes(key).is_empty() { "Not exposed by device/browser" } else { "Current mode not reported" }}</option>
            {move || { let camera = camera_state.get().0; camera.modes(key).into_iter().map(|mode| {
                let selected = camera.mode(key) == mode;
                view! { <option value=mode.clone() selected=selected>{mode.clone()}</option> }
            }).collect_view() }}
        </select>
    }
}

#[component]
fn NumericControl(
    media: MediaHandle,
    state: RwSignal<Snapshot>,
    key: &'static str,
    title: &'static str,
    mode: &'static str,
) -> impl IntoView {
    let camera_state = Memo::new(move |_| state.with(|s| (s.camera.clone(), s.controls_busy)));
    let available = move || {
        let c = camera_state.get().0;
        c.range(key).is_some()
            && if mode == "auto-exposure" {
                matches!(
                    c.mode("exposureMode").as_str(),
                    "continuous" | "single-shot"
                )
            } else {
                mode.is_empty() || c.mode(mode) == "manual"
            }
    };
    view! {
        <label for=key>{title}<span class="control-value">{move || camera_state.get().0.number(key).map(|n| format!("{n:.3}")).unwrap_or("Unavailable".into())}</span></label>
        <input id=key type="range" disabled=move || !available()
            min=move || camera_state.get().0.range(key).map(|r| r.0).unwrap_or(0.0)
            max=move || camera_state.get().0.range(key).map(|r| r.1).unwrap_or(1.0)
            step=move || camera_state.get().0.range(key).map(|r| r.2).unwrap_or(0.01)
            prop:value=move || { let c = camera_state.get().0; c.number(key).unwrap_or_else(|| c.range(key).map(|r| r.0).unwrap_or(0.0)) }
            on:change=move |ev| {
                if let Ok(value) = event_target_value(&ev).parse::<f64>() {
                    media.with_value(|m| m.apply(json!({key: value})));
                }
            } />
    }
}

fn number(value: Option<f64>) -> String {
    value
        .map(|n| {
            if n <= -119.9 {
                "−∞".into()
            } else {
                format!("{n:.1}")
            }
        })
        .unwrap_or("—".into())
}
