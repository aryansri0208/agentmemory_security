"""Build the desktop extension: python3 desktop/build.py

Writes dist/agent-memory-security.mcpb, a ZIP file. Uses no network and nothing to install.
"""
import json
import sys
import zipfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
OUT = ROOT / "dist" / "agent-memory-security.mcpb"
FILES = ("LICENSE", "adapters/claude_chat.py", "skills/graph/server.py", "security_graph/*.py", "frontend/security_graph/*.*",
         "frontend/security_graph/vendor/*")


def contents():
    """Path in the bundle -> file. Only what the extension runs, so nothing else can slip in."""
    found = {"manifest.json": ROOT / "desktop" / "manifest.json"}
    for pattern in FILES:
        matches = [p for p in sorted(ROOT.glob(pattern)) if p.is_file() and not p.name.startswith(".")]
        if not matches:
            sys.exit(f"Nothing matches {pattern}")
        found.update({p.relative_to(ROOT).as_posix(): p for p in matches})
    return found


def build(out=OUT):
    out = Path(out)
    json.loads((ROOT / "desktop" / "manifest.json").read_text())  # fail here rather than in the app
    out.parent.mkdir(parents=True, exist_ok=True)
    with zipfile.ZipFile(out, "w", zipfile.ZIP_DEFLATED) as z:
        for name, path in contents().items():
            entry = zipfile.ZipInfo(name, (2020, 1, 1, 0, 0, 0))  # the same files always give the same bundle
            entry.external_attr, entry.compress_type = 0o100644 << 16, zipfile.ZIP_DEFLATED
            z.writestr(entry, path.read_bytes())
    return out


if __name__ == "__main__":
    print(f"Built {build()}")
