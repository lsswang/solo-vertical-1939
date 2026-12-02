"""教学链协会整改会签服务（Teaching Chain Remediation Countersign）。

公开入口：
    CountersignService   案件登记 / 会签提交 / 业主查询 / 台账
    run_demo             运行题目全部工况并打印中文报告
    run_acceptance       运行全部断言，返回是否全部通过
"""

from .ledger import PaymentLedger
from .model import (
    CaseFile,
    CountersignRequest,
    Decision,
    Reason,
)
from .service import CountersignService, CaseNotFoundError

__version__ = "1.0.0"

__all__ = [
    "CountersignService",
    "CaseNotFoundError",
    "PaymentLedger",
    "CaseFile",
    "CountersignRequest",
    "Decision",
    "Reason",
    "run_demo",
    "run_acceptance",
]


def run_demo():
    from .scenarios import run_demo as _run_demo

    return _run_demo()


def run_acceptance() -> bool:
    from .scenarios import run_acceptance as _run_acceptance

    return _run_acceptance()
