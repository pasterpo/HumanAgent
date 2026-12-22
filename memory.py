"""Append-only teaching and evidence-backed, per-process notes."""
import re
from threading import RLock

from config import BASE


class Memory:
    def __init__(self, base=BASE):
        self.lock = RLock()
        self.folder = base / "skills"
        self.folder.mkdir(parents=True, exist_ok=True)
        self.rules = self.folder / "human_rules.md"
        if not self.rules.exists():
            self.rules.write_text("# Mentor rules and instructions\n\n", encoding="utf-8")

    def app_file(self, app):
        name = re.sub(r'[<>:"/\\|?*\x00-\x1f]', "_", app).strip(" .")[:140] or "desktop"
        if re.fullmatch(r"human_rules|(?:con|prn|aux|nul|com\d|lpt\d)(?:\..*)?", name, re.I):
            name = "_" + name
        return self.folder / (name + ".md")

    def read(self, app):
        with self.lock:
            path = self.app_file(app)
            notes = path.read_text(encoding="utf-8") if path.exists() else ""
            return self.rules.read_text(encoding="utf-8"), notes

    def teach(self, message):
        with self.lock, self.rules.open("a", encoding="utf-8") as out:
            out.write("- " + message.strip() + "\n")

    def record(self, app, learning):
        line = " ".join(learning.split())
        if not line or len(line) > 320:
            return
        with self.lock:
            path = self.app_file(app)
            _, existing = self.read(app)
            if "- " + line.casefold() in existing.casefold().splitlines():
                return
            with path.open("a", encoding="utf-8") as out:
                if not existing:
                    out.write(f"# {path.stem}\n\n")
                out.write("- " + line + "\n")
