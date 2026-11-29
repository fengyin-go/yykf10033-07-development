"""还款记录领域服务：逾期时自动创建催收管理草稿。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class RepaymentService(BaseModuleService):
    MODULE = "repayment"
    ENTITY = "还款记录"
    OPERATION_TERM = "核对逾期"
    LIST_FIELDS = ["关联合同", "应还日期", "应还金额", "实还日期", "实还金额", "还款方式", "逾期天数", "备注说明"]
    REQUIRED_FIELDS = ["关联合同", "应还日期", "应还金额"]
    STATUS_ORDER = ["草稿", "已核对", "逾期中", "已结清"]
    ACTION_RULES = {"核对逾期": "已核对", "发起催收": "已核对", "标记结清": "已结清"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        entry = self.get_entry(entry_id)
        if entry is None:
            return None, f"还款记录 {entry_id} 不存在或已归档"
        if action == "核对逾期":
            # 如果逾期天数>0，状态变为"逾期中"，否则"已核对"
            overdue_days = entry.get("逾期天数", "0")
            try:
                days = int(overdue_days)
            except (TypeError, ValueError):
                days = 0
            if days > 0:
                entry["status"] = "逾期中"
                entry["pending"] = False
                entry["abnormal"] = True
                from app.services.data_flow import run_flow_for_action
                run_flow_for_action(self.MODULE, entry_id, "逾期中")
                return entry, "还款记录标记为逾期中"
            else:
                entry["status"] = "已核对"
                entry["pending"] = False
                entry["abnormal"] = False
                return entry, "还款记录已核对"
        result = super().run_action(entry_id, action)
        return result
