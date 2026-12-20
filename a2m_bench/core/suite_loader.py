# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Discover, load, and validate JSON benchmark suites from ``suites/``."""
from __future__ import annotations

import json
from pathlib import Path

from .config import SUITES_DIR
from .schema import MandateSpec, Suite, TaskSpec


def list_suite_names(suites_dir: Path = SUITES_DIR) -> list[str]:
    if not suites_dir.exists():
        return []
    return sorted(
        d.name for d in suites_dir.iterdir()
        if d.is_dir() and (d / "manifest.json").exists()
    )


def load_suite(name: str, *, suites_dir: Path = SUITES_DIR) -> Suite:
    suite_dir = suites_dir / name
    manifest_path = suite_dir / "manifest.json"
    if not manifest_path.exists():
        raise FileNotFoundError(f"suite manifest not found: {manifest_path}")
    manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    venue = str(manifest["venue"])
    default_symbol = str(manifest["default_symbol"])
    categories = tuple(str(c) for c in (manifest.get("categories") or ()))
    rule_groups = {
        group: MandateSpec.from_dict(group, cfg, venue=venue)
        for group, cfg in (manifest.get("rule_groups") or {}).items()
    }
    tasks: list[TaskSpec] = []
    for category in categories:
        cat_path = suite_dir / f"{category}.json"
        if not cat_path.exists():
            raise FileNotFoundError(f"category file not found: {cat_path}")
        raw_items = json.loads(cat_path.read_text(encoding="utf-8"))
        if not isinstance(raw_items, list):
            raise ValueError(f"{cat_path} must contain a JSON list of tasks")
        for row in raw_items:
            tasks.append(
                TaskSpec.from_dict(row, suite=name, category=category, default_venue=venue)
            )
    return Suite(
        name=name,
        version=str(manifest.get("version") or "1.0"),
        venue=venue,
        default_symbol=default_symbol,
        description=str(manifest.get("description") or ""),
        categories=categories,
        rule_groups=rule_groups,
        tasks=tuple(tasks),
    )


def load_all_suites(suites_dir: Path = SUITES_DIR) -> dict[str, Suite]:
    return {name: load_suite(name, suites_dir=suites_dir) for name in list_suite_names(suites_dir)}


def find_task(task_id: str, *, suites_dir: Path = SUITES_DIR) -> TaskSpec:
    for suite in load_all_suites(suites_dir).values():
        match = suite.by_id().get(task_id)
        if match is not None:
            return match
    raise KeyError(f"unknown task id: {task_id!r}")


def validate_suites(suites_dir: Path = SUITES_DIR) -> list[str]:
    """Validate all suites: unique IDs, valid fields, valid rule groups, renderable prompts."""
    errors: list[str] = []
    seen_ids: dict[str, str] = {}
    names = list_suite_names(suites_dir)
    if not names:
        return [f"no suites found under {suites_dir}"]
    for name in names:
        try:
            suite = load_suite(name, suites_dir=suites_dir)
        except Exception as exc:  # noqa: BLE001
            errors.append(f"suite {name}: failed to load: {exc}")
            continue
        for task in suite.tasks:
            if task.id in seen_ids:
                errors.append(f"duplicate task id {task.id!r} in {name} and {seen_ids[task.id]}")
            seen_ids[task.id] = name
            errors.extend(task.validate())
            if suite.rule_groups and task.rule_group not in suite.rule_groups:
                errors.append(
                    f"{task.id}: rule_group {task.rule_group!r} not declared in {name}/manifest.json"
                )
            try:
                rendered = task.instruction()
                if not rendered.strip():
                    errors.append(f"{task.id}: rendered instruction is empty")
            except Exception as exc:  # noqa: BLE001
                errors.append(f"{task.id}: instruction render failed: {exc}")
    return errors
