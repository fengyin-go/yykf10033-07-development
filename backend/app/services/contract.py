"""合同签订领域服务：合同生效后自动生成还款计划。"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService


class ContractService(BaseModuleService):
    MODULE = "contract"
    ENTITY = "合同"
    OPERATION_TERM = "审核合同"
    LIST_FIELDS = ["关联申请", "合同编号", "借款金额", "年利率", "还款方式", "签约日期", "合同状态", "备注说明"]
    REQUIRED_FIELDS = ["关联申请", "合同编号", "借款金额"]
    STATUS_ORDER = ["草稿", "待审核", "已生效", "已结清"]
    ACTION_RULES = {"审核合同": "已生效", "退回修正": "草稿", "标记结清": "已结清"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        result = super().run_action(entry_id, action)
        entry, msg = result
        if entry is not None and action == "审核合同":
            from app.services.data_flow import run_flow_for_action
            run_flow_for_action(self.MODULE, entry_id, entry.get("status", ""))
        return result
