"""付款台账：实付订单、留账记录、按案累计，保证重复会签不二次付款。"""

from __future__ import annotations

from datetime import datetime

from .model import HoldRecord, PaymentOrder


class PaymentLedger:
    def __init__(self) -> None:
        self.orders: list[PaymentOrder] = []
        self.holds: list[HoldRecord] = []

    def paid_total(self, case_id: str) -> int:
        return sum(o.amount for o in self.orders if o.case_id == case_id)

    def orders_for(self, case_id: str) -> list[PaymentOrder]:
        return [o for o in self.orders if o.case_id == case_id]

    def holds_for(self, case_id: str) -> list[HoldRecord]:
        return [h for h in self.holds if h.case_id == case_id]

    def register_payment(
        self, *, case_id: str, request_id: str, amount: int, at: datetime
    ) -> PaymentOrder:
        seq = len(self.orders_for(case_id)) + 1
        order = PaymentOrder(
            payment_id=f"PAY-{case_id}-{seq:03d}",
            case_id=case_id,
            request_id=request_id,
            amount=amount,
            created_at=at,
            ref_no=f"TC-PAY-{case_id}-{seq:03d}",
        )
        self.orders.append(order)
        return order

    def register_hold(
        self, *, case_id: str, request_id: str, codes: list[str],
        message: str, at: datetime, amount_held: int = 0,
    ) -> HoldRecord:
        seq = len(self.holds_for(case_id)) + 1
        hold = HoldRecord(
            hold_id=f"HOLD-{case_id}-{seq:03d}",
            case_id=case_id,
            request_id=request_id,
            created_at=at,
            codes=list(codes),
            message=message,
            amount_held=amount_held,
        )
        self.holds.append(hold)
        return hold
