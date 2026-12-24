"""Put into a package's folder what cli.py knows about: Computer Use Linux, checked, and the launcher entries."""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "softfall"))
import cli

stage, arch = Path(sys.argv[1]), {"amd64": "x86_64", "arm64": "aarch64"}[sys.argv[2]]
for name in ("computer-use-linux", "computer-use-linux-cosmic"):
    file = f"{name}-{arch}-unknown-linux-gnu"
    cli.fetch(f"https://github.com/agent-sh/computer-use-linux/releases/download/v{cli.HELPER}/{file}", stage / "usr/lib/softfall/bin" / name, cli.HELPERS[file])
    (stage / "usr/lib/softfall/bin" / name).chmod(0o755)
for kind in ("desktop", "settings"):
    (stage / f"usr/share/applications/io.softfall.{kind.capitalize()}.desktop").write_text(cli.entry(kind, "/usr/bin/softfall", "softfall"))
