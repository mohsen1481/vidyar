//! Vidyar desktop shell.
//!
//! Starts the bundled processing engine (`engine/vidyar-engine[.exe]`, built with PyInstaller) on a free
//! localhost port with a random token, hands port + token to the UI, and stops the engine on exit.
//! In development (no bundled engine) it runs `python ../../engine/run_engine.py` instead.

use std::net::TcpListener;
use std::path::PathBuf;
use std::process::{Child, Command, Stdio};
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

use tauri::{Manager, RunEvent};

struct Engine {
    port: u16,
    token: String,
    child: Mutex<Option<Child>>,
    error: Mutex<Option<String>>,
}

#[derive(serde::Serialize)]
struct EngineInfo {
    port: u16,
    token: String,
    error: Option<String>,
}

#[tauri::command]
fn engine_info(state: tauri::State<'_, Engine>) -> EngineInfo {
    // report if the engine process died
    let mut err = state.error.lock().unwrap().clone();
    if err.is_none() {
        if let Some(child) = state.child.lock().unwrap().as_mut() {
            if let Ok(Some(status)) = child.try_wait() {
                err = Some(format!("موتور پردازش متوقف شد (کد {status}). گزارش: پوشه Vidyar/logs"));
            }
        }
    }
    EngineInfo { port: state.port, token: state.token.clone(), error: err }
}

fn free_port() -> u16 {
    TcpListener::bind("127.0.0.1:0")
        .ok()
        .and_then(|l| l.local_addr().ok())
        .map(|a| a.port())
        .unwrap_or(48765)
}

fn random_token() -> String {
    let nanos = SystemTime::now().duration_since(UNIX_EPOCH).map(|d| d.as_nanos()).unwrap_or(0);
    let pid = std::process::id() as u128;
    let mut x = nanos ^ (pid << 64) ^ 0x9E37_79B9_7F4A_7C15_F39C_C060_5CED_C834;
    let mut out = String::with_capacity(32);
    for _ in 0..32 {
        // xorshift
        x ^= x << 13;
        x ^= x >> 7;
        x ^= x << 17;
        out.push(char::from_digit((x % 16) as u32, 16).unwrap());
    }
    out
}

fn engine_command(app: &tauri::AppHandle) -> Option<(PathBuf, Vec<String>)> {
    let exe = if cfg!(windows) { "vidyar-engine.exe" } else { "vidyar-engine" };
    if let Ok(res) = app.path().resource_dir() {
        let candidates = [res.join("engine").join(exe), res.join("engine-bin").join(exe)];
        for c in candidates.iter() {
            if c.exists() {
                return Some((c.clone(), vec![]));
            }
        }
    }
    // development: run the Python engine from the repository
    let script = PathBuf::from(env!("CARGO_MANIFEST_DIR")).join("..").join("..").join("engine").join("run_engine.py");
    if script.exists() {
        let py = std::env::var("VIDYAR_PYTHON").unwrap_or_else(|_| if cfg!(windows) { "python".into() } else { "python3".into() });
        return Some((PathBuf::from(py), vec![script.to_string_lossy().to_string()]));
    }
    None
}

fn start_engine(app: &tauri::AppHandle, port: u16, token: &str) -> Result<Child, String> {
    let (program, mut args) = engine_command(app).ok_or_else(|| "فایل موتور پردازش پیدا نشد؛ برنامه را دوباره نصب کنید.".to_string())?;
    args.extend([
        "--port".to_string(),
        port.to_string(),
        "--token".to_string(),
        token.to_string(),
        "--parent-pid".to_string(),
        std::process::id().to_string(),
    ]);
    let mut cmd = Command::new(&program);
    cmd.args(&args).stdin(Stdio::null()).stdout(Stdio::null()).stderr(Stdio::null());
    if let Some(dir) = program.parent() {
        if dir.as_os_str().len() > 0 && dir.exists() {
            cmd.current_dir(dir);
        }
    }
    #[cfg(windows)]
    {
        use std::os::windows::process::CommandExt;
        const CREATE_NO_WINDOW: u32 = 0x0800_0000;
        cmd.creation_flags(CREATE_NO_WINDOW);
    }
    cmd.spawn().map_err(|e| format!("اجرای موتور پردازش ناموفق بود: {e}"))
}

#[cfg_attr(mobile, tauri::mobile_entry_point)]
pub fn run() {
    let port = free_port();
    let token = random_token();
    tauri::Builder::default()
        .plugin(tauri_plugin_dialog::init())
        .plugin(tauri_plugin_opener::init())
        .manage(Engine { port, token: token.clone(), child: Mutex::new(None), error: Mutex::new(None) })
        .setup(move |app| {
            let handle = app.handle().clone();
            let state = app.state::<Engine>();
            match start_engine(&handle, port, &token) {
                Ok(child) => *state.child.lock().unwrap() = Some(child),
                Err(e) => *state.error.lock().unwrap() = Some(e),
            }
            Ok(())
        })
        .invoke_handler(tauri::generate_handler![engine_info])
        .build(tauri::generate_context!())
        .expect("error while building Vidyar")
        .run(|app, event| {
            if let RunEvent::Exit = event {
                let state = app.state::<Engine>();
                let mut guard = state.child.lock().unwrap();
                if let Some(child) = guard.as_mut() {
                    let _ = child.kill();
                    let _ = child.wait();
                }
                *guard = None;
            }
        });
}
