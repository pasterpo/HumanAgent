"""Runtime state belongs next to the program, never in the extraction directory."""
import getpass
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

BASE = Path(os.path.dirname(sys.executable) if getattr(sys, "frozen", False)
            else os.path.dirname(os.path.abspath(__file__)))


def validate(settings):
    if not isinstance(settings, dict) or not all(
        isinstance(settings.get(key), str) for key in ("base_url", "api_key", "model")
    ):
        raise ValueError("config.json requires base_url, api_key and model strings.")
    url = urlsplit(settings["base_url"])
    if url.scheme not in ("http", "https") or not url.hostname or not settings["model"].strip():
        raise ValueError("Enter a complete HTTP(S) base URL and a vision model name.")
    return settings


def load_config(base=BASE):
    path = base / "config.json"
    if path.exists():
        return validate(json.loads(path.read_text(encoding="utf-8-sig")))
    print("First run | Configuration is saved in plain text at", path)
    settings = validate({
        "base_url": input("Base URL including API version (e.g. http://localhost:1234/v1): ").strip(),
        "api_key": getpass.getpass("API key (blank for an open local server): ").strip(),
        "model": input("Vision model: ").strip(),
    })
    with path.open("x", encoding="utf-8") as out:
        json.dump(settings, out, indent=2)
    return settings
