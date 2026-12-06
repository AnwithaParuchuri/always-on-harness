"""Install the pinned gym dependencies and download the selected tasks locally."""

import os
import subprocess
from pathlib import Path
from shutil import which
from tempfile import TemporaryDirectory

from .dataset import GYM_DIR, HARBOR_ENV, RSIHUB, TASKS, copy_task


VIBELIFE_URL = "https://github.com/evolvent-ai/VibeLifeBench.git"
VIBELIFE_REV = "e55744876a4928fa36772f64952bbe3581ed16ca"
VIBELIFE_TASKS = (
    "harbor/shopping/community_household_groupbuy_30d",
    "harbor/shopping/camping_trip_procure_30d",
    "harbor/litigation/food_safety_dispute_33d",
)
RSIHUB_URL = "https://github.com/simple-agent-lab/RSIHub.git"
RSIHUB_REV = "0b74ebe8b5a710fffd22d3b9ccbc7e9177bb6062"


def checkout(url, revision, target, *, sparse=()):
    subprocess.run(["git", "init", "--quiet", str(target)], check=True)
    git = ["git", "-C", str(target)]
    subprocess.run([*git, "remote", "add", "origin", url], check=True)
    fetch = [*git, "fetch", "--quiet", "--depth=1"]
    if sparse:
        fetch.append("--filter=blob:none")
    subprocess.run([*fetch, "origin", revision], check=True)
    if sparse:
        subprocess.run([*git, "sparse-checkout", "set", "--cone", *sparse], check=True)
    subprocess.run([*git, "checkout", "--quiet", "--detach", revision], check=True)


def install_tasks():
    missing = []
    for path in map(Path, VIBELIFE_TASKS):
        local = TASKS / path.name
        if local.exists() and not (local / "task.toml").is_file():
            raise ValueError(f"Incomplete task directory: {local}. Move it aside and rerun setup.")
        if not local.exists():
            missing.append(path)
    if not missing:
        return
    print("Fetching selected VibeLifeBench tasks", flush=True)
    TASKS.mkdir(parents=True, exist_ok=True)
    with TemporaryDirectory(prefix=".download-", dir=TASKS) as temporary:
        download = Path(temporary)
        repo = download / "upstream"
        checkout(VIBELIFE_URL, VIBELIFE_REV, repo, sparse=[str(path) for path in missing])
        for path in missing:
            staged = download / path.name
            copy_task(repo / path, staged)
            staged.rename(TASKS / path.name)


def install_rsihub():
    if not RSIHUB.exists():
        print("Fetching pinned RSIHub", flush=True)
        with TemporaryDirectory(prefix="rsihub-", dir=GYM_DIR) as temporary:
            repo = Path(temporary) / "upstream"
            checkout(RSIHUB_URL, RSIHUB_REV, repo)
            repo.rename(RSIHUB)
    # Check the local .git path so a parent harness repository cannot satisfy git rev-parse.
    if not (RSIHUB / ".git").exists() or subprocess.check_output(
        ["git", "-C", str(RSIHUB), "rev-parse", "HEAD"], text=True,
    ).strip() != RSIHUB_REV:
        raise ValueError(f"Expected an RSIHub checkout at {RSIHUB_REV} in {RSIHUB}.")
    env = {**os.environ, "UV_PROJECT_ENVIRONMENT": str(RSIHUB / ".venv")}
    env.pop("VIRTUAL_ENV", None)
    subprocess.run(["uv", "sync", "--locked", "--no-dev", "--python", "3.12"], cwd=RSIHUB, env=env, check=True)


def setup(*, with_rsi=False):
    for tool in ("git", "uv"):
        if not which(tool):
            raise ValueError(f"Install {tool} and rerun gym setup.")
    GYM_DIR.mkdir(parents=True, exist_ok=True)
    python = HARBOR_ENV / "bin/python"
    if not python.is_file():
        subprocess.run(["uv", "venv", "--python", "3.12", "--allow-existing", str(HARBOR_ENV)], check=True)
    subprocess.run(["uv", "pip", "install", "--python", str(python), "harbor==0.27.0", "PyYAML==6.0.4"], check=True)
    install_tasks()
    if with_rsi:
        install_rsihub()
    print(f"Gym ready. Harbor is in {HARBOR_ENV.relative_to(GYM_DIR.parent)}/bin.")
