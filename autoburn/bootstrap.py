"""Install bootstrap: directories, migrations, starter prompts, example config."""

from __future__ import annotations

import shutil
from pathlib import Path

from . import queueing
from .config import Settings
from .db import DB
from .util import ensure_dir


def seed_prompts(settings: Settings, db: DB) -> list[str]:
    source = settings.bundled_prompts
    if source is None:
        return []
    ensure_dir(settings.prompts_dir, 0o755)
    seeded = []
    for path in sorted(source.glob("*.md")):
        target = settings.prompts_dir / path.name
        if not target.exists():
            shutil.copyfile(path, target)
        body = target.read_text(encoding="utf-8")
        name = path.stem
        latest = queueing.latest_prompt(db, name)
        if latest is None or latest["sha256"] != queueing.sha256_text(body):
            queueing.add_prompt(db, name, body)
            seeded.append(name)
    return seeded


def init_install(settings: Settings, quiet: bool = False) -> dict:
    settings.ensure_dirs()
    db = DB(settings.db_path)
    seeded = seed_prompts(settings, db)
    example_target = settings.config_dir / "autoburn.example.toml"
    if settings.example_config and not example_target.exists():
        shutil.copyfile(settings.example_config, example_target)
    for account_dir in settings.accounts_dir.iterdir() if settings.accounts_dir.exists() else []:
        if account_dir.is_dir():
            (account_dir / "home").mkdir(exist_ok=True)
    result = {
        "data": str(settings.data_dir),
        "config": str(settings.config_dir),
        "db": str(settings.db_path),
        "prompts": seeded,
        "example": str(example_target) if example_target.exists() else None,
    }
    if not quiet:
        print(f"initialised autoburn in {settings.data_dir}")
        print(f"database: {settings.db_path}")
        print(f"prompts:  {settings.prompts_dir}")
        if seeded:
            print(f"seeded prompts: {', '.join(seeded)}")
        if example_target.exists():
            print(f"example config: {example_target}")
        print("next: autoburn account add <provider> --name <name>")
    return result
