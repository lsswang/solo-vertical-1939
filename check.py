#!/usr/bin/env python3
"""顶层验收入口：运行教学链整改会签服务的全部工况断言。

用法：
    python3 check.py            # 运行全部场景断言并打印中文报告
    python3 -m unittest discover -s tests -v   # 额外的单元/HTTP 测试
"""

from __future__ import annotations

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
try:
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
except Exception:
    pass

from teaching_chain.scenarios import run_acceptance  # noqa: E402

if __name__ == "__main__":
    ok = run_acceptance()
    print("\nCHECK RESULT:", "ALL ACCEPTANCE CHECKS PASSED" if ok else "FAILURES PRESENT")
    sys.exit(0 if ok else 1)
