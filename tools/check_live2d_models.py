# -*- coding: utf-8 -*-
"""Diagnostic: checks Live2D model folders for common issues.

Run:
  python tools/check_live2d_models.py
"""
from __future__ import annotations

import json
import os
from pathlib import Path


def find_model3s(root: Path):
    return sorted(root.rglob("*.model3.json"))


def check_model(model_path: Path):
    issues = []
    model_dir = model_path.parent
    try:
        raw = model_path.read_bytes()
    except Exception as e:
        return [f"CANNOT READ: {e}"]
    if not raw.lstrip().startswith((b"{", b"[")):
        issues.append("ENCRYPTED_OR_BINARY (model3.json is not plain JSON)")
        return issues
    try:
        data = json.loads(raw.decode("utf-8-sig"))
    except Exception as e:
        issues.append(f"JSON PARSE ERROR: {e}")
        return issues

    refs = data.get("FileReferences", {}) or {}
    moc = refs.get("Moc")
    if moc:
        if not (model_dir / moc).exists():
            issues.append(f"MISSING Moc: {moc}")
    else:
        issues.append("NO Moc reference")

    for t in refs.get("Textures", []) or []:
        if not (model_dir / t).exists():
            issues.append(f"MISSING Texture: {t}")

    physics = refs.get("Physics")
    if physics and not (model_dir / physics).exists():
        issues.append(f"MISSING Physics: {physics}")

    display = refs.get("DisplayInfo")
    if display and not (model_dir / display).exists():
        issues.append(f"MISSING DisplayInfo: {display}")

    for group, items in (refs.get("Motions", {}) or {}).items():
        for i, item in enumerate(items or []):
            if isinstance(item, dict):
                fref = item.get("File")
                if fref and not (model_dir / fref).exists():
                    issues.append(f"MISSING Motion [{group}][{i}]: {fref}")
                snd = item.get("Sound")
                if snd and not (model_dir / snd).exists():
                    issues.append(f"MISSING Sound [{group}][{i}]: {snd}")

    for i, e in enumerate(refs.get("Expressions", []) or []):
        fref = e.get("File") if isinstance(e, dict) else None
        if fref and not (model_dir / fref).exists():
            issues.append(f"MISSING Expression [{i}] {e.get('Name')}: {fref}")

    return issues


def main():
    app_dir = Path(__file__).resolve().parents[1]
    base = app_dir / "models" / "live2d"
    print(f"Live2D root: {base}")
    if not base.is_dir():
        print("NOT FOUND")
        return 1

    total = 0
    ok = 0
    broken = 0
    encrypted = 0

    for name in sorted(os.listdir(base)):
        p = base / name
        if not p.is_dir():
            continue
        models = find_model3s(p)
        print(f"\n=== {name} ===")
        if not models:
            print("  NO model3.json found")
            continue
        for m in models:
            total += 1
            rel = m.relative_to(p)
            print(f"  MODEL: {rel}")
            issues = check_model(m)
            if not issues:
                ok += 1
                print("    OK")
            else:
                if any("ENCRYPTED" in x for x in issues):
                    encrypted += 1
                else:
                    broken += 1
                for iss in issues:
                    print(f"    - {iss}")

    print("\n--- Summary ---")
    print(f"Total: {total}  OK: {ok}  Encrypted: {encrypted}  Broken: {broken}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
