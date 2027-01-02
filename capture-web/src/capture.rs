//! Acquisition identities and UI state in Rust. Browser-native frame surfaces,
//! MediaRecorder and IndexedDB transactions live behind the wasm-bindgen adapter.
use std::{cell::RefCell, rc::Rc};

use leptos::prelude::*;
use serde::{Deserialize, Serialize};
use wasm_bindgen::{JsCast, prelude::*};
use wasm_bindgen_futures::{JsFuture, spawn_local};

use crate::media::{MediaController, error_text};

#[wasm_bindgen(module = "/src/capture_io.js")]
extern "C" {
    type CaptureIO;
    #[wasm_bindgen(constructor)]
    fn new(callback: &js_sys::Function) -> CaptureIO;
    #[wasm_bindgen(method)]
    fn initialize(this: &CaptureIO) -> js_sys::Promise;
    #[wasm_bindgen(method)]
    fn start(this: &CaptureIO, stream: &web_sys::MediaStream, page: &JsValue) -> js_sys::Promise;
    #[wasm_bindgen(method, catch)]
    fn capture(
        this: &CaptureIO,
        next: &JsValue,
        rotation: u16,
        event_time: f64,
    ) -> Result<(), JsValue>;
    #[wasm_bindgen(method, catch, js_name = newDocument)]
    fn new_document(this: &CaptureIO, next: &JsValue) -> Result<(), JsValue>;
    #[wasm_bindgen(method)]
    fn finish(this: &CaptureIO, reason: &str);
    #[wasm_bindgen(method, js_name = deletePage)]
    fn delete_page(this: &CaptureIO, id: &str) -> js_sys::Promise;
    #[wasm_bindgen(method)]
    fn retry(this: &CaptureIO) -> js_sys::Promise;
    #[wasm_bindgen(method)]
    fn dispose(this: &CaptureIO);
    #[wasm_bindgen(js_name = newCaptureId)]
    fn new_id() -> String;
}

#[derive(Clone, Serialize, Debug, PartialEq)]
pub struct PageIdentity {
    pub schema_version: u32,
    pub processing_version: String,
    pub collection_name: String,
    pub session_id: String,
    pub document_number: u32,
    pub page_number: u32,
    pub id: String,
}

impl PageIdentity {
    fn at(name: String, session: String, document: u32, page: u32) -> Self {
        Self {
            schema_version: 1,
            processing_version: "browser-capture-v1".into(),
            collection_name: name,
            id: format!("{session}/document-{document:06}/page-{page:06}"),
            session_id: session,
            document_number: document,
            page_number: page,
        }
    }
    fn next_page(&self) -> Self {
        Self::at(
            self.collection_name.clone(),
            self.session_id.clone(),
            self.document_number,
            self.page_number + 1,
        )
    }
    fn next_document(&self) -> Self {
        Self::at(
            self.collection_name.clone(),
            self.session_id.clone(),
            self.document_number + 1,
            1,
        )
    }
}

#[derive(Clone, Default, Deserialize)]
#[serde(default)]
pub struct PageView {
    pub id: String,
    pub page_number: u32,
    pub thumbnail: String,
    pub audio_url: String,
    pub status: String,
    pub upload_state: String,
    pub image_count: usize,
    pub audio_seconds: f64,
    pub warnings: Vec<String>,
}

#[derive(Clone, Default, Deserialize)]
#[serde(default)]
pub struct CaptureState {
    pub loaded: bool,
    pub active: bool,
    pub busy: bool,
    pub ready: bool,
    pub recording: bool,
    pub collecting: bool,
    pub saving: usize,
    pub failed: usize,
    pub local_pages: usize,
    pub queued_pages: usize,
    pub uploading_pages: usize,
    pub uploaded_pages: usize,
    pub upload_failed_pages: usize,
    pub draft_pages: usize,
    pub bytes: f64,
    pub persistent: bool,
    pub collection_name: String,
    pub session_id: String,
    pub document_number: u32,
    pub page_number: u32,
    pub status: String,
    pub error: String,
    pub pages: Vec<PageView>,
}

struct Inner {
    io: CaptureIO,
    plan: Option<PageIdentity>,
    _callback: Closure<dyn FnMut(JsValue)>,
}

#[derive(Clone)]
pub struct CaptureController {
    inner: Rc<RefCell<Inner>>,
    media: MediaController,
    pub state: RwSignal<CaptureState>,
}

impl CaptureController {
    pub fn new(media: MediaController) -> Self {
        let state = RwSignal::new(CaptureState::default());
        let callback = Closure::wrap(Box::new(move |value| {
            if let Ok(snapshot) = serde_wasm_bindgen::from_value::<CaptureState>(value) {
                state.set(snapshot);
            }
        }) as Box<dyn FnMut(JsValue)>);
        let io = CaptureIO::new(callback.as_ref().unchecked_ref());
        let this = Self {
            inner: Rc::new(RefCell::new(Inner {
                io,
                plan: None,
                _callback: callback,
            })),
            media: media.clone(),
            state,
        };
        let weak = Rc::downgrade(&this.inner);
        media.on_disconnect(Rc::new(move || {
            if let Some(inner) = weak.upgrade() {
                inner.borrow().io.finish("devices-disconnected");
            }
        }));
        let promise = this.inner.borrow().io.initialize();
        let controller = this.clone();
        spawn_local(async move {
            if let Err(e) = JsFuture::from(promise).await {
                controller.error(e);
            }
        });
        this
    }

    pub fn start(&self, name: String) {
        if name.trim().is_empty() {
            self.error(JsValue::from_str("Enter a collection/container name."));
            return;
        }
        let Some(stream) = self.media.stream() else {
            self.error(JsValue::from_str("Connect camera and microphone first."));
            return;
        };
        let plan = PageIdentity::at(name.trim().into(), format!("session-{}", new_id()), 1, 1);
        let value = serde_wasm_bindgen::to_value(&plan).unwrap();
        let promise = self.inner.borrow().io.start(&stream, &value);
        let this = self.clone();
        spawn_local(async move {
            match JsFuture::from(promise).await {
                Ok(_) => this.inner.borrow_mut().plan = Some(plan),
                Err(e) => this.error(e),
            }
        });
    }

    pub fn capture(&self, rotation: u16, event_time: f64) {
        let next = self
            .inner
            .borrow()
            .plan
            .as_ref()
            .map(PageIdentity::next_page);
        let Some(next) = next else {
            return;
        };
        let result = self.inner.borrow().io.capture(
            &serde_wasm_bindgen::to_value(&next).unwrap(),
            rotation,
            event_time,
        );
        match result {
            Ok(()) => self.inner.borrow_mut().plan = Some(next),
            Err(e) => self.error(e),
        }
    }

    pub fn new_document(&self) {
        let next = self
            .inner
            .borrow()
            .plan
            .as_ref()
            .map(PageIdentity::next_document);
        let Some(next) = next else {
            return;
        };
        let result = self
            .inner
            .borrow()
            .io
            .new_document(&serde_wasm_bindgen::to_value(&next).unwrap());
        match result {
            Ok(()) => self.inner.borrow_mut().plan = Some(next),
            Err(e) => self.error(e),
        }
    }

    pub fn finish(&self) {
        self.inner.borrow().io.finish("user-finished");
    }
    pub fn delete(&self, id: &str) {
        self.run(self.inner.borrow().io.delete_page(id));
    }
    pub fn retry(&self) {
        self.run(self.inner.borrow().io.retry());
    }
    fn run(&self, promise: js_sys::Promise) {
        let this = self.clone();
        spawn_local(async move {
            if let Err(e) = JsFuture::from(promise).await {
                this.error(e);
            }
        });
    }
    fn error(&self, error: JsValue) {
        self.state.update(|s| s.error = error_text(error));
    }
    pub fn dispose(&self) {
        self.inner.borrow().io.dispose();
    }
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn names_are_labels_and_session_identity_never_comes_from_a_path() {
        let p = PageIdentity::at("box1/folder.3-notes".into(), "session-a".into(), 1, 1);
        assert_eq!(p.collection_name, "box1/folder.3-notes");
        assert_eq!(p.id, "session-a/document-000001/page-000001");
        assert_ne!(
            p.id,
            PageIdentity::at(p.collection_name.clone(), "session-b".into(), 1, 1).id
        );
    }
    #[test]
    fn page_and_document_sequences_do_not_depend_on_saved_or_deleted_pages() {
        let p = PageIdentity::at("box1-folder3".into(), "session-a".into(), 1, 1);
        let after_two_captures = p.next_page().next_page();
        assert_eq!(after_two_captures.page_number, 3);
        let doc = after_two_captures.next_document();
        assert_eq!((doc.document_number, doc.page_number), (2, 1));
    }
}
