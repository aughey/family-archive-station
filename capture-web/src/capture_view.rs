use gloo_events::{EventListener, EventListenerOptions};
use leptos::prelude::*;
use wasm_bindgen::JsCast;

use crate::{
    capture::{CaptureController, CaptureState, PageView},
    media::Snapshot,
};

pub type CaptureHandle = StoredValue<CaptureController, LocalStorage>;

pub fn install_keys(
    capture: CaptureHandle,
    state: RwSignal<CaptureState>,
    landscape: RwSignal<u16>,
    portrait: RwSignal<u16>,
) -> EventListener {
    EventListener::new_with_options(
        &web_sys::window().unwrap(),
        "keydown",
        EventListenerOptions::enable_prevent_default(),
        move |event| {
            let Some(key) = event.dyn_ref::<web_sys::KeyboardEvent>() else {
                return;
            };
            if key.repeat()
                || key.is_composing()
                || key.ctrl_key()
                || key.alt_key()
                || key.meta_key()
                || !state.get_untracked().active
            {
                return;
            }
            if key
                .target()
                .and_then(|t| t.dyn_into::<web_sys::Element>().ok())
                .and_then(|e| {
                    e.closest("input, textarea, select, [contenteditable]")
                        .ok()
                        .flatten()
                })
                .is_some()
            {
                return;
            }
            let action = match key.code().as_str() {
                "Numpad0" | "Digit0" => 0,
                "Numpad1" | "Digit1" => 1,
                "Numpad2" | "Digit2" => 2,
                _ => return,
            };
            key.prevent_default();
            capture.with_value(|c| match action {
                0 => c.new_document(),
                1 => c.capture(landscape.get_untracked(), key.time_stamp()),
                _ => c.capture(portrait.get_untracked(), key.time_stamp()),
            });
        },
    )
}

#[component]
pub fn CollectionBar(
    capture: CaptureHandle,
    state: RwSignal<CaptureState>,
    media: RwSignal<Snapshot>,
    landscape: RwSignal<u16>,
    portrait: RwSignal<u16>,
) -> impl IntoView {
    let name = RwSignal::new(String::new());
    view! {
        <div class="collection-bar" aria-label="Capture session">
            <form class="collection-start" hidden=move || state.get().active || state.get().busy
                on:submit=move |event| { event.prevent_default(); capture.with_value(|c| c.start(name.get_untracked())); }>
                <label class="sr-only" for="collection-name">"Collection/container name"</label>
                <input id="collection-name" type="text" placeholder="box1-folder3" maxlength="300" autocomplete="off"
                    prop:value=move || name.get() on:input=move |ev| name.set(event_target_value(&ev)) />
                <button type="submit" disabled=move || { !media.get().connected || !state.get().loaded || state.get().saving > 0 || state.get().failed > 0 }>"Start collection"</button>
            </form>
            <div class="collection-current" hidden=move || !state.get().active && !state.get().busy>
                <span class="collection-name" title=move || state.get().collection_name>{move || state.get().collection_name}</span>
                <strong data-testid="current-page">{move || { let s = state.get(); format!("Doc {} · Page {}", s.document_number, s.page_number) }}</strong>
                <span class="recording" class:on=move || state.get().recording>{move || if state.get().recording { "● Audio REC" } else { "Saving…" }}</span>
                <button type="button" class="small" disabled=move || !state.get().active on:click=move |_| capture.with_value(|c| c.finish())>"Finish session"</button>
            </div>
            <div class="capture-actions">
                <button type="button" disabled=move || { let s = state.get(); !s.active || s.collecting || s.saving >= 2 || s.failed > 0 }
                    on:click=move |_| capture.with_value(|c| c.new_document())>"0 New document"</button>
                <button type="button" disabled=move || !state.get().ready
                    on:click=move |ev| capture.with_value(|c| c.capture(landscape.get_untracked(), ev.time_stamp()))>"1 Landscape"</button>
                <button type="button" disabled=move || !state.get().ready
                    on:click=move |ev| capture.with_value(|c| c.capture(portrait.get_untracked(), ev.time_stamp()))>"2 Portrait"</button>
            </div>
            <span class="capture-status" role="status">{move || state.get().status}</span>
        </div>
    }
}

#[component]
pub fn CapturedPages(capture: CaptureHandle, state: RwSignal<CaptureState>) -> impl IntoView {
    view! {
        <section class="captured-pages" hidden=move || state.get().pages.is_empty() aria-label="Captured pages in current document">
            <For each=move || state.get().pages key=|p| (p.id.clone(), p.status.clone(), p.thumbnail.clone(), p.upload_state.clone())
                children=move |page| view! { <PageCard capture page /> } />
        </section>
    }
}

#[component]
fn PageCard(capture: CaptureHandle, page: PageView) -> impl IntoView {
    let id = page.id.clone();
    let saved = matches!(page.status.as_str(), "ready" | "incomplete");
    let status = match page.status.as_str() {
        "ready" => match page.upload_state.as_str() {
            "uploaded" => "Stored on network",
            "uploading" => "Uploading…",
            "failed" => "Upload failed · local copy kept",
            _ => "Saved locally · queued",
        },
        "incomplete" => "Incomplete · retained locally",
        "local_save_failed" => "Local save failed",
        _ => "Saving locally…",
    };
    view! {
        <article class="page-card" data-page-id=page.id data-status=page.status>
            <div class="page-image">
                <img src=page.thumbnail.clone() hidden=page.thumbnail.is_empty() alt=format!("Captured page {}", page.page_number) />
                <span hidden=!page.thumbnail.is_empty()>"Saving…"</span>
                <b>{format!("Page {}", page.page_number)}</b>
            </div>
            <span class="page-info">{format!("{} images · {:.1}s audio", page.image_count, page.audio_seconds)}</span>
            <span class="page-save-state" title=page.warnings.join(" · ")>{status}</span>
            <div class="page-card-actions">
                <a href=page.audio_url.clone() hidden=page.audio_url.is_empty() target="_blank" rel="noopener">"Audio"</a>
                <button type="button" class="small" disabled=!saved aria-label=format!("Delete page {}", page.page_number)
                    on:click=move |_| capture.with_value(|c| c.delete(&id))>"Delete"</button>
            </div>
        </article>
    }
}

#[component]
pub fn LocalQueue(capture: CaptureHandle, state: RwSignal<CaptureState>) -> impl IntoView {
    view! {
        <section class="local-queue" aria-label="Local capture queue">
            <h2>"Local capture queue"</h2>
            <p class="quiet" data-testid="local-queue">{move || { let s = state.get(); format!("{} saved pages · {} queued · {:.1} MiB", s.local_pages, s.queued_pages, s.bytes / 1048576.0) }}</p>
            <p class="quiet">{move || { let s = state.get(); format!("{} uploading · {} on network · {} upload failed", s.uploading_pages, s.uploaded_pages, s.upload_failed_pages) }}</p>
            <p class="hint">"Uploads are not configured. Saved images and narration stay in this browser, including earlier documents and sessions."</p>
            <p class="hint">{move || { let s = state.get(); format!("{} unfinished page checkpoint(s) · {} saving · {} failed", s.draft_pages, s.saving, s.failed) }}</p>
            <p class="hint">{move || if state.get().persistent { "Persistent browser storage granted." } else { "Browser-managed local storage. Keep this browser's site data until uploads are available." }}</p>
            <button type="button" hidden=move || state.get().failed == 0 disabled=move || { state.get().saving > 0 }
                on:click=move |_| capture.with_value(|c| c.retry())>"Retry local saves"</button>
        </section>
    }
}

#[component]
pub fn RotationSettings(
    state: RwSignal<CaptureState>,
    landscape: RwSignal<u16>,
    portrait: RwSignal<u16>,
) -> impl IntoView {
    view! {
        <fieldset disabled=move || state.get().active || state.get().busy>
            <legend>"Capture orientation"</legend>
            <label for="landscape-rotation">"Landscape rotation"</label>
            <select id="landscape-rotation" prop:value=move || landscape.get().to_string()
                on:change=move |ev| landscape.set(event_target_value(&ev).parse().unwrap_or(0))>
                <option value="0">"Default landscape"</option><option value="180">"Landscape upside down (180°)"</option>
            </select>
            <label for="portrait-rotation">"Portrait rotation"</label>
            <select id="portrait-rotation" prop:value=move || portrait.get().to_string()
                on:change=move |ev| portrait.set(event_target_value(&ev).parse().unwrap_or(90))>
                <option value="90">"90° clockwise"</option><option value="270">"90° counterclockwise"</option>
            </select>
            <p class="hint">"All three PNGs rotate together. Keypad 0 starts a document; 1 and 2 capture and advance the page. Held keys do not repeat. Typing in fields does not trigger captures."</p>
        </fieldset>
    }
}
