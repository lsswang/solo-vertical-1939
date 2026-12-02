"""pytest 引导：保证从任意目录启动 pytest 时都能导入仓库根目录下的包。

本项目测试同时兼容 ``python3 -m unittest discover -s tests`` 与 ``pytest``。
"""

import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

try:  # 某些精简 locale 下保证中文报告可输出
    sys.stdout.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
    sys.stderr.reconfigure(encoding="utf-8", errors="replace")  # type: ignore[attr-defined]
except Exception:
    pass
