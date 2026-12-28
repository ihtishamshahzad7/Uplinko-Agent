//! Updates of this program. It asks one fixed place, the releases of the project on GitHub, and takes only a newer version whose
//! installer has exactly the checksum that the release states. It sends nothing except the request itself.
use std::sync::atomic::{AtomicU64, Ordering};
use std::time::Duration;

use reqwest::{redirect, Client, Response, Url};
use serde::Serialize;

use crate::net::tls;

pub const REPOSITORY: &str = "ihtishamshahzad7/Uplinko-Agent";
const MAX_INSTALLER: usize = 200 * 1024 * 1024;

pub struct Source {
    pub api: String,
    pub files: String,
    /// Only for the automated tests, which have a server of their own. The product trusts what Windows trusts.
    pub pin: Option<String>,
}

impl Default for Source {
    fn default() -> Self {
        Self { api: format!("https://api.github.com/repos/{REPOSITORY}/releases?per_page=40"), files: format!("https://github.com/{REPOSITORY}/releases/download"), pin: None }
    }
}

#[derive(Serialize, Debug, Clone, PartialEq)]
pub struct Release {
    pub version: String,
    pub notes: String,
    pub published: String,
}

/// "1.10.2" as numbers. Anything else, for example a test version, is not an update.
pub fn parts(v: &str) -> Option<[u64; 3]> {
    let p: Vec<_> = v.split('.').collect();
    if p.len() != 3 || p.iter().any(|x| x.is_empty() || x.len() > 6 || !x.bytes().all(|b| b.is_ascii_digit())) {
        return None;
    }
    Some([p[0].parse().ok()?, p[1].parse().ok()?, p[2].parse().ok()?])
}

pub fn installer(version: &str) -> String {
    format!("UplinkoAgentClient-{version}-x64-setup.exe")
}

fn may_follow(u: &Url) -> bool {
    let h = u.host_str().unwrap_or("");
    u.scheme() == "https" && (h == "github.com" || h == "api.github.com" || h.ends_with(".githubusercontent.com"))
}

fn client(s: &Source) -> Result<Client, String> {
    let (config, _) = tls(s.pin.clone())?;
    let test = s.pin.is_some();
    Client::builder().tls_backend_preconfigured(config).https_only(true).user_agent("UplinkoAgentClient").connect_timeout(Duration::from_secs(15))
        .redirect(redirect::Policy::custom(move |a| if a.previous().len() < 6 && (test || may_follow(a.url())) { a.follow() } else { a.stop() }))
        .build().map_err(|e| e.to_string())
}

async fn read(mut r: Response, limit: usize, progress: &AtomicU64) -> Result<Vec<u8>, String> {
    let mut out = Vec::new();
    while let Some(c) = r.chunk().await.map_err(|_| "The download was interrupted. Try again.".to_string())? {
        out.extend_from_slice(&c);
        if out.len() > limit {
            return Err("The file is larger than an update can be, so it was refused".into());
        }
        progress.store(out.len() as u64, Ordering::Relaxed);
    }
    Ok(out)
}

async fn get(c: &Client, url: &str, wait: u64) -> Result<Response, String> {
    let r = c.get(url).timeout(Duration::from_secs(wait)).send().await.map_err(|_| "GitHub cannot be reached from this computer. Check the internet connection.".to_string())?;
    match r.status().as_u16() {
        200 => Ok(r),
        403 | 429 => Err("GitHub allows only a limited number of questions per hour from one address. Try again later.".into()),
        404 => Err("The release or its file was not found on GitHub".into()),
        n => Err(format!("GitHub answered with an error ({n})")),
    }
}

/// The newest release that is complete and newer than this program, or nothing.
pub async fn newest(s: &Source, current: &str) -> Result<Option<Release>, String> {
    let r = get(&client(s)?, &s.api, 20).await?;
    let v: serde_json::Value = serde_json::from_slice(&read(r, 4 * 1024 * 1024, &AtomicU64::new(0)).await?).map_err(|_| "GitHub sent an answer that this program does not understand".to_string())?;
    let have = parts(current).ok_or("This program has no regular version number, so it cannot be updated")?;
    let best = v.as_array().into_iter().flatten().filter(|x| x["draft"] != true && x["prerelease"] != true).filter_map(|x| {
        let version = x["tag_name"].as_str()?.strip_prefix("client-v")?;
        let n = parts(version)?;
        let has = |f: &str| x["assets"].as_array().is_some_and(|a| a.iter().any(|y| y["name"] == f && y["state"] != "starter"));
        (n > have && has(&installer(version)) && has("SHA256SUMS.txt")).then(|| (n, Release { version: version.into(),
            notes: x["body"].as_str().unwrap_or("").chars().take(4000).collect(), published: x["published_at"].as_str().unwrap_or("").into() }))
    }).max_by_key(|x| x.0);
    Ok(best.map(|x| x.1))
}

/// The checked installer. The address is put together here; an address from an answer is never used.
pub async fn fetch(s: &Source, version: &str, progress: &AtomicU64) -> Result<Vec<u8>, String> {
    parts(version).ok_or("This is not a version number")?;
    let (c, name) = (client(s)?, installer(version));
    let sums = read(get(&c, &format!("{}/client-v{version}/SHA256SUMS.txt", s.files), 30).await?, 100_000, &AtomicU64::new(0)).await?;
    let sums = String::from_utf8_lossy(&sums).replace('\u{feff}', "");
    let want = sums.lines().filter_map(|l| l.split_once(char::is_whitespace)).find(|(_, f)| f.trim().trim_start_matches('*') == name)
        .map(|(h, _)| h.trim().to_ascii_lowercase()).filter(|h| h.len() == 64 && h.bytes().all(|b| b.is_ascii_hexdigit())).ok_or("The release states no checksum for the installer, so it was not used")?;
    let data = read(get(&c, &format!("{}/client-v{version}/{name}", s.files), 1800).await?, MAX_INSTALLER, progress).await?;
    let is: String = ring::digest::digest(&ring::digest::SHA256, &data).as_ref().iter().map(|b| format!("{b:02x}")).collect();
    if is != want {
        return Err("The downloaded file does not have the checksum of the release. It was thrown away and nothing was installed.".into());
    }
    Ok(data)
}
