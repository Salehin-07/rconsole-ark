"""``python -m rconsole_apps new <name> | check [folder]``."""
import json
import sys
from pathlib import Path

from .manifest import REPO_PREFIX, ManifestError, load, validate

MAIN = '''from rconsole_apps import App

app = App("{name}")


@app.get("/")
def home(req):
    return "<h1>{name}</h1><p>It works.</p>"


@app.command("{name}", help="say hello")
def hello(args):
    print("Hello from {name}", *args)


app.run()
'''


def main(argv=None):
    argv = sys.argv[1:] if argv is None else argv
    try:
        if argv[:1] == ["new"] and len(argv) == 2:
            name = argv[1].removeprefix(REPO_PREFIX)
            meta = {"name": name, "title": name.title(), "version": "1.0.0-alpha", "description": "", "logo_url": "",
                    "author": "", "entry": "main.py", "web": True, "commands": [name]}
            validate(meta)
            folder = Path(REPO_PREFIX + name)
            folder.mkdir()
            (folder / "metadata.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
            (folder / "main.py").write_text(MAIN.format(name=name), encoding="utf-8")
            (folder / ".gitignore").write_text(".data/\n__pycache__/\n", encoding="utf-8")
            print(f"Created {folder}/  ->  push it to GitHub as '{folder}', add the topic 'rconsole-app', then: app install <you>/{name}")
            return 0
        if argv[:1] == ["check"] and len(argv) <= 2:
            meta = load(argv[1] if len(argv) == 2 else ".")
            print(f"OK: {meta['name']} {meta['version']}")
            return 0
    except (ManifestError, OSError) as e:
        print(f"error: {e}", file=sys.stderr)
        return 1
    print("usage: python -m rconsole_apps new <name> | check [folder]", file=sys.stderr)
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
