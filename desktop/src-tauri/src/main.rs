// The cuse desktop shell: start the frozen server (resources/server/cuse-server.exe) with
// `--no-window --header-token-only --parent-pid <our pid>`, wait for its ready line {"port",
// "token"}, and open one window on http://127.0.0.1:<port>/. The token is in no URL (WebView2
// keeps URLs in its History and Cache on disk): an initialization script hands it to the page
// (token_script), the page sends it as a header, and the server refuses it in a query. WebView2's
// history and cache are cleared at each start (clear_traces). The window has no Windows frame: the page
// draws its own title bar, and its only Tauri IPC is capabilities/main.json (move, minimize,
// maximize, close its own window). It may navigate only within that origin; other links open
// in the default browser. A second, hidden window is the floating approval (build_overlay); its
// only IPC is capabilities/approval.json (two events).
#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

use std::io::{BufRead, BufReader};
use std::os::windows::process::CommandExt;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::{mpsc, Mutex};
use std::time::Duration;

use tauri::{Manager, RunEvent, Url, WebviewUrl, WebviewWindowBuilder};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;
const READY_TIMEOUT: Duration = Duration::from_secs(30);

struct Server(Mutex<Option<Child>>);

fn wide(s: &str) -> Vec<u16> {
    s.encode_utf16().chain(std::iter::once(0)).collect()
}

fn error_box(text: &str) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{MessageBoxW, MB_ICONERROR, MB_OK};
    let (t, c) = (wide(text), wide("cuse"));
    unsafe { MessageBoxW(std::ptr::null_mut(), t.as_ptr(), c.as_ptr(), MB_OK | MB_ICONERROR) };
}

// Updates (docs/designs/distribution.md, "Updates"): the server reads the manifest and the page
// shows a banner, or a blocking screen for a required update. "Update now" in the page emits
// cuse-update-now; this installs it. The download is verified against the public key in
// tauri.conf.json (the private key stays with the owner); a tampered file is refused.
fn install_on_request(handle: tauri::AppHandle) {
    use tauri::Listener;
    let h = handle.clone();
    handle.listen("cuse-update-now", move |_| {
        let handle = h.clone();
        tauri::async_runtime::spawn(async move {
            use tauri_plugin_updater::UpdaterExt;
            let update = match handle.updater() {
                Ok(u) => u.check().await,
                Err(e) => Err(e),
            };
            match update {
                Ok(Some(update)) => {
                    kill(&mut handle.state::<Server>().0.lock().unwrap());
                    if update.download_and_install(|_, _| {}, || {}).await.is_ok() {
                        handle.restart();
                    }
                    error_box("The update could not be installed. Start cuse again to retry.");
                    handle.exit(1);
                }
                Ok(None) => error_box("No update was found to install. Try again later."),
                Err(e) => error_box(&format!("The update could not be checked: {e}")),
            }
        });
    });
}

// The floating approval (docs/designs/app-v4.md, section 7 and Safety). A second window, made
// hidden at start so it can show within 300 ms: overlay.html from the same server, 360 x 120,
// always on top, out of the taskbar and Alt+Tab, never activated (WS_EX_NOACTIVATE: a key the
// person is typing elsewhere never lands in it), and left out of screen captures
// (WDA_EXCLUDEFROMCAPTURE: the agent's screenshots never show it to aim at). Its page says
// "cuse-overlay-want" true while a run has an open request; it is shown while that is so and the
// main window is not in front, and hidden otherwise. "cuse-overlay-front" (a click on the card's
// body) brings the main window to the front. Answers go from the page to POST /api/requests/{rid},
// as from the main window: this shell never answers anything.
const OVERLAY: &str = "approval";
const OVERLAY_W: f64 = 360.0;
const OVERLAY_H: f64 = 120.0;
const OVERLAY_GAP: f64 = 16.0;

#[derive(Default)]
struct OverlayState {
    wants: bool,
    main_focused: bool,
    shown: bool,
    pinned: Option<(i32, i32, i32, i32)>, // where the shell put it (x, y, w, h): it stays there
}

struct Overlay(Mutex<OverlayState>);

fn hwnd_of(w: &tauri::WebviewWindow) -> Option<windows_sys::Win32::Foundation::HWND> {
    w.hwnd().ok().map(|h| h.0 as windows_sys::Win32::Foundation::HWND)
}

/// The script WebView2 runs before the page's own (main frame only): it hands the token to the
/// page as window.__CUSE_TOKEN__ (cuse/app/ui/api.js takes and deletes it), and only on cuse's
/// own origin.
fn token_script(origin: &str, token: &str) -> String {
    let o = serde_json::to_string(origin).unwrap_or_default();
    let t = serde_json::to_string(token).unwrap_or_default();
    format!("if (location.origin === {o}) {{ Object.defineProperty(window, '__CUSE_TOKEN__', \
             {{ value: {t}, configurable: true, writable: true }}); }}")
}

/// WebView2's history and caches for the app's pages, removed at start: an older cuse put the
/// token in URLs, and no page's address needs keeping. Missing files are fine.
fn clear_traces(profile: &std::path::Path, log: Option<&std::path::Path>) {
    for f in ["History", "History-journal", "Visited Links", "Top Sites", "Top Sites-journal",
              "Network Action Predictor", "Network Action Predictor-journal", "Current Session",
              "Last Session", "Current Tabs", "Last Tabs", "Favicons", "Favicons-journal"] {
        trace_gone(&profile.join(f), std::fs::remove_file(profile.join(f)), log);
    }
    for d in ["Cache", "Code Cache", "Sessions", "Sessions_Encrypted", "EdgeSessions", "Service Worker"] {
        trace_gone(&profile.join(d), std::fs::remove_dir_all(profile.join(d)), log);
    }
}

/// A trace that could not be removed (in use, no access) is written to the shell's log
/// (shell.log beside server.log) and to stderr; a missing one is fine.
fn trace_gone(path: &std::path::Path, result: std::io::Result<()>, log: Option<&std::path::Path>) {
    use std::io::Write;
    if let Err(e) = result {
        if e.kind() != std::io::ErrorKind::NotFound {
            let line = format!("cuse: could not remove {}: {e}\n", path.display());
            eprint!("{line}");
            if let Some(log) = log {
                if let Some(dir) = log.parent() {
                    let _ = std::fs::create_dir_all(dir);
                }
                if let Ok(mut f) = std::fs::OpenOptions::new().create(true).append(true).open(log) {
                    let _ = f.write_all(line.as_bytes());
                }
            }
        }
    }
}

fn build_overlay(app: &tauri::App, origin: &str, token: &str, port: u16)
                 -> Result<(), Box<dyn std::error::Error>> {
    let url: Url = format!("{origin}/overlay.html").parse()?;
    let w = WebviewWindowBuilder::new(app, OVERLAY, WebviewUrl::External(url))
        .initialization_script(&token_script(origin, token))
        .title("cuse approval")
        .inner_size(OVERLAY_W, OVERLAY_H)
        .resizable(false)
        .maximizable(false)
        .minimizable(false)
        .decorations(false)
        .always_on_top(true)
        .skip_taskbar(true)
        .visible(false)
        .focused(false)
        .content_protected(true)
        .on_navigation(move |u: &Url| {
            u.scheme() == "http" && u.host_str() == Some("127.0.0.1") && u.port() == Some(port)
        })
        .build()?;
    if let Some(h) = hwnd_of(&w) {
        use windows_sys::Win32::UI::WindowsAndMessaging::{
            GetWindowLongPtrW, SetWindowLongPtrW, GWL_EXSTYLE, WS_EX_NOACTIVATE, WS_EX_TOOLWINDOW,
            WS_EX_TOPMOST,
        };
        unsafe {
            let ex = GetWindowLongPtrW(h, GWL_EXSTYLE);
            SetWindowLongPtrW(h, GWL_EXSTYLE,
                              ex | (WS_EX_NOACTIVATE | WS_EX_TOOLWINDOW | WS_EX_TOPMOST) as isize);
        }
    }
    Ok(())
}

/// Show the overlay at the bottom right of the work area of the screen the main window is on,
/// on top, without activating it.
fn show_overlay(handle: &tauri::AppHandle) -> Option<(i32, i32, i32, i32)> {
    use windows_sys::Win32::Graphics::Gdi::{GetMonitorInfoW, MonitorFromWindow, MONITORINFO,
                                            MONITOR_DEFAULTTONEAREST};
    use windows_sys::Win32::UI::HiDpi::GetDpiForWindow;
    use windows_sys::Win32::UI::WindowsAndMessaging::{SetWindowPos, HWND_TOPMOST, SWP_NOACTIVATE,
                                                      SWP_SHOWWINDOW};
    let (Some(main), Some(ov)) = (handle.get_webview_window("main"), handle.get_webview_window(OVERLAY)) else {
        return None;
    };
    let (Some(mh), Some(oh)) = (hwnd_of(&main), hwnd_of(&ov)) else { return None };
    unsafe {
        let mon = MonitorFromWindow(mh, MONITOR_DEFAULTTONEAREST);
        let mut info: MONITORINFO = std::mem::zeroed();
        info.cbSize = std::mem::size_of::<MONITORINFO>() as u32;
        if GetMonitorInfoW(mon, &mut info) == 0 {
            return None;
        }
        let dpi = match GetDpiForWindow(mh) { 0 => 96, d => d } as f64 / 96.0;
        let (w, h, gap) = ((OVERLAY_W * dpi).round() as i32, (OVERLAY_H * dpi).round() as i32,
                           (OVERLAY_GAP * dpi).round() as i32);
        let work = info.rcWork;
        let (x, y) = (work.right - w - gap, work.bottom - h - gap);
        SetWindowPos(oh, HWND_TOPMOST, x, y, w, h, SWP_NOACTIVATE | SWP_SHOWWINDOW);
        Some((x, y, w, h))
    }
}

/// The overlay was moved or resized by someone else (a program could slide it under the pointer
/// so the person's next click lands on Allow): put it back where the shell placed it. The page
/// also takes no press for a moment after any move (ui/ui/gesture.js).
fn repin_overlay(handle: &tauri::AppHandle, now: (i32, i32, i32, i32)) {
    use windows_sys::Win32::UI::WindowsAndMessaging::{SetWindowPos, HWND_TOPMOST, SWP_NOACTIVATE};
    let pinned = {
        let state = handle.state::<Overlay>();
        let s = state.0.lock().unwrap();
        if !s.shown {
            return;
        }
        s.pinned
    };
    let Some(p) = pinned else { return };
    if p == now {
        return;
    }
    if let Some(oh) = handle.get_webview_window(OVERLAY).as_ref().and_then(hwnd_of) {
        unsafe {
            SetWindowPos(oh, HWND_TOPMOST, p.0, p.1, p.2, p.3, SWP_NOACTIVATE);
        }
    }
}

fn sync_overlay(handle: &tauri::AppHandle) {
    let state = handle.state::<Overlay>();
    let mut s = state.0.lock().unwrap();
    let show = s.wants && !s.main_focused;
    if show && !s.shown {
        s.pinned = show_overlay(handle);
    } else if !show && s.shown {
        if let Some(ov) = handle.get_webview_window(OVERLAY) {
            let _ = ov.hide();
        }
    }
    s.shown = show;
}

fn bring_main_to_front(handle: &tauri::AppHandle) {
    if let Some(w) = handle.get_webview_window("main") {
        let _ = w.unminimize();
        let _ = w.show();
        let _ = w.set_focus();
    }
}

fn overlay_events(handle: tauri::AppHandle) {
    use tauri::Listener;
    let h = handle.clone();
    handle.listen("cuse-overlay-want", move |event| {
        let wants = serde_json::from_str::<serde_json::Value>(event.payload())
            .map(|v| v.as_bool().unwrap_or(false))
            .unwrap_or(false);
        h.state::<Overlay>().0.lock().unwrap().wants = wants;
        let h2 = h.clone();
        let _ = h.run_on_main_thread(move || sync_overlay(&h2));
    });
    let h = handle.clone();
    handle.listen("cuse-overlay-front", move |_| {
        let h2 = h.clone();
        let _ = h.run_on_main_thread(move || bring_main_to_front(&h2));
    });
}

fn open_in_browser(url: &Url) {
    if !matches!(url.scheme(), "http" | "https" | "mailto") {
        return;
    }
    use windows_sys::Win32::UI::Shell::ShellExecuteW;
    use windows_sys::Win32::UI::WindowsAndMessaging::SW_SHOWNORMAL;
    let (verb, file) = (wide("open"), wide(url.as_str()));
    unsafe {
        ShellExecuteW(std::ptr::null_mut(), verb.as_ptr(), file.as_ptr(),
                      std::ptr::null(), std::ptr::null(), SW_SHOWNORMAL);
    }
}

fn kill(child: &mut Option<Child>) {
    if let Some(mut c) = child.take() {
        let _ = c.kill();
        let _ = c.wait();
    }
}

/// Start the server, returning the child and its (port, token), or a message for the person.
fn start_server(exe: PathBuf, log: PathBuf, version: &str) -> Result<(Child, u16, String), String> {
    if let Some(dir) = log.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let stderr = std::fs::File::create(&log)
        .map(Stdio::from)
        .unwrap_or_else(|_| Stdio::null());
    let mut child = Command::new(&exe)
        .args(["--no-window", "--header-token-only", "--parent-pid", &std::process::id().to_string()])
        .env("CUSE_APP_VERSION", version)
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(stderr)
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|e| format!("The cuse server could not be started ({}): {e}", exe.display()))?;

    let stdout = child.stdout.take().expect("piped stdout");
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        // After the ready line it keeps reading (and drops what it reads), so the server never
        // blocks on a full pipe.
        let mut ready = false;
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if ready {
                continue;
            }
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(line.trim()) {
                if let (Some(port), Some(token)) = (v["port"].as_u64(), v["token"].as_str()) {
                    let _ = tx.send((port as u16, token.to_string()));
                    ready = true;
                }
            }
        }
    });
    match rx.recv_timeout(READY_TIMEOUT) {
        Ok((port, token)) => Ok((child, port, token)),
        Err(_) => {
            let _ = child.kill();
            Err(format!("The cuse server did not start within 30 seconds.\n\nIts log is at:\n{}",
                        log.display()))
        }
    }
}

fn main() {
    let app = tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _args, _cwd| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.unminimize();
                let _ = w.show();
                let _ = w.set_focus();
            }
        }))
        .manage(Server(Mutex::new(None)))
        .manage(Overlay(Mutex::new(OverlayState { main_focused: true, ..Default::default() })))
        .setup(|app| {
            let exe = app.path().resource_dir()?.join("server").join("cuse-server.exe");
            let log = app.path().app_log_dir()?.join("server.log");
            let version = app.package_info().version.to_string();
            let (child, port, token) = match start_server(exe, log, &version) {
                Ok(v) => v,
                Err(msg) => {
                    error_box(&msg);
                    std::process::exit(1);
                }
            };
            *app.state::<Server>().0.lock().unwrap() = Some(child);

            let origin = format!("http://127.0.0.1:{port}");
            if let Ok(dir) = app.path().app_local_data_dir() {
                let shell_log = app.path().app_log_dir().map(|d| d.join("shell.log")).ok();
                clear_traces(&dir.join("EBWebView").join("Default"), shell_log.as_deref());
            }
            let url: Url = format!("{origin}/").parse()?;
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .initialization_script(&token_script(&origin, &token))
                .title("cuse")
                .inner_size(1280.0, 820.0)
                .min_inner_size(640.0, 480.0)
                .decorations(false)
                // The page colour before the first paint (docs/designs/app-site-design.md, section 6).
                .background_color(tauri::window::Color(12, 10, 14, 255))
                .on_navigation(move |u: &Url| {
                    let same = u.scheme() == "http"
                        && u.host_str() == Some("127.0.0.1")
                        && u.port() == Some(port);
                    if !same {
                        open_in_browser(u);
                    }
                    same
                })
                .build()?;
            // The floating approval: if it cannot be made, cuse still runs, and requests are
            // answered in the main window as before.
            if let Err(e) = build_overlay(app, &origin, &token, port) {
                eprintln!("cuse: the floating approval could not be made: {e}");
            }
            overlay_events(app.handle().clone());
            // Without a real public key yet the updater stays off; the app itself still starts.
            if app.handle().plugin(tauri_plugin_updater::Builder::new().build()).is_ok() {
                install_on_request(app.handle().clone());
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building the cuse shell");

    // The window's close (its own title bar's X, Alt+F4) quits cuse: there is no tray icon, so a
    // hidden window would leave cuse.exe and its server running with no way to quit.
    // The floating approval is never closed (Alt+F4 cannot reach it without the focus, but if it
    // does): it hides, and shows again on the next request.
    app.run(|handle, event| match event {
        RunEvent::WindowEvent { label, event: tauri::WindowEvent::CloseRequested { api, .. }, .. }
            if label == OVERLAY =>
        {
            api.prevent_close();
            if let Some(ov) = handle.get_webview_window(OVERLAY) {
                let _ = ov.hide();
            }
            handle.state::<Overlay>().0.lock().unwrap().shown = false;
        }
        RunEvent::WindowEvent { label, event: tauri::WindowEvent::Moved(_) | tauri::WindowEvent::Resized(_), .. }
            if label == OVERLAY =>
        {
            if let Some(ov) = handle.get_webview_window(OVERLAY) {
                if let (Ok(p), Ok(z)) = (ov.outer_position(), ov.outer_size()) {
                    repin_overlay(handle, (p.x, p.y, z.width as i32, z.height as i32));
                }
            }
        }
        RunEvent::WindowEvent { event: tauri::WindowEvent::CloseRequested { .. }, .. } => {
            kill(&mut handle.state::<Server>().0.lock().unwrap());
            handle.exit(0);
        }
        RunEvent::WindowEvent { label, event: tauri::WindowEvent::Focused(focused), .. }
            if label == "main" =>
        {
            handle.state::<Overlay>().0.lock().unwrap().main_focused = focused;
            sync_overlay(handle);
        }
        RunEvent::Exit => kill(&mut handle.state::<Server>().0.lock().unwrap()),
        _ => {}
    });
}
