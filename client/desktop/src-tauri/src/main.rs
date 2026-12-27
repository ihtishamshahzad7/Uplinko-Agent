#![cfg_attr(not(debug_assertions), windows_subsystem = "windows")]

fn main() {
    // The uninstaller calls this, so that no session stays behind in the Windows Credential Manager.
    if std::env::args().any(|a| a == "--forget-session") {
        uplinko_client::forget_session();
        return;
    }
    uplinko_client::run()
}
