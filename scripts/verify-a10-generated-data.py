#!/usr/bin/env python3
# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 VerseBox contributors
"""Verify A10-generated runtime data against the source inventory."""
from __future__ import annotations

import importlib.util
import json
from pathlib import Path
import sys

MODULE = Path(__file__).resolve().parents[1]
PREPARE = MODULE / "scripts" / "prepare-a10.py"
INVENTORY = MODULE / "prebuilt" / "a10-guest-runtime-inputs.json"
# 生成物的总数是闸门：把映射删掉一条，闸门必须跟着红，而不是跟着变小。
EXPECTED_GENERATED = 14
EXPECTED_REPLACED = {"guest-runtime/guest.prop"}


def load_prepare():
    spec = importlib.util.spec_from_file_location("a10_prepare", PREPARE)
    if spec is None or spec.loader is None:
        raise RuntimeError("cannot load " + str(PREPARE))
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def main() -> int:
    prepare = load_prepare()
    inventory = json.loads(INVENTORY.read_text(encoding="utf-8"))
    entries = {item["name"]: item for item in inventory.get("data", [])}
    replaced = set(prepare.GENERATED_REPLACED)
    if replaced != EXPECTED_REPLACED:
        raise SystemExit("生成器接管范围变了：%s" % sorted(replaced))
    if len(prepare.GENERATED_DATA) != EXPECTED_GENERATED:
        raise SystemExit("生成数据映射应为 %d 条，实际 %d 条" % (EXPECTED_GENERATED, len(prepare.GENERATED_DATA)))
    checked, taken_over = [], []
    for name, relative in prepare.GENERATED_DATA.items():
        entry = entries.get(name)
        if entry is None:
            raise SystemExit("generated mapping missing from identity table: " + name)
        source = MODULE / relative
        if name in replaced:
            # 生成器接管之后身份表里那条哈希只是历史值，真实哈希由 prepare 写进清单。
            if not source.is_file():
                raise SystemExit("generated data missing: " + name)
            taken_over.append(name)
            continue
        if not prepare.matches(str(source), entry):
            raise SystemExit("generated data does not match bytes/sha256: " + name)
        checked.append(name)
    expected = len(prepare.GENERATED_DATA) - len(replaced)
    if len(checked) != expected:
        raise SystemExit("expected %d verified generated data entries, got %d" % (expected, len(checked)))
    print("A10 generated data verified:", len(checked), "taken over:", len(taken_over))
    for name in checked:
        print("  ", name)
    for name in taken_over:
        print("   replaced by generator:", name)
    return 0


if __name__ == "__main__":
    sys.exit(main())
