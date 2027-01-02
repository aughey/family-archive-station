mod app;
mod capture;
mod capture_view;
mod focus;
mod media;

fn main() {
    console_error_panic_hook::set_once();
    leptos::mount::mount_to_body(app::App);
}
