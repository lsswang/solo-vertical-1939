#!/usr/bin/env python3
"""便捷入口：运行教学链整改会签服务的全工况中文演示。

等价于：python3 -m teaching_chain.cli demo
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
except Exception:
    pass

from teaching_chain.scenarios import run_demo  # noqa: E402

if __name__ == "__main__":
    _, ok = run_demo()
    sys.exit(0 if ok else 1)
