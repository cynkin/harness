// The cuse desktop shell: start the frozen server (resources/server/cuse-server.exe) with
// `--no-window --parent-pid <our pid>`, wait for its ready line {"port", "token"}, and open one
// window on http://127.0.0.1:<port>/?token=<token>. The window has no Windows frame: the page
// draws its own title bar, and its only Tauri IPC is capabilities/main.json (move, minimize,
// maximize, close its own window). It may navigate only within that origin; other links open
// in the default browser.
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

fn ask_box(text: &str) -> bool {
    use windows_sys::Win32::UI::WindowsAndMessaging::{MessageBoxW, IDYES, MB_ICONQUESTION, MB_YESNO};
    let (t, c) = (wide(text), wide("cuse update"));
    unsafe { MessageBoxW(std::ptr::null_mut(), t.as_ptr(), c.as_ptr(), MB_YESNO | MB_ICONQUESTION) == IDYES }
}

// Updates (docs/designs/next-features.md, 10): at start and once a day, read
// https://updates.cynkin.in/cuse/latest.json. The update is verified against the public key in
// tauri.conf.json (the private key stays with the owner); a tampered file is refused by the
// plugin. The person is asked first; sessions and settings in %APPDATA%\cuse are untouched.
fn watch_updates(handle: tauri::AppHandle) {
    use tauri_plugin_updater::UpdaterExt;
    tauri::async_runtime::spawn(async move {
        loop {
            if let Ok(updater) = handle.updater() {
                if let Ok(Some(update)) = updater.check().await {
                    let q = format!(
                        "cuse {} is available (you have {}). Install it now? cuse restarts; your sessions and settings stay.",
                        update.version, update.current_version
                    );
                    if ask_box(&q) {
                        kill(&mut handle.state::<Server>().0.lock().unwrap());
                        if update.download_and_install(|_, _| {}, || {}).await.is_ok() {
                            handle.restart();
                        }
                        error_box("The update could not be installed. cuse will try again tomorrow.");
                    }
                }
            }
            tokio_sleep(Duration::from_secs(24 * 3600)).await;
        }
    });
}

async fn tokio_sleep(d: Duration) {
    let _ = tauri::async_runtime::spawn_blocking(move || std::thread::sleep(d)).await;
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
fn start_server(exe: PathBuf, log: PathBuf) -> Result<(Child, u16, String), String> {
    if let Some(dir) = log.parent() {
        let _ = std::fs::create_dir_all(dir);
    }
    let stderr = std::fs::File::create(&log)
        .map(Stdio::from)
        .unwrap_or_else(|_| Stdio::null());
    let mut child = Command::new(&exe)
        .args(["--no-window", "--parent-pid", &std::process::id().to_string()])
        .stdin(Stdio::null())
        .stdout(Stdio::piped())
        .stderr(stderr)
        .creation_flags(CREATE_NO_WINDOW)
        .spawn()
        .map_err(|e| format!("The cuse server could not be started ({}): {e}", exe.display()))?;

    let stdout = child.stdout.take().expect("piped stdout");
    let (tx, rx) = mpsc::channel();
    std::thread::spawn(move || {
        for line in BufReader::new(stdout).lines().map_while(Result::ok) {
            if let Ok(v) = serde_json::from_str::<serde_json::Value>(line.trim()) {
                if let (Some(port), Some(token)) = (v["port"].as_u64(), v["token"].as_str()) {
                    let _ = tx.send((port as u16, token.to_string()));
                    break;
                }
            }
        }
        // Keep reading so the server never blocks on a full pipe.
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
        .setup(|app| {
            let exe = app.path().resource_dir()?.join("server").join("cuse-server.exe");
            let log = app.path().app_log_dir()?.join("server.log");
            let (child, port, token) = match start_server(exe, log) {
                Ok(v) => v,
                Err(msg) => {
                    error_box(&msg);
                    std::process::exit(1);
                }
            };
            *app.state::<Server>().0.lock().unwrap() = Some(child);

            let origin = format!("http://127.0.0.1:{port}");
            let url: Url = format!("{origin}/?token={token}").parse()?;
            WebviewWindowBuilder::new(app, "main", WebviewUrl::External(url))
                .title("cuse")
                .inner_size(1280.0, 820.0)
                .min_inner_size(640.0, 480.0)
                .decorations(false)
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
            // Without a real public key yet the updater stays off; the app itself still starts.
            if app.handle().plugin(tauri_plugin_updater::Builder::new().build()).is_ok() {
                watch_updates(app.handle().clone());
            }
            Ok(())
        })
        .build(tauri::generate_context!())
        .expect("error while building the cuse shell");

    // The window's close (its own title bar's X, Alt+F4) quits cuse: there is no tray icon, so a
    // hidden window would leave cuse.exe and its server running with no way to quit.
    app.run(|handle, event| match event {
        RunEvent::WindowEvent { event: tauri::WindowEvent::CloseRequested { .. }, .. } => {
            kill(&mut handle.state::<Server>().0.lock().unwrap());
            handle.exit(0);
        }
        RunEvent::Exit => kill(&mut handle.state::<Server>().0.lock().unwrap()),
        _ => {}
    });
}
