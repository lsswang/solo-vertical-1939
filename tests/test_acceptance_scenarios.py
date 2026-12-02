"""运行 scenarios 中全部工况断言（与 check.py 同一套验收）。"""

import unittest

from teaching_chain.scenarios import SCENARIO_FUNCS


class TestAcceptanceScenarios(unittest.TestCase):
    def test_all_named_scenarios_pass(self):
        failures = []
        for func in SCENARIO_FUNCS:
            report = func()
            for check in report.checks:
                if not check.ok:
                    failures.append(f"[{report.key}] {check.name} :: {check.detail}")
        if failures:
            self.fail("工况断言失败:\n" + "\n".join(failures))


if __name__ == "__main__":
    unittest.main()
