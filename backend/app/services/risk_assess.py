"""风险评估领域服务：复核通过后自动触发审批流程创建。

补件轮次规则：
  - 评估单按受理轮次绑定一份证件号与材料依据，草稿只关联本轮完整材料。
  - 旧轮评估在申请重新受理时置为「已失效」：内容、撰写人与当时材料保留可查，
    但不能再执行复核/上报，审批也不得采用该失效依据。
  - 同一申请同一轮只允许一份有效待办，重复受理不会产生第二份。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.locking import domain_lock


class RiskAssessService(BaseModuleService):
    MODULE = "risk_assess"
    ENTITY = "评估单"
    OPERATION_TERM = "复核评估"
    LIST_FIELDS = [
        "关联申请", "受理轮次", "证件号", "材料依据", "信用评分", "收入负债比",
        "抵押物估值", "评估结论", "评估人员", "评估日期", "备注说明",
    ]
    REQUIRED_FIELDS = ["关联申请", "信用评分", "收入负债比"]
    STATUS_ORDER = ["草稿", "待复核", "已复核", "已退回", "已失效"]
    ACTION_RULES = {"复核评估": "已复核", "退回重评": "草稿", "上报审批": "已复核"}
    NEGATIVE_ACTIONS = []

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        with domain_lock():
            entry = self._store_find(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            if self.ACTION_RULES.get(action) is None:
                return None, f"动作「{action}」不属于{self.MODULE}可执行范围"
            if not entry.get("有效", True) or entry.get("status") == "已失效":
                return (
                    None,
                    f"评估单 {entry_id} 属于上一轮失效依据（证件号："
                    f"{entry.get('证件号', '—')}），只能留档回查，不可继续复核，"
                    "请办理本轮新生成的评估待办",
                )
            result = super().run_action(entry_id, action)
            entry, msg = result
            if entry is not None and action in ("复核评估", "上报审批") and entry.get("status") == "已复核":
                from app.services.data_flow import run_flow_for_action
                run_flow_for_action(self.MODULE, entry_id, entry.get("status", ""))
            return result

    @staticmethod
    def _store_find(entry_id: int) -> dict[str, Any] | None:
        import app.store as _store_mod
        return _store_mod.store.find("risk_assess", entry_id)
