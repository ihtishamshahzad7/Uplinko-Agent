//! The only way out of this program: HTTPS requests to the /api of the one server that the user confirmed.
use std::sync::{Arc, Mutex};
use std::time::Duration;

use reqwest::{redirect, Client, Method, Url};
use rustls::client::danger::{HandshakeSignatureValid, ServerCertVerified, ServerCertVerifier};
use rustls::crypto::CryptoProvider;
use rustls::pki_types::{CertificateDer, ServerName, UnixTime};
use rustls::{DigitallySignedStruct, Error as TlsError, SignatureScheme};
use serde::Serialize;

pub const COOKIE: &str = "uplinko_session";
pub const MAX_UPLOAD: usize = 26 * 1024 * 1024;
const MAX_ANSWER: usize = 60 * 1024 * 1024;

pub fn fingerprint(der: &[u8]) -> String {
    let d = ring::digest::digest(&ring::digest::SHA256, der);
    d.as_ref().iter().map(|b| format!("{b:02X}")).collect::<Vec<_>>().join(":")
}

/// "192.0.2.10:8443" or "https://nia.example.com/x" to an origin. Plain HTTP is refused.
pub fn origin(input: &str) -> Result<Url, String> {
    let s = input.trim();
    if s.is_empty() {
        return Err("Enter the address of the server".into());
    }
    let s = if s.contains("://") { s.to_string() } else { format!("https://{s}") };
    let u = Url::parse(&s).map_err(|_| "This is not a valid address. Example: https://192.0.2.10:8443".to_string())?;
    if u.scheme() != "https" {
        return Err("Only https:// addresses are accepted, so that nobody on the way can read your data".into());
    }
    if !u.username().is_empty() || u.password().is_some() {
        return Err("Do not put a username or a password in the address".into());
    }
    let host = u.host_str().ok_or("The address has no host name")?;
    let port = u.port().map(|p| format!(":{p}")).unwrap_or_default();
    Url::parse(&format!("https://{host}{port}/")).map_err(|_| "This is not a valid address".into())
}

/// The full address of an API path. Anything that could leave /api of the confirmed server is refused.
pub fn endpoint(base: &Url, path: &str) -> Result<Url, String> {
    let bad = || "The program asked for an address that is not allowed".to_string();
    let plain = path.split(['?', '#']).next().unwrap_or("");
    let low = plain.to_ascii_lowercase();
    if !path.starts_with('/') || path.len() > 4000 || path.contains(['\\', '#']) || path.chars().any(char::is_control)
        || plain.contains("//") || low.contains("%2e") || low.contains("%2f") || low.contains("%5c") || plain.split('/').any(|p| p == ".." || p == ".")
    {
        return Err(bad());
    }
    let u = Url::parse(&format!("{}api{path}", base.as_str())).map_err(|_| bad())?;
    if u.origin() != base.origin() || !u.path().starts_with("/api/") {
        return Err(bad());
    }
    Ok(u)
}

/// Accepts a certificate that Windows trusts, or exactly the one that the user confirmed by its fingerprint. Never anything else.
#[derive(Debug)]
pub struct Verifier {
    system: Arc<dyn ServerCertVerifier>,
    pin: Option<String>,
    pub seen: Arc<Mutex<Option<Seen>>>,
}

#[derive(Debug, Clone)]
pub struct Seen {
    pub der: Vec<u8>,
    pub accepted: bool,
}

impl ServerCertVerifier for Verifier {
    fn verify_server_cert(&self, cert: &CertificateDer<'_>, chain: &[CertificateDer<'_>], name: &ServerName<'_>, ocsp: &[u8], now: UnixTime) -> Result<ServerCertVerified, TlsError> {
        let result = match &self.pin {
            Some(p) if *p == fingerprint(cert) => Ok(ServerCertVerified::assertion()),
            // With a confirmed certificate, a different one is an alarm even if some authority signed it.
            Some(_) => Err(TlsError::General("certificate changed".into())),
            None => self.system.verify_server_cert(cert, chain, name, ocsp, now),
        };
        *self.seen.lock().unwrap() = Some(Seen { der: cert.to_vec(), accepted: result.is_ok() });
        result
    }
    fn verify_tls12_signature(&self, m: &[u8], c: &CertificateDer<'_>, d: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, TlsError> {
        self.system.verify_tls12_signature(m, c, d)
    }
    fn verify_tls13_signature(&self, m: &[u8], c: &CertificateDer<'_>, d: &DigitallySignedStruct) -> Result<HandshakeSignatureValid, TlsError> {
        self.system.verify_tls13_signature(m, c, d)
    }
    fn supported_verify_schemes(&self) -> Vec<SignatureScheme> {
        self.system.supported_verify_schemes()
    }
}

#[derive(Clone)]
pub struct Http {
    client: Client,
    pub base: Url,
    pub seen: Arc<Mutex<Option<Seen>>>,
    pinned: bool,
}

#[derive(Serialize, Debug, Clone, PartialEq)]
pub struct Failure {
    /// unreachable, timeout, certificate, answer, refused
    pub kind: &'static str,
    pub detail: String,
}

pub struct Answer {
    pub status: u16,
    pub cookie: Option<Cookie>,
    pub body: Vec<u8>,
}

#[derive(Debug, PartialEq)]
pub enum Cookie {
    Set { token: String, seconds: i64 },
    Cleared,
}

pub fn read_cookie(header: &str) -> Option<Cookie> {
    let mut parts = header.split(';').map(str::trim);
    let (name, value) = parts.next()?.split_once('=')?;
    if name != COOKIE {
        return None;
    }
    let seconds = parts.filter_map(|p| p.split_once('=')).find(|(k, _)| k.eq_ignore_ascii_case("max-age")).and_then(|(_, v)| v.parse().ok()).unwrap_or(12 * 3600);
    let value = value.trim_matches('"');
    if value.is_empty() || seconds <= 0 {
        return Some(Cookie::Cleared);
    }
    if !value.chars().all(|c| c.is_ascii_alphanumeric() || "-_.~+/=".contains(c)) {
        return None;
    }
    Some(Cookie::Set { token: value.to_string(), seconds })
}

pub struct Call<'a> {
    pub method: &'a str,
    pub path: &'a str,
    pub body: Option<Vec<u8>>,
    pub content_type: Option<&'a str>,
    pub key: Option<&'a str>,
    pub seen: Option<u64>,
}

/// Answers of the AI model and uploads take longer than reading a list.
pub fn patience(path: &str) -> Duration {
    let slow = ["/assistant/ask", "/voice/", "/onboarding/propose"];
    let medium = ["/documents", "/imports", "/collect", "/run", "/certificates/discover"];
    Duration::from_secs(if slow.iter().any(|p| path.starts_with(p)) { 420 } else if medium.iter().any(|p| path.contains(p)) { 180 } else { 30 })
}

#[allow(deprecated)] // ring builds with the standard Windows tools; the note is about post-quantum key exchange, which the server does not offer
fn provider() -> Arc<CryptoProvider> {
    Arc::new(rustls::crypto::ring::default_provider())
}

/// Version of the program, for the list of sessions on the server. Set once at the start.
pub static VERSION: std::sync::OnceLock<&str> = std::sync::OnceLock::new();

/// The certificate check of Windows, or exactly the confirmed certificate.
#[allow(clippy::type_complexity)]
pub fn tls(pin: Option<String>) -> Result<(rustls::ClientConfig, Arc<Mutex<Option<Seen>>>), String> {
    let p = provider();
    let system = rustls_platform_verifier::Verifier::new(p.clone()).map_err(|e| format!("The certificate check of this computer is not available: {e}"))?;
    let seen = Arc::new(Mutex::new(None));
    let v = Verifier { system: Arc::new(system), pin, seen: seen.clone() };
    let mut c = rustls::ClientConfig::builder_with_provider(p).with_safe_default_protocol_versions().map_err(|e| e.to_string())?
        .dangerous().with_custom_certificate_verifier(Arc::new(v)).with_no_client_auth();
    c.alpn_protocols = vec![b"h2".to_vec(), b"http/1.1".to_vec()];
    Ok((c, seen))
}

impl Http {
    pub fn new(base: Url, pin: Option<String>) -> Result<Self, String> {
        let pinned = pin.is_some();
        let (tls, seen) = tls(pin)?;
        let client = Client::builder().tls_backend_preconfigured(tls).https_only(true).redirect(redirect::Policy::none())
            .connect_timeout(Duration::from_secs(8)).pool_idle_timeout(Duration::from_secs(50)).tcp_keepalive(Duration::from_secs(30))
            .user_agent(format!("UplinkoAgentClient/{}", VERSION.get().unwrap_or(&""))).build().map_err(|e| e.to_string())?;
        Ok(Self { client, base, seen, pinned })
    }

    fn explain(&self, e: &reqwest::Error) -> Failure {
        if self.seen.lock().unwrap().as_ref().is_some_and(|s| !s.accepted) {
            return Failure { kind: "certificate", detail: if self.pinned {
                "The certificate of the server is not the one you confirmed. Nothing was sent. Ask the administrator whether it was replaced, then compare the new fingerprint.".into()
            } else {
                "Windows does not trust the certificate of this server. Nothing was sent.".into()
            } };
        }
        if e.is_timeout() {
            return Failure { kind: "timeout", detail: "The server did not answer in time".into() };
        }
        Failure { kind: "unreachable", detail: "The server cannot be reached. Check your connection and the address.".into() }
    }

    pub async fn send(&self, c: Call<'_>, token: Option<&str>) -> Result<Answer, Failure> {
        let refuse = |d: String| Failure { kind: "refused", detail: d };
        let url = endpoint(&self.base, c.path).map_err(refuse)?;
        let method = match c.method {
            "GET" => Method::GET,
            "POST" => Method::POST,
            "PUT" => Method::PUT,
            "DELETE" => Method::DELETE,
            _ => return Err(refuse("This kind of request is not allowed".into())),
        };
        if c.body.as_ref().is_some_and(|b| b.len() > MAX_UPLOAD) {
            return Err(refuse("The file is larger than 25 MB".into()));
        }
        let mut r = self.client.request(method, url).timeout(patience(c.path)).header("X-Requested-With", "uplinko").header("Accept", "application/json");
        if let Some(t) = token {
            r = r.header("Cookie", format!("{COOKIE}={t}"));
        }
        if let Some(k) = c.key {
            r = r.header("Idempotency-Key", k);
        }
        if let Some(s) = c.seen {
            r = r.header("X-Uplinko-Seen", s.to_string());
        }
        if let Some(b) = c.body {
            r = r.header("Content-Type", c.content_type.unwrap_or("application/json")).body(b);
        }
        let mut a = r.send().await.map_err(|e| self.explain(&e))?;
        let status = a.status().as_u16();
        let cookie = a.headers().get_all("set-cookie").iter().filter_map(|h| h.to_str().ok()).find_map(read_cookie);
        let mut body = Vec::new();
        while let Some(part) = a.chunk().await.map_err(|e| self.explain(&e))? {
            body.extend_from_slice(&part);
            if body.len() > MAX_ANSWER {
                return Err(Failure { kind: "answer", detail: "The answer of the server is too large".into() });
            }
        }
        Ok(Answer { status, cookie, body })
    }
}

#[derive(Serialize, Debug, Default)]
pub struct Probe {
    pub url: String,
    pub reachable: bool,
    pub trusted: bool,
    pub fingerprint: String,
    pub issued_to: String,
    pub issued_by: String,
    pub valid_until: String,
    pub healthy: bool,
    pub version: String,
    pub problem: String,
}

/// Looks at the server without sending anything except the public health question, and that only over a trusted connection.
pub async fn probe(input: &str, pin: Option<String>) -> Result<Probe, String> {
    let base = origin(input)?;
    let http = Http::new(base.clone(), pin)?;
    let mut p = Probe { url: base.as_str().trim_end_matches('/').to_string(), ..Default::default() };
    let r = http.send(Call { method: "GET", path: "/health", body: None, content_type: None, key: None, seen: None }, None).await;
    if let Some(s) = http.seen.lock().unwrap().as_ref() {
        p.reachable = true;
        p.trusted = s.accepted;
        p.fingerprint = fingerprint(&s.der);
        if let Ok((_, c)) = x509_parser::parse_x509_certificate(&s.der) {
            p.issued_to = c.subject().to_string();
            p.issued_by = c.issuer().to_string();
            p.valid_until = time::OffsetDateTime::from_unix_timestamp(c.validity().not_after.timestamp()).ok()
                .and_then(|t| t.format(&time::format_description::well_known::Rfc3339).ok()).unwrap_or_default();
        }
    }
    match r {
        Ok(a) => {
            let v: serde_json::Value = serde_json::from_slice(&a.body).unwrap_or_default();
            p.version = v["version"].as_str().unwrap_or("").to_string();
            p.healthy = a.status == 200 && v["status"] == "ok";
            if a.status == 200 && p.version.is_empty() {
                p.problem = "Something answers at this address, but it is not an Uplinko Agent server".into();
            } else if !p.healthy {
                p.problem = v["detail"].as_str().map(str::to_string).unwrap_or(format!("The server is not ready ({})", a.status));
            }
        }
        Err(f) => p.problem = f.detail,
    }
    Ok(p)
}
