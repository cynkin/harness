//! The program a cuse UAC prompt runs (cuse/keys_install.py). Unsigned, Windows names the program in
//! the prompt by its file name, so the build ships copies named for their action ("cuse - Save an
//! API key.exe"), beside cuse-server.exe in the install folder, which only an administrator can
//! change.
//!
//! With no arguments or `--uac-ok ...`: passing the prompt is the point; exit 0 at once.
//! Otherwise: run cuse-server.exe beside this file with the same arguments (the key service's
//! elevated step) and exit with its code. The key service accepts a direct child of the program it
//! started (keys_install.accept_elevated).
#![windows_subsystem = "windows"]

use std::os::windows::process::CommandExt;
use std::process::{exit, Command};

const CREATE_NO_WINDOW: u32 = 0x0800_0000;

fn main() {
    let args: Vec<String> = std::env::args().skip(1).collect();
    if args.is_empty() || args[0] == "--uac-ok" {
        exit(0);
    }
    let server = match std::env::current_exe() {
        Ok(me) => me.with_file_name("cuse-server.exe"),
        Err(_) => exit(9),
    };
    match Command::new(server).args(&args).creation_flags(CREATE_NO_WINDOW).status() {
        Ok(status) => exit(status.code().unwrap_or(1)),
        Err(_) => exit(9),
    }
}
