//! Carries Softfall's files, puts them in the data folder, and starts its own command, softfall/cli.py.

use std::os::unix::process::CommandExt;
use std::path::{Path, PathBuf};
use std::process::Command;
use std::{env, fs, io};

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
    ("softfall/hands.py", include_str!("../softfall/hands.py")),
    ("softfall/intent.py", include_str!("../softfall/intent.py")),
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
    for (name, text) in FILES {
        let at = app.join(name);
        if fs::read(&at).is_ok_and(|now| now == text.as_bytes()) {
            continue;
        }
        fs::create_dir_all(at.parent().expect("every file has a folder"))?;
        let new = at.with_extension("new");
        fs::write(&new, text)?;
        fs::rename(&new, &at)?;
    }
    Ok(())
}

fn main() {
    let Some(home) = env::var_os("HOME").map(PathBuf::from) else { fail("HOME is not set.") };
    let app = home.join(".local/share/softfall/app");
    if let Err(err) = unpack(&app) {
        fail(&format!("Could not write to {}: {err}", app.display()));
    }
    let mut run = if cfg!(target_os = "macos") {
        let mut uv = Command::new("uv");
        uv.args(["run", "--quiet", "--no-project", "--python", "3.12"]);
        uv
    } else {
        Command::new("/usr/bin/python3")
    };
    let err = run.arg(app.join("softfall/cli.py")).args(env::args_os().skip(1)).exec();
    fail(&if cfg!(target_os = "macos") {
        format!("Softfall needs uv on a Mac: https://docs.astral.sh/uv ({err})")
    } else {
        format!("Softfall needs Python 3.11 or later at /usr/bin/python3 ({err})")
    })
}

fn fail(text: &str) -> ! {
    eprintln!("{text}");
    std::process::exit(1)
}
