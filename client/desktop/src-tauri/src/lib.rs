use std::path::PathBuf;
use std::sync::atomic::{AtomicBool, AtomicU32, AtomicU64, Ordering};
use std::sync::Mutex;
use std::time::Instant;

use uplinko_client_core::net::{self, Answer, Call, Cookie, Failure, Http, Probe};
use serde::Serialize;
use serde_json::{json, Value};
use uplinko_client_core::store::{self, Connection, Log, Session};
use uplinko_client_core::update::{self, Release, Source};
use uplinko_client_core::{key_ok, safe_name};
use tauri::{ipc, AppHandle, Manager, State};
use tauri_plugin_dialog::{DialogExt, MessageDialogButtons, MessageDialogKind};

struct Inner {
    connection: Option<Connection>,
    http: Option<Http>,
    session: Option<Session>,
    stored: bool,
}

struct Core {
    dir: PathBuf,
    inner: Mutex<Inner>,
    pending: AtomicU32,
    updating: AtomicBool,
    progress: AtomicU64,
    log: Log,
}

#[derive(Serialize)]
struct Status {
    url: Option<String>,
    pin: Option<String>,
    signed_in: bool,
    /// Seconds since 1970, or nothing without a session.
    expires_at: Option<i64>,
    /// Whether the session survives a restart of the program.
    stored: bool,
    version: &'static str,
    log: String,
}

#[derive(Serialize)]
struct Reply {
    status: u16,
    data: Value,
}

impl From<Failure> for Reply {
    fn from(f: Failure) -> Self {
        Reply { status: 0, data: json!({"detail": f.detail, "kind": f.kind}) }
    }
}

impl Core {
    fn load(dir: PathBuf) -> Self {
        let connection = store::read_connection(&dir);
        let http = connection.as_ref().and_then(|c| Http::new(net::origin(&c.url).ok()?, c.pin.clone()).ok());
        let session = connection.as_ref().and_then(|c| store::read_session(&c.url));
        Self { log: Log::new(&dir), dir, pending: AtomicU32::new(0), updating: AtomicBool::new(false), progress: AtomicU64::new(0), inner: Mutex::new(Inner { connection, http, stored: session.is_some(), session }) }
    }

    fn status(&self) -> Status {
        let i = self.inner.lock().unwrap();
        Status { url: i.connection.as_ref().map(|c| c.url.clone()), pin: i.connection.as_ref().and_then(|c| c.pin.clone()), signed_in: i.session.is_some(),
                 expires_at: i.session.as_ref().map(|s| s.expires_at), stored: i.stored, version: env!("CARGO_PKG_VERSION"), log: self.log.path() }
    }

    fn drop_session(&self) {
        let mut i = self.inner.lock().unwrap();
        if let Some(c) = &i.connection {
            store::forget_session(&c.url);
        }
        i.session = None;
        i.stored = false;
    }

    async fn call(&self, c: Call<'_>) -> Result<Answer, Failure> {
        let (http, token) = {
            let i = self.inner.lock().unwrap();
            (i.http.clone(), i.session.as_ref().map(|s| s.token.clone()))
        };
        let http = http.ok_or(Failure { kind: "refused", detail: "Connect to a server first".into() })?;
        let (method, path, start) = (c.method.to_string(), c.path.to_string(), Instant::now());
        let r = http.send(c, token.as_deref()).await;
        self.log.line(&method, &path, &r.as_ref().map(|a| a.status.to_string()).unwrap_or_else(|f| f.kind.to_string()), start.elapsed().as_millis());
        let a = r?;
        match &a.cookie {
            Some(Cookie::Set { token, seconds }) => {
                let s = Session { token: token.clone(), expires_at: store::now() + seconds };
                let mut i = self.inner.lock().unwrap();
                i.stored = i.connection.as_ref().is_some_and(|c| store::write_session(&c.url, &s));
                i.session = Some(s);
            }
            Some(Cookie::Cleared) => self.drop_session(),
            // The session that was used has ended. A newer one, made in the meantime, stays.
            None if a.status == 401 && path != "/auth/login" && self.inner.lock().unwrap().session.as_ref().map(|s| &s.token) == token.as_ref() => self.drop_session(),
            None => {}
        }
        Ok(a)
    }
}

fn reply(r: Result<Answer, Failure>) -> Reply {
    match r {
        Ok(a) if a.body.is_empty() => Reply { status: a.status, data: Value::Null },
        Ok(a) => match serde_json::from_slice(&a.body) {
            Ok(data) => Reply { status: a.status, data },
            // An error page of a proxy, for example. Its text is not shown.
            Err(_) if a.status >= 400 => Reply { status: a.status, data: Value::Null },
            Err(_) => Failure { kind: "answer", detail: "The server sent an answer that this program does not understand".into() }.into(),
        },
        Err(f) => f.into(),
    }
}

#[tauri::command]
fn status(core: State<'_, Core>) -> Status {
    core.status()
}

#[tauri::command]
async fn probe(url: String, core: State<'_, Core>) -> Result<Probe, String> {
    // A server that was confirmed before is judged by the confirmed certificate.
    let pin = {
        let i = core.inner.lock().unwrap();
        let same = |c: &&Connection| net::origin(&url).is_ok_and(|u| u.as_str().trim_end_matches('/') == c.url);
        i.connection.as_ref().filter(same).and_then(|c| c.pin.clone())
    };
    let p = net::probe(&url, pin).await?;
    core.log.line("TEST", "/health", if p.healthy { "ok" } else { "failed" }, 0);
    Ok(p)
}

/// `fingerprint` is given only after the user compared it and confirmed.
#[tauri::command]
async fn connect(url: String, fingerprint: Option<String>, core: State<'_, Core>) -> Result<Probe, String> {
    let p = net::probe(&url, fingerprint.clone()).await?;
    if !p.healthy {
        return Err(if p.problem.is_empty() { "The server is not ready".into() } else { p.problem });
    }
    let c = Connection { url: p.url.clone(), pin: fingerprint };
    let http = Http::new(net::origin(&c.url)?, c.pin.clone())?;
    store::write_connection(&core.dir, Some(&c))?;
    let other = core.inner.lock().unwrap().connection.as_ref().is_some_and(|o| o.url != c.url);
    if other {
        core.drop_session(); // a session belongs to one server and is never sent to another
    }
    let session = if other { None } else { core.inner.lock().unwrap().session.clone() }.or_else(|| store::read_session(&c.url));
    let mut i = core.inner.lock().unwrap();
    i.stored = session.is_some();
    i.session = session;
    i.http = Some(http);
    i.connection = Some(c);
    Ok(p)
}

#[tauri::command]
fn disconnect(core: State<'_, Core>) -> Result<(), String> {
    core.drop_session();
    store::write_connection(&core.dir, None)?;
    let mut i = core.inner.lock().unwrap();
    i.http = None;
    i.connection = None;
    Ok(())
}

#[tauri::command]
async fn api(method: String, path: String, body: Option<Value>, key: Option<String>, seen: Option<u64>, core: State<'_, Core>) -> Result<Reply, ()> {
    let body = body.map(|b| serde_json::to_vec(&b).unwrap_or_default());
    Ok(reply(core.call(Call { method: &method, path: &path, body, content_type: None, key: key.as_deref().filter(|k| key_ok(k)), seen }).await))
}

/// The body arrives as raw bytes: a multipart form that the page has already put together.
#[tauri::command]
async fn upload(request: ipc::Request<'_>, core: State<'_, Core>) -> Result<Reply, ()> {
    let header = |n: &str| request.headers().get(n).and_then(|v| v.to_str().ok()).unwrap_or("").to_string();
    let (path, key, kind) = (header("x-path"), header("x-key"), header("x-type"));
    let ipc::InvokeBody::Raw(bytes) = request.body() else {
        return Ok(Failure { kind: "refused", detail: "The file could not be read".into() }.into());
    };
    if !kind.starts_with("multipart/form-data; boundary=") {
        return Ok(Failure { kind: "refused", detail: "The file could not be read".into() }.into());
    }
    Ok(reply(core.call(Call { method: "POST", path: &path, body: Some(bytes.clone()), content_type: Some(&kind), key: Some(key.as_str()).filter(|k| key_ok(k)), seen: None }).await))
}

/// Saves a document where the user says. Returns the path, or nothing if the user cancelled.
#[tauri::command]
async fn download(path: String, name: String, app: AppHandle, core: State<'_, Core>) -> Result<Option<String>, String> {
    let name = safe_name(&name);
    let to = match std::env::var_os("UPLINKO_TEST_DOWNLOADS").filter(|_| cfg!(debug_assertions)) {
        Some(d) => Some(PathBuf::from(d).join(&name)),
        None => {
            let (tx, rx) = std::sync::mpsc::channel();
            app.dialog().file().set_file_name(&name).save_file(move |f| drop(tx.send(f)));
            tauri::async_runtime::spawn_blocking(move || rx.recv().ok().flatten()).await.ok().flatten().and_then(|f| f.into_path().ok())
        }
    };
    let Some(to) = to else { return Ok(None) };
    let a = core.call(Call { method: "GET", path: &path, body: None, content_type: None, key: None, seen: None }).await.map_err(|f| f.detail)?;
    if a.status != 200 {
        return Err(serde_json::from_slice::<Value>(&a.body).ok().and_then(|v| v["detail"].as_str().map(str::to_string)).unwrap_or(format!("The file could not be loaded ({})", a.status)));
    }
    std::fs::write(&to, &a.body).map_err(|_| "The file could not be written there".to_string())?;
    Ok(Some(to.display().to_string()))
}

/// How many uploads have not reached the server yet. They live in memory only, so closing the program asks first.
#[tauri::command]
fn pending(count: u32, core: State<'_, Core>) {
    core.pending.store(count, Ordering::Relaxed);
}

/// An alert arrived. The task bar button blinks until the window is opened; nothing leaves this computer.
#[tauri::command]
fn attention(window: tauri::WebviewWindow) {
    if !window.is_focused().unwrap_or(false) {
        let _ = window.request_user_attention(Some(tauri::UserAttentionType::Critical));
    }
}

/// Where updates come from. The debug build of the automated tests may name a server of its own; the product cannot.
fn source() -> Source {
    match std::env::var("UPLINKO_TEST_RELEASES").ok().filter(|_| cfg!(debug_assertions)) {
        Some(f) => {
            let v = std::fs::read_to_string(f).unwrap_or("https://127.0.0.1:9".into());
            let (url, pin) = v.split_once('|').unwrap_or((&v, ""));
            Source { api: format!("{url}/releases"), files: format!("{url}/download"), pin: Some(pin.to_string()) }
        }
        None => Source::default(),
    }
}

/// The newer version on GitHub, or nothing if this one is the newest.
#[tauri::command]
async fn update_check(core: State<'_, Core>) -> Result<Option<Release>, String> {
    let r = update::newest(&source(), env!("CARGO_PKG_VERSION")).await;
    core.log.line("UPDATE", "/check", match &r { Ok(Some(v)) => &v.version, Ok(None) => "newest", Err(_) => "failed" }, 0);
    r
}

/// Bytes that are loaded so far.
#[tauri::command]
fn update_progress(core: State<'_, Core>) -> u64 {
    core.progress.load(Ordering::Relaxed)
}

/// Loads the installer, checks it, starts it and closes this program. The installer starts the new version by itself.
#[tauri::command]
async fn update_install(version: String, app: AppHandle, core: State<'_, Core>) -> Result<(), String> {
    if core.pending.load(Ordering::Relaxed) > 0 {
        return Err("Uploads are still running. Update when they are finished.".into());
    }
    if core.updating.swap(true, Ordering::SeqCst) {
        return Err("The update is running already".into());
    }
    core.progress.store(0, Ordering::Relaxed);
    let r = install(&version, &core).await;
    core.updating.store(false, Ordering::SeqCst);
    core.log.line("UPDATE", "/install", if r.is_ok() { "started" } else { "failed" }, 0);
    r?;
    app.exit(0);
    Ok(())
}

async fn install(version: &str, core: &Core) -> Result<(), String> {
    let newest = update::newest(&source(), env!("CARGO_PKG_VERSION")).await?.ok_or("This program is already the newest version")?;
    if newest.version != version {
        return Err(format!("Version {} has been published in the meantime. Check again.", newest.version));
    }
    let data = update::fetch(&source(), version, &core.progress).await?;
    let dir = std::env::temp_dir().join(format!("uplinko-update-{}-{}", std::process::id(), store::now()));
    std::fs::create_dir(&dir).map_err(|_| "The update could not be written to the temporary folder".to_string())?;
    let file = dir.join(update::installer(version));
    std::fs::write(&file, data).map_err(|_| "The update could not be written to the temporary folder".to_string())?;
    if let Some(note) = std::env::var_os("UPLINKO_TEST_UPDATE").filter(|_| cfg!(debug_assertions)) {
        return std::fs::write(note, file.display().to_string()).map_err(|e| e.to_string());
    }
    if !cfg!(windows) {
        return Err("The installer is a Windows program".into());
    }
    // Shows only its progress, keeps the settings, and starts the new version at the end.
    std::process::Command::new(&file).args(["/P", "/R", "/UPDATE"]).spawn().map_err(|_| "Windows did not start the installer. A security program may have stopped it.".to_string())?;
    Ok(())
}

fn config_dir() -> Option<PathBuf> {
    // The same place that Tauri uses for this identifier.
    let base = if cfg!(windows) { std::env::var_os("APPDATA").map(PathBuf::from) } else {
        std::env::var_os("XDG_CONFIG_HOME").map(PathBuf::from).or_else(|| std::env::var_os("HOME").map(|h| PathBuf::from(h).join(".config")))
    };
    base.map(|b| b.join("com.dadadevourer.uplinko-agent-client"))
}

pub fn forget_session() {
    if let Some(c) = config_dir().and_then(|d| store::read_connection(&d)) {
        store::forget_session(&c.url);
    }
}

pub fn run() {
    let _ = uplinko_client_core::net::VERSION.set(env!("CARGO_PKG_VERSION"));
    tauri::Builder::default()
        .plugin(tauri_plugin_single_instance::init(|app, _, _| {
            if let Some(w) = app.get_webview_window("main") {
                let _ = w.unminimize();
                let _ = w.set_focus();
            }
        }))
        .plugin(tauri_plugin_dialog::init())
        .setup(|app| {
            let dir = app.path().app_config_dir()?;
            app.manage(Core::load(dir));
            Ok(())
        })
        .on_window_event(|w, e| {
            if let tauri::WindowEvent::CloseRequested { api, .. } = e {
                let n = w.state::<Core>().pending.load(Ordering::Relaxed);
                if n > 0 {
                    api.prevent_close();
                    let w2 = w.clone();
                    let text = if n == 1 { "One upload has not reached the server yet.".to_string() } else { format!("{n} uploads have not reached the server yet.") };
                    w.dialog().message(format!("{text} If you close the program now, you will have to upload it again."))
                        .title("Close Uplinko Agent Client?").kind(MessageDialogKind::Warning)
                        .buttons(MessageDialogButtons::OkCancelCustom("Close anyway".into(), "Keep open".into()))
                        .show(move |yes| if yes { let _ = w2.destroy(); });
                }
            }
        })
        .invoke_handler(tauri::generate_handler![status, probe, connect, disconnect, api, upload, download, pending, attention, update_check, update_progress, update_install])
        .run(tauri::generate_context!())
        .expect("the window could not be opened");
}
