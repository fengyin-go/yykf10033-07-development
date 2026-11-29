"""贷款申请领域服务：受理申请后自动触发风险评估创建。

支持补件轮次：
  受理中 --退回补充--> 待补件 --补件确认--> 待受理 --重新受理--> 受理中(下一轮)。
每次受理确认都会把本轮证件号与补件材料快照进受理历史，保证一份评估
只对应一轮连贯的证件与材料，不允许旧证件与新材料混用。
"""
from __future__ import annotations

from typing import Any

from app.services.base import BaseModuleService
from app.services.locking import domain_lock


class ApplicationService(BaseModuleService):
    MODULE = "application"
    ENTITY = "申请单"
    OPERATION_TERM = "受理申请"
    LIST_FIELDS = [
        "申请人", "身份证号", "贷款金额", "贷款期限", "贷款用途", "申请渠道",
        "申请日期", "受理轮次", "当前证件号", "补件材料", "备注说明",
    ]
    REQUIRED_FIELDS = ["申请人", "身份证号", "贷款金额"]
    STATUS_ORDER = ["草稿", "待受理", "待补件", "受理中", "已结清"]
    ACTION_RULES = {
        "受理申请": "受理中",
        "退回补充": "待补件",
        "补件确认": "待受理",
        "重新受理": "受理中",
        "标记结清": "已结清",
    }
    NEGATIVE_ACTIONS = []

    def create_entry(self, values: dict[str, Any]) -> tuple[dict[str, Any] | None, list[str]]:
        entry, missing = super().create_entry(values)
        if entry is not None:
            # 新登记申请尚未受理，轮次从 0 开始，当前证件沿用登记证件。
            entry["受理轮次"] = 0
            entry["当前证件号"] = entry.get("身份证号", "")
            entry["补件材料"] = "—"
            entry["受理历史"] = []
        return entry, missing

    def run_action(
        self,
        entry_id: int,
        action: str,
        values: dict[str, Any] | None = None,
    ) -> tuple[dict[str, Any] | None, str]:
        values = values or {}
        with domain_lock():
            entry = self._store_find(entry_id)
            if entry is None:
                return None, f"{self.ENTITY} {entry_id} 不存在或已归档"
            target = self.ACTION_RULES.get(action)
            if target is None:
                return None, f"动作「{action}」不属于{self.MODULE}可执行范围"

            status = entry.get("status")
            if action == "受理申请":
                if int(entry.get("受理轮次", 0) or 0) > 0:
                    return None, "该申请已受理过，补件后请使用「重新受理」进入下一轮"
                if status not in ("待受理", "草稿"):
                    return None, f"当前状态「{status}」不可首次受理"
            elif action == "退回补充":
                if status != "受理中":
                    return None, f"当前状态「{status}」不可退回补充，仅受理中的申请可退回"
            elif action == "补件确认":
                if status != "待补件":
                    return None, f"当前状态「{status}」不可补件确认，仅待补件申请可确认"
                new_id = str(values.get("当前证件号") or values.get("身份证号") or "").strip()
                materials = str(values.get("补件材料") or "").strip()
                if not new_id:
                    return None, "补件确认必须提交更正后的证件号"
                if not materials:
                    return None, "补件确认必须同时补交证明材料，证件与材料需构成完整一轮"
                if new_id == str(entry.get("当前证件号", "")):
                    return None, "更正后的证件号与当前证件一致，无需发起补件轮次"
                # 先落到申请上，待重新受理时与材料一起快照进受理历史。
                entry["身份证号"] = new_id
                entry["当前证件号"] = new_id
                entry["补件材料"] = materials
            elif action == "重新受理":
                if status != "待受理":
                    return None, f"当前状态「{status}」不可重新受理，请先完成补件确认"
                materials = str(entry.get("补件材料", "") or "").strip()
                if not materials or materials == "—":
                    return None, "重新受理前必须确认本轮补件材料，禁止旧证件与新材料混轮"
            elif action == "标记结清" and status not in ("受理中",):
                return None, f"当前状态「{status}」不可标记结清"

            entry["status"] = target
            entry["pending"] = target != self.STATUS_ORDER[-1]
            entry["abnormal"] = action in self.NEGATIVE_ACTIONS

            if action in ("受理申请", "重新受理"):
                entry["受理轮次"] = int(entry.get("受理轮次", 0) or 0) + 1
                round_no = int(entry["受理轮次"])
                # 每轮受理确认留一份连贯的证件+材料快照，后续评估只认这一份依据。
                history = entry.get("受理历史")
                if not isinstance(history, list):
                    history = []
                history.append({
                    "轮次": round_no,
                    "证件号": entry.get("当前证件号", entry.get("身份证号", "")),
                    "补件材料": entry.get("补件材料", "—"),
                    "受理动作": action,
                })
                entry["受理历史"] = history
                from app.services.data_flow import (
                    flow_01_apply_to_risk_assess,
                    flow_08_reaccept_to_new_risk_round,
                )
                if action == "受理申请":
                    flow_01_apply_to_risk_assess(entry_id)
                else:
                    flow_08_reaccept_to_new_risk_round(entry_id)

            return entry, f"{self.ENTITY}已{action}"

    @staticmethod
    def _store_find(entry_id: int) -> dict[str, Any] | None:
        import app.store as _store_mod
        return _store_mod.store.find("application", entry_id)
