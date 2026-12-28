//! The part of the client that talks to the server and keeps the session. It knows nothing about windows and pages.
pub mod net;
pub mod store;
pub mod update;

pub fn key_ok(k: &str) -> bool {
    (16..=80).contains(&k.len()) && k.chars().all(|c| c.is_ascii_alphanumeric() || c == '-')
}

pub fn safe_name(name: &str) -> String {
    let s: String = name.chars().map(|c| if c.is_control() || "<>:\"/\\|?*".contains(c) { '_' } else { c }).take(200).collect();
    let s = s.trim().trim_matches('.').trim().to_string();
    if s.is_empty() { "document".into() } else { s }
}

#[cfg(test)]
mod tests;
