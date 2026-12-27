use std::sync::atomic::{AtomicUsize, Ordering};
use std::sync::Arc;

use tokio::io::{AsyncReadExt, AsyncWriteExt};
use tokio::net::TcpListener;

use crate::net::*;
use crate::store::*;
use crate::{key_ok, safe_name};

#[test]
fn only_https_addresses_are_accepted() {
    assert_eq!(origin("192.0.2.10:8443").unwrap().as_str(), "https://192.0.2.10:8443/");
    assert_eq!(origin(" https://nia.example.com/login?x=1 ").unwrap().as_str(), "https://nia.example.com/");
    assert_eq!(origin("https://[2001:db8::1]:8443").unwrap().as_str(), "https://[2001:db8::1]:8443/");
    for bad in ["", "http://192.0.2.10", "ftp://x", "file:///c:/x", "https://user:pw@host", "https://"] {
        assert!(origin(bad).is_err(), "{bad}");
    }
}

#[test]
fn a_path_cannot_leave_the_api_of_the_server() {
    let b = origin("https://h:8443").unwrap();
    assert_eq!(endpoint(&b, "/devices?group_id=1&q=a%2Fb").unwrap().as_str(), "https://h:8443/api/devices?group_id=1&q=a%2Fb");
    for bad in ["devices", "//evil.example/x", "/../admin", "/a/../../x", "/%2e%2e/x", "/a%2f..", "/a\\b", "/a\r\nHost: x", "@evil/x", "/a#b", "/./x", "https://evil/"] {
        assert!(endpoint(&b, bad).is_err(), "{bad}");
    }
}

#[test]
fn session_cookie_is_recognised() {
    assert_eq!(read_cookie("uplinko_session=abc_DEF-1; HttpOnly; Max-Age=43200; Path=/api; SameSite=strict; Secure"), Some(Cookie::Set { token: "abc_DEF-1".into(), seconds: 43200 }));
    assert_eq!(read_cookie("uplinko_session=\"\"; Max-Age=0; Path=/api"), Some(Cookie::Cleared));
    assert_eq!(read_cookie("other=1; Path=/"), None);
    assert_eq!(read_cookie("uplinko_session=a\"b; Path=/"), None);
}

#[test]
fn a_token_never_appears_in_debug_output() {
    assert!(!format!("{:?}", Session { token: "very-secret".into(), expires_at: 1 }).contains("very-secret"));
}

#[test]
fn log_has_no_queries_and_no_line_breaks() {
    let d = std::env::temp_dir().join(format!("uplinko-log-{}", std::process::id()));
    let l = Log::new(&d);
    l.line("GET", "/search?q=customer-name\nx", "200", 5);
    let t = std::fs::read_to_string(l.path()).unwrap();
    assert!(t.contains("GET /search 200 5ms") && !t.contains("customer-name") && t.lines().count() == 1);
    std::fs::remove_dir_all(d).unwrap();
}

#[test]
fn connection_file_holds_no_secret_and_rejects_http() {
    let d = std::env::temp_dir().join(format!("uplinko-conn-{}", std::process::id()));
    let c = Connection { url: "https://h:8443".into(), pin: Some("AA:BB".into()) };
    write_connection(&d, Some(&c)).unwrap();
    assert_eq!(read_connection(&d), Some(c));
    std::fs::write(d.join("connection.json"), r#"{"url":"http://h"}"#).unwrap();
    assert_eq!(read_connection(&d), None);
    write_connection(&d, None).unwrap();
    assert!(!d.join("connection.json").exists());
    std::fs::remove_dir_all(d).unwrap();
}

#[test]
fn file_names_and_keys_are_checked() {
    assert_eq!(safe_name("..\\..\\a/b:c.pdf"), "_.._a_b_c.pdf");
    assert_eq!(safe_name("..."), "document");
    assert!(key_ok("0123456789abcdef") && !key_ok("short") && !key_ok("0123456789abcdef\r\nX: y"));
}

#[test]
fn the_model_gets_more_time_than_a_list() {
    assert!(patience("/assistant/ask?group_id=1") > patience("/documents?group_id=1") && patience("/documents?group_id=1") > patience("/devices"));
}

/// A real TLS server on this computer with a self-signed certificate. Counts how many HTTP requests reached it.
#[allow(deprecated)]
fn provider() -> Arc<rustls::crypto::CryptoProvider> {
    Arc::new(rustls::crypto::ring::default_provider())
}

async fn server(answer: &'static str) -> (String, String, Arc<AtomicUsize>, tokio::sync::mpsc::UnboundedReceiver<String>) {
    let k = rcgen::generate_simple_self_signed(vec!["localhost".into()]).unwrap();
    let der = k.cert.der().clone();
    let fp = fingerprint(&der);
    let cfg = tokio_rustls::rustls::ServerConfig::builder_with_provider(provider()).with_safe_default_protocol_versions().unwrap()
        .with_no_client_auth().with_single_cert(vec![der], rustls::pki_types::PrivateKeyDer::Pkcs8(k.signing_key.serialize_der().into())).unwrap();
    let acc = tokio_rustls::TlsAcceptor::from(Arc::new(cfg));
    let l = TcpListener::bind("127.0.0.1:0").await.unwrap();
    let url = format!("https://localhost:{}", l.local_addr().unwrap().port());
    let hits = Arc::new(AtomicUsize::new(0));
    let (tx, rx) = tokio::sync::mpsc::unbounded_channel();
    let h = hits.clone();
    tokio::spawn(async move {
        while let Ok((s, _)) = l.accept().await {
            let (acc, h, tx) = (acc.clone(), h.clone(), tx.clone());
            tokio::spawn(async move {
                let Ok(mut s) = acc.accept(s).await else { return };
                let mut b = vec![0; 8192];
                let n = s.read(&mut b).await.unwrap_or(0);
                if n == 0 {
                    return;
                }
                h.fetch_add(1, Ordering::SeqCst);
                let _ = tx.send(String::from_utf8_lossy(&b[..n]).to_string());
                let _ = s.write_all(answer.as_bytes()).await;
                let _ = s.shutdown().await;
            });
        }
    });
    (url, fp, hits, rx)
}

const HEALTH: &str = "HTTP/1.1 200 OK\r\nContent-Type: application/json\r\nContent-Length: 33\r\nConnection: close\r\n\r\n{\"status\":\"ok\",\"version\":\"1.3.0\"}";

fn get(path: &str) -> Call<'_> {
    Call { method: "GET", path, body: None, content_type: None, key: None, seen: None }
}

#[tokio::test]
async fn unknown_certificate_stops_the_connection_before_any_request() {
    let (url, fp, hits, _rx) = server(HEALTH).await;
    let p = probe(&url, None).await.unwrap();
    assert!(p.reachable && !p.trusted && !p.healthy && p.fingerprint == fp && p.issued_to.contains("rcgen"));
    assert!(p.problem.contains("does not trust"));
    assert_eq!(hits.load(Ordering::SeqCst), 0);
}

#[tokio::test]
async fn confirmed_certificate_is_accepted_and_only_that_one() {
    let (url, fp, _, _rx) = server(HEALTH).await;
    let p = probe(&url, Some(fp.clone())).await.unwrap();
    assert!(p.trusted && p.healthy && p.version == "1.3.0");
    let (other, _, hits, _rx) = server(HEALTH).await;
    let http = Http::new(origin(&other).unwrap(), Some(fp)).unwrap();
    let e = http.send(get("/devices"), Some("secret-token")).await.err().unwrap();
    assert_eq!(e.kind, "certificate");
    assert!(e.detail.contains("not the one you confirmed"));
    assert_eq!(hits.load(Ordering::SeqCst), 0); // the session was not sent
}

#[tokio::test]
async fn session_header_and_keys_are_sent_and_redirects_are_not_followed() {
    let (url, fp, hits, mut rx) = server("HTTP/1.1 302 Found\r\nLocation: https://evil.example/\r\nContent-Length: 0\r\nConnection: close\r\n\r\n").await;
    let http = Http::new(origin(&url).unwrap(), Some(fp)).unwrap();
    let a = http.send(Call { method: "PUT", path: "/x", body: Some(b"{}".to_vec()), content_type: None, key: Some("0123456789abcdef"), seen: Some(7) }, Some("tok")).await.map_err(|e| e.detail).unwrap();
    let r = rx.recv().await.unwrap().to_ascii_lowercase();
    assert!(a.status == 302 && hits.load(Ordering::SeqCst) == 1);
    for h in ["put /api/x", "cookie: uplinko_session=tok", "x-requested-with: uplinko", "idempotency-key: 0123456789abcdef", "x-uplinko-seen: 7", "content-type: application/json"] {
        assert!(r.contains(h), "{h} in {r}");
    }
}

#[tokio::test]
async fn unreachable_server_and_large_uploads_are_reported() {
    let http = Http::new(origin("https://127.0.0.1:9").unwrap(), None).unwrap();
    assert_eq!(http.send(get("/health"), None).await.err().unwrap().kind, "unreachable");
    let big = Call { method: "POST", path: "/documents", body: Some(vec![0; MAX_UPLOAD + 1]), content_type: None, key: None, seen: None };
    assert_eq!(http.send(big, None).await.err().unwrap().kind, "refused");
    assert_eq!(http.send(Call { method: "PATCH", path: "/x", body: None, content_type: None, key: None, seen: None }, None).await.err().unwrap().kind, "refused");
}

/// The real secure store of the system: Windows Credential Manager on Windows.
#[cfg(windows)]
#[test]
fn session_is_kept_in_the_credential_manager_and_removed() {
    let url = "https://credential-test.invalid";
    let s = Session { token: "t".repeat(64), expires_at: now() + 100 };
    assert!(write_session(url, &s));
    assert_eq!(read_session(url).unwrap().token, s.token);
    forget_session(url);
    assert!(read_session(url).is_none());
    assert!(write_session(url, &Session { token: "old".into(), expires_at: now() - 1 }));
    assert!(read_session(url).is_none()); // expired sessions are thrown away
}
