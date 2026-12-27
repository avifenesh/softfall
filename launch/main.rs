//! Carries Softfall's files, puts them in the data folder, and starts its own command, softfall/cli.py.

use std::ffi::OsString;
use std::fs::{self, File, OpenOptions};
use std::os::raw::c_int;
use std::os::unix::fs::PermissionsExt;
use std::os::unix::io::AsRawFd;
use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::{Command, Stdio};
use std::{env, io};

const LOCK_EX: c_int = 2;

extern "C" {
    fn flock(fd: c_int, operation: c_int) -> c_int;
}

struct UnpackLock(#[allow(dead_code)] File);

fn lock_unpack(app: &Path) -> io::Result<UnpackLock> {
    fs::create_dir_all(app)?;
    let file = OpenOptions::new()
        .create(true)
        .read(true)
        .write(true)
        .open(app.join(".unpack.lock"))?;
    loop {
        if unsafe { flock(file.as_raw_fd(), LOCK_EX) } == 0 {
            return Ok(UnpackLock(file));
        }
        let err = io::Error::last_os_error();
        if err.kind() != io::ErrorKind::Interrupted {
            return Err(err);
        }
    }
}

fn temp_path(at: &Path) -> PathBuf {
    let mut out = OsString::from(at.as_os_str());
    out.push(format!(".{}.tmp", std::process::id()));
    PathBuf::from(out)
}

const FILES: &[(&str, &str)] = &[
    ("softfall/brain.py", include_str!("../softfall/brain.py")),
    ("softfall/bridge.py", include_str!("../softfall/bridge.py")),
    ("softfall/cli.py", include_str!("../softfall/cli.py")),
    ("softfall/computer.py", include_str!("../softfall/computer.py")),
    ("softfall/decide.py", include_str!("../softfall/decide.py")),
    ("softfall/drop.py", include_str!("../softfall/drop.py")),
    ("softfall/doctor.py", include_str!("../softfall/doctor.py")),
    ("softfall/ears.py", include_str!("../softfall/ears.py")),
    ("softfall/gate.py", include_str!("../softfall/gate.py")),
    ("softfall/gnome.py", include_str!("../softfall/gnome.py")),
    ("softfall/gsr.py", include_str!("../softfall/gsr.py")),
    ("softfall/hands.py", include_str!("../softfall/hands.py")),
    ("softfall/intent.py", include_str!("../softfall/intent.py")),
    ("softfall/lexicon.py", include_str!("../softfall/lexicon.py")),
    ("softfall/linux.py", include_str!("../softfall/linux.py")),
    ("softfall/mac.py", include_str!("../softfall/mac.py")),
    ("softfall/mcp.py", include_str!("../softfall/mcp.py")),
    ("softfall/models.py", include_str!("../softfall/models.py")),
    ("softfall/overlay.py", include_str!("../softfall/overlay.py")),
    ("softfall/people.py", include_str!("../softfall/people.py")),
    ("softfall/planner.py", include_str!("../softfall/planner.py")),
    ("softfall/settings.py", include_str!("../softfall/settings.py")),
    ("softfall/shortcut.py", include_str!("../softfall/shortcut.py")),
    ("softfall/sound.py", include_str!("../softfall/sound.py")),
    ("softfall/speech.py", include_str!("../softfall/speech.py")),
    ("softfall/turn.py", include_str!("../softfall/turn.py")),
    ("softfall/undo.py", include_str!("../softfall/undo.py")),
    ("softfall/window.py", include_str!("../softfall/window.py")),
    ("softfall/gate.json", include_str!("../softfall/gate.json")),
    ("softfall.svg", include_str!("../softfall.svg")),
    ("shell/extension.js", include_str!("../shell/extension.js")),
    ("shell/drop.js", include_str!("../shell/drop.js")),
    ("shell/metadata.json", include_str!("../shell/metadata.json")),
    ("shell/stylesheet.css", include_str!("../shell/stylesheet.css")),
    ("shell/schemas/org.gnome.shell.extensions.softfall.gschema.xml", include_str!("../shell/schemas/org.gnome.shell.extensions.softfall.gschema.xml")),
];

/// Bring the folder up to date. Files that are already right are left alone.
fn unpack(app: &Path) -> io::Result<()> {
    let _lock = lock_unpack(app)?;
    for (name, text) in FILES {
        let at = app.join(name);
        if fs::read(&at).is_ok_and(|now| now == text.as_bytes()) {
            continue;
        }
        fs::create_dir_all(at.parent().expect("every file has a folder"))?;
        let new = temp_path(&at);
        if let Err(err) = fs::write(&new, text).and_then(|_| fs::rename(&new, &at)) {
            let _ = fs::remove_file(&new);
            return Err(err);
        }
    }
    Ok(())
}

fn voice_python(home: &Path) -> Option<PathBuf> {
    let voice = home.join(".local/share/softfall/voice/bin/python");
    let meta = fs::metadata(&voice).ok()?;
    if meta.is_file() && (meta.permissions().mode() & 0o111) != 0 {
        Some(voice)
    } else {
        None
    }
}

fn uses_voice_venv(args: &[OsString]) -> bool {
    !matches!(args.first().and_then(|a| a.to_str()), Some("setup" | "uninstall"))
}

fn voice_python_healthy(python: &Path) -> bool {
    Command::new(python)
        .args(["-c", "import encodings, pathlib"])
        .stdin(Stdio::null())
        .stdout(Stdio::null())
        .stderr(Stdio::null())
        .status()
        .is_ok_and(|s| s.success())
}

fn main() {
    let Some(home) = env::var_os("HOME").map(PathBuf::from) else { fail("HOME is not set.") };
    let app = home.join(".local/share/softfall/app");
    if let Err(err) = unpack(&app) {
        fail(&format!("Could not write to {}: {err}", app.display()));
    }
    let cli = app.join("softfall/cli.py");
    let args: Vec<_> = env::args_os().skip(1).collect();
    if cfg!(target_os = "macos") {
        if uses_voice_venv(&args) {
            if let Some(python) = voice_python(&home).filter(|p| voice_python_healthy(p)) {
                let _ = Command::new(&python).arg(&cli).args(&args).exec();
            }
        }
        let err = Command::new("uv")
            .args(["run", "--quiet", "--no-project", "--python", "3.12"])
            .arg(&cli)
            .args(&args)
            .exec();
        fail(&format!("Softfall needs uv on a Mac: https://docs.astral.sh/uv ({err})"))
    } else {
        let err = Command::new("/usr/bin/python3").arg(&cli).args(&args).exec();
        fail(&format!("Softfall needs Python 3.11 or later at /usr/bin/python3 ({err})"))
    }
}

fn fail(text: &str) -> ! {
    eprintln!("{text}");
    std::process::exit(1)
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::sync::atomic::{AtomicUsize, Ordering};
    use std::sync::{Arc, Barrier};
    use std::thread;

    static NEXT_ID: AtomicUsize = AtomicUsize::new(0);

    fn fresh_dir(tag: &str) -> PathBuf {
        let id = NEXT_ID.fetch_add(1, Ordering::Relaxed);
        let dir = env::temp_dir().join(format!("softfall-unpack-{tag}-{}-{id}", std::process::id()));
        let _ = fs::remove_dir_all(&dir);
        dir
    }

    #[test]
    fn temp_paths_are_distinct_for_gate_files() {
        let base = Path::new("app");
        let py = temp_path(&base.join("softfall/gate.py"));
        let json = temp_path(&base.join("softfall/gate.json"));
        assert_ne!(py, json);
        let pid = std::process::id().to_string();
        assert!(py.to_string_lossy().ends_with(&format!("gate.py.{pid}.tmp")));
        assert!(json.to_string_lossy().ends_with(&format!("gate.json.{pid}.tmp")));
    }

    #[test]
    fn unpack_is_accurate_and_concurrent_safe() {
        let dir = fresh_dir("concurrent");
        let threads = 8;
        let barrier = Arc::new(Barrier::new(threads));
        let mut handles = Vec::new();
        for _ in 0..threads {
            let dir = dir.clone();
            let barrier = Arc::clone(&barrier);
            handles.push(thread::spawn(move || {
                barrier.wait();
                unpack(&dir)
            }));
        }
        for handle in handles {
            handle.join().expect("thread panicked").expect("unpack failed");
        }
        for (name, expected) in FILES {
            let got = fs::read_to_string(dir.join(name)).expect("unpacked file missing");
            assert_eq!(got, *expected, "mismatch for {name}");
        }
        let entries: Vec<_> = fs::read_dir(dir.join("softfall"))
            .expect("softfall dir missing")
            .filter_map(|e| e.ok())
            .filter(|e| e.file_name().to_string_lossy().ends_with(".tmp"))
            .collect();
        assert!(entries.is_empty(), "leftover temp files: {entries:?}");
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn voice_python_requires_executable_file() {
        let dir = fresh_dir("voice");
        assert_eq!(voice_python(&dir), None);
        let bin = dir.join(".local/share/softfall/voice/bin");
        fs::create_dir_all(&bin).expect("create voice bin dir");
        let py = bin.join("python");
        fs::write(&py, "#!/bin/sh\n").expect("write stub python");
        let mut perms = fs::metadata(&py).expect("metadata").permissions();
        perms.set_mode(0o644);
        fs::set_permissions(&py, perms).expect("chmod 644");
        assert_eq!(voice_python(&dir), None);
        let mut perms = fs::metadata(&py).expect("metadata").permissions();
        perms.set_mode(0o755);
        fs::set_permissions(&py, perms).expect("chmod 755");
        assert_eq!(voice_python(&dir), Some(py));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn skips_voice_venv_for_setup_and_uninstall_and_checks_health() {
        assert!(!uses_voice_venv(&[OsString::from("setup")]));
        assert!(!uses_voice_venv(&[OsString::from("uninstall")]));
        assert!(uses_voice_venv(&[OsString::from("doctor")]));
        assert!(uses_voice_venv(&[]));

        let dir = fresh_dir("health");
        fs::create_dir_all(&dir).expect("create health dir");
        let good = dir.join("good_py");
        fs::write(&good, "#!/bin/sh\nexit 0\n").expect("write good stub");
        let mut perms = fs::metadata(&good).expect("metadata").permissions();
        perms.set_mode(0o755);
        fs::set_permissions(&good, perms).expect("chmod good");
        assert!(voice_python_healthy(&good));

        let bad = dir.join("bad_py");
        fs::write(&bad, "#!/bin/sh\nexit 1\n").expect("write bad stub");
        let mut perms = fs::metadata(&bad).expect("metadata").permissions();
        perms.set_mode(0o755);
        fs::set_permissions(&bad, perms).expect("chmod bad");
        assert!(!voice_python_healthy(&bad));
        let _ = fs::remove_dir_all(&dir);
    }

    #[test]
    fn temp_path_preserves_non_utf8_bytes() {
        use std::os::unix::ffi::OsStrExt;
        let raw = std::ffi::OsStr::from_bytes(b"/var/tmp/dir\xff/file.py");
        let tmp = temp_path(Path::new(raw));
        let bytes = tmp.as_os_str().as_bytes();
        assert!(bytes.starts_with(b"/var/tmp/dir\xff/file.py."));
        assert!(bytes.ends_with(b".tmp"));
    }
}
