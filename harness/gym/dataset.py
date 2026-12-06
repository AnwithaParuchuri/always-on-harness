"""Local copies of the pinned VibeLifeBench tasks used by the gym."""

import re
from pathlib import Path
from shutil import copytree, ignore_patterns


ROOT = Path(__file__).resolve().parents[2]
TASKS = Path(__file__).with_name("tasks")
GYM_DIR = ROOT / ".gym"
HARBOR_ENV = GYM_DIR / "harbor-venv"
RSIHUB = ROOT / "RSIHub"


def copy_task(source, destination, *, opening_step=False, local_name=False, step_limit=None):
    copytree(source, destination, symlinks=True, ignore=ignore_patterns("__pycache__", ".DS_Store"))
    if not (opening_step or local_name or step_limit):
        return
    config = destination / "task.toml"
    text = config.read_text(encoding="utf-8")
    if local_name:
        # Harbor reports the Hub package name while RSIHub indexes local directory names.
        text = re.sub(r"(?ms)^\[task\][ \t]*\n.*?(?=^\[|\Z)", "", text, count=1)
    if opening_step or step_limit:
        limit = 1 if opening_step else step_limit
        marker = "\n[[steps]]\n"
        text = marker.join(text.split(marker, limit + 1)[:limit + 1])
    config.write_text(text, encoding="utf-8")
