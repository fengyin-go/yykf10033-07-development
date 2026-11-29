"""审批流程领域服务：审批通过后自动触发合同签订和抵押物关联。

补件轮次规则：审批前校验来源评估单仍然有效，上一轮失效依据不得用于审批。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.locking import domain_lock


class ApprovalService(BaseModuleService):
    MODULE = "approval"
    ENTITY = "审批单"
    OPERATION_TERM = "审批通过"
    LIST_FIELDS = [
        "关联申请", "来源评估单", "受理轮次", "依据证件号", "审批节点", "审批人员",
        "审批意见", "审批时间", "审批结果", "下一节点", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联申请", "审批节点", "审批人员"]
    STATUS_ORDER = ["草稿", "审批中", "已通过", "已拒绝"]
    ACTION_RULES = {"审批通过": "已通过", "审批拒绝": "已拒绝", "退回补充": "审批中"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        with domain_lock():
            if action == "审批通过":
                import app.store as _store_mod
                approval = _store_mod.store.find("approval", entry_id)
                if approval is None:
                    return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
                source_id = approval.get("来源评估单")
                if source_id is not None:
                    source = _store_mod.store.find("risk_assess", int(source_id))
                    if source is None or not source.get("有效", True) or source.get("status") == "已失效":
                        return (
                            None,
                            f"审批单 {entry_id} 引用的风险评估#{source_id}已是上一轮失效依据，"
                            "不得据此审批，请等待本轮有效评估重新上报",
                        )
            result = super().run_action(entry_id, action)
            entry, msg = result
            if entry is not None and action == "审批通过":
                from app.services.data_flow import run_flow_for_action
                run_flow_for_action(self.MODULE, entry_id, entry.get("status", ""))
            return result
