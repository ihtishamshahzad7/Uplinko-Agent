//! What stays on this computer: the server address (not secret) in a file, and the session in the Windows Credential Manager.
//! No password, no network record and no document is ever written to the disk.
use std::fs;
use std::io::Write;
use std::path::{Path, PathBuf};
use std::sync::Mutex;

use serde::{Deserialize, Serialize};

const SERVICE: &str = "Uplinko Agent Client";

#[derive(Serialize, Deserialize, Clone, Default, Debug, PartialEq)]
pub struct Connection {
    pub url: String,
    /// SHA-256 of a certificate that the user confirmed. Empty when Windows trusts the certificate by itself.
    #[serde(default)]
    pub pin: Option<String>,
}

#[derive(Serialize, Deserialize, Clone)]
pub struct Session {
    pub token: String,
    pub expires_at: i64,
}

// Never print a token, not even by accident in a debug message.
impl std::fmt::Debug for Session {
    fn fmt(&self, f: &mut std::fmt::Formatter<'_>) -> std::fmt::Result {
        write!(f, "Session {{ token: [hidden], expires_at: {} }}", self.expires_at)
    }
}

pub fn read_connection(dir: &Path) -> Option<Connection> {
    let c: Connection = serde_json::from_slice(&fs::read(dir.join("connection.json")).ok()?).ok()?;
    crate::net::origin(&c.url).ok()?;
    Some(c)
}

pub fn write_connection(dir: &Path, c: Option<&Connection>) -> Result<(), String> {
    let (file, tmp) = (dir.join("connection.json"), dir.join("connection.json.new"));
    let fail = |_| "The address of the server could not be saved on this computer".to_string();
    match c {
        Some(c) => {
            fs::create_dir_all(dir).map_err(fail)?;
            fs::write(&tmp, serde_json::to_vec_pretty(c).unwrap_or_default()).map_err(fail)?;
            fs::rename(&tmp, &file).map_err(fail)
        }
        None if file.exists() => fs::remove_file(&file).map_err(fail),
        None => Ok(()),
    }
}

fn entry(url: &str) -> Option<keyring::Entry> {
    keyring::Entry::new(SERVICE, url).ok()
}

pub fn now() -> i64 {
    time::OffsetDateTime::now_utc().unix_timestamp()
}

pub fn read_session(url: &str) -> Option<Session> {
    let s: Session = serde_json::from_slice(&entry(url)?.get_secret().ok()?).ok()?;
    if s.expires_at <= now() {
        forget_session(url);
        return None;
    }
    Some(s)
}

/// False if the secure store refused; the session then lives in memory only.
pub fn write_session(url: &str, s: &Session) -> bool {
    entry(url).is_some_and(|e| e.set_secret(&serde_json::to_vec(s).unwrap_or_default()).is_ok())
}

pub fn forget_session(url: &str) {
    if let Some(e) = entry(url) {
        let _ = e.delete_credential();
    }
}

/// A short technical log for support: time, method, path without its query, result and duration. No content, no addresses typed in searches.
pub struct Log {
    file: PathBuf,
    lock: Mutex<()>,
}

impl Log {
    pub fn new(dir: &Path) -> Self {
        Self { file: dir.join("client.log"), lock: Mutex::new(()) }
    }

    pub fn path(&self) -> String {
        self.file.display().to_string()
    }

    pub fn line(&self, method: &str, path: &str, result: &str, ms: u128) {
        let _g = self.lock.lock();
        if fs::metadata(&self.file).is_ok_and(|m| m.len() > 1_000_000) {
            let _ = fs::rename(&self.file, self.file.with_extension("old.log"));
        }
        if let Some(d) = self.file.parent() {
            let _ = fs::create_dir_all(d);
        }
        let t = time::OffsetDateTime::now_utc().replace_nanosecond(0).ok().and_then(|t| t.format(&time::format_description::well_known::Rfc3339).ok()).unwrap_or_default();
        let clean: String = path.split('?').next().unwrap_or("").chars().filter(|c| !c.is_control()).take(200).collect();
        if let Ok(mut f) = fs::OpenOptions::new().create(true).append(true).open(&self.file) {
            let _ = writeln!(f, "{t} {method} {clean} {result} {ms}ms");
        }
    }
}
