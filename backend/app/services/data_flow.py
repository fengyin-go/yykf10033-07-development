"""跨模块数据流编排：将信贷审批协作台中各模块的业务流转自动化。

每条数据流方法命名遵循 Flow_<序号>_<简要描述> 规范，并附带文档字符串说明触发条件、执行步骤与预期结果。
"""
from __future__ import annotations

import datetime as _dt
from typing import Any

import app.store as _store_mod


def _get_store():
    """获取当前数据仓库实例（支持 importlib.reload 后动态获取最新 store）。"""
    return _store_mod.store


def _next_id(module_name: str) -> int:
    rows = _get_store().rows(module_name)
    return max((int(row.get("id", 0)) for row in rows), default=0) + 1


def _today() -> str:
    return _dt.date.today().isoformat()


def _parse_app_id(linked_app: str) -> int | None:
    """从「申请#4-张三」这类关联标签解析申请 ID。"""
    if "申请#" not in linked_app:
        return None
    digits = ""
    for ch in linked_app.split("申请#", 1)[1]:
        if ch.isdigit():
            digits += ch
        else:
            break
    return int(digits) if digits else None


def _build_risk_entry(application_id: int, round_no: int) -> dict[str, Any] | None:
    """按指定受理轮次构造一份只引用本轮证件与补件材料的风评待办。"""
    app = _get_store().find("application", application_id)
    if app is None:
        return None
    applicant = app.get("申请人", "")
    id_no = app.get("当前证件号", app.get("身份证号", ""))
    materials = app.get("补件材料", "—")
    return {
        "id": _next_id("risk_assess"),
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        # 轮次归属：该评估只属于这一轮受理确认的证件+材料包。
        "受理轮次": round_no,
        "关联申请": f"申请#{application_id}-{applicant}",
        "证件号": id_no,
        "材料依据": materials,
        "有效": True,
        "信用评分": "自动生成",
        "收入负债比": "待评估",
        "抵押物估值": "待评估",
        "评估结论": "待评估",
        "评估人员": "系统自动指派",
        "评估日期": _today(),
        "备注说明": f"由申请#{application_id}第{round_no}轮受理自动触发创建",
    }


# ---------------------------------------------------------------------------
# Flow-01: 贷款申请受理后自动创建风险评估草稿
# ---------------------------------------------------------------------------
def flow_01_apply_to_risk_assess(application_id: int) -> dict[str, Any] | None:
    """贷款申请(application)「受理中」后自动创建风险评估(risk_assess)草稿。

    触发条件：application 状态变更为"受理中"。
    执行步骤：
      1. 读取申请记录，获取申请人信息和贷款金额。
      2. 在 risk_assess 表创建一条"草稿"状态记录，关联申请 ID。
    返回：创建的风险评估记录，若申请不存在则返回 None。
    """
    app = _get_store().find("application", application_id)
    if app is None:
        return None
    round_no = int(app.get("受理轮次", 1) or 1)
    entry = _build_risk_entry(application_id, round_no)
    if entry is None:
        return None
    _get_store().rows("risk_assess").append(entry)
    return entry


# ---------------------------------------------------------------------------
# Flow-02: 风险评估复核通过后自动创建审批流程
# ---------------------------------------------------------------------------
def flow_02_risk_to_approval(risk_id: int) -> dict[str, Any] | None:
    """风险评估(risk_assess)「已复核」后自动创建审批流程(approval)草稿。

    触发条件：risk_assess 状态变更为"已复核"。
    执行步骤：
      1. 读取风险评估记录，获取关联申请信息。
      2. 在 approval 表创建一条"草稿"状态审批记录，关联风险评估。
    返回：创建的审批记录，若风险评估不存在则返回 None。
    """
    risk = _get_store().find("risk_assess", risk_id)
    if risk is None:
        return None
    linked_app = risk.get("关联申请", "")
    score = risk.get("信用评分", "N/A")
    rows = _get_store().rows("approval")
    entry = {
        "id": _next_id("approval"),
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "关联申请": linked_app,
        # 记录审批依据的来源评估单及其受理轮次/证件，供审批环节二次校验。
        "来源评估单": risk_id,
        "受理轮次": risk.get("受理轮次", 1),
        "依据证件号": risk.get("证件号", "—"),
        "审批节点": "风控复核节点",
        "审批人员": "审批主管",
        "审批意见": f"基于风险评估#{risk_id}（信用评分:{score}）发起审批",
        "审批时间": _today(),
        "审批结果": "待审批",
        "下一节点": "终审节点",
        "备注说明": f"由风险评估#{risk_id}复核通过自动触发",
    }
    rows.append(entry)
    return entry


# ---------------------------------------------------------------------------
# Flow-03: 审批通过后自动触发合同签订和抵押物关联
# ---------------------------------------------------------------------------
def flow_03_approval_to_contract_collateral(approval_id: int) -> dict[str, Any] | None:
    """审批流程(approval)「已通过」后自动触发合同签订(contract)和抵押物管理(collateral)关联。

    触发条件：approval 状态变更为"已通过"。
    执行步骤：
      1. 读取审批记录，提取关联申请信息。
      2. 在 contract 表创建"草稿"状态合同记录。
      3. 在 collateral 表创建"草稿"状态抵押物记录。
    返回：包含合同和抵押物创建结果的字典，若审批不存在则返回 None。
    """
    approval = _get_store().find("approval", approval_id)
    if approval is None:
        return None
    linked_app = approval.get("关联申请", "")
    # 创建合同
    rows_contract = _get_store().rows("contract")
    contract_no = f"CONT-{_next_id('contract'):04d}"
    new_contract = {
        "id": _next_id("contract"),
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "关联申请": linked_app,
        "合同编号": contract_no,
        "借款金额": 0,
        "年利率": "待定",
        "还款方式": "等额本息",
        "签约日期": _today(),
        "合同状态": "待签订",
        "备注说明": f"由审批#{approval_id}通过自动触发创建",
    }
    rows_contract.append(new_contract)
    # 创建抵押物管理记录
    rows_collateral = _get_store().rows("collateral")
    new_collateral = {
        "id": _next_id("collateral"),
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "关联申请": linked_app,
        "抵押物类型": "房产",
        "评估价值": "待评估",
        "抵押率": "70%",
        "登记日期": _today(),
        "解押日期": "—",
        "权属状态": "待登记",
        "备注说明": f"由审批#{approval_id}通过自动触发关联",
    }
    rows_collateral.append(new_collateral)
    return {"contract": new_contract, "collateral": new_collateral}


# ---------------------------------------------------------------------------
# Flow-04: 合同生效后自动生成还款计划
# ---------------------------------------------------------------------------
def flow_04_contract_to_repayment(contract_id: int) -> list[dict[str, Any]]:
    """合同签订(contract)「已生效」后自动生成还款计划(repayment)记录。

    触发条件：contract 状态变更为"已生效"。
    执行步骤：
      1. 读取合同记录，获取借款金额。
      2. 按月生成12期还款计划记录，状态为"草稿"。
    返回：生成的还款计划列表。
    """
    contract = _get_store().find("contract", contract_id)
    if contract is None:
        return []
    loan_amount_raw = contract.get("借款金额", 0)
    try:
        loan_amount = float(loan_amount_raw)
    except (TypeError, ValueError):
        loan_amount = 0
    monthly = round(loan_amount / 12, 2) if loan_amount > 0 else 0
    rows = _get_store().rows("repayment")
    base_date = _dt.date.today()
    plans = []
    for i in range(12):
        due = base_date + _dt.timedelta(days=30 * (i + 1))
        plan = {
            "id": _next_id("repayment"),
            "status": "草稿",
            "pending": True,
            "abnormal": False,
            "关联合同": f"合同#{contract_id}",
            "应还日期": due.isoformat(),
            "应还金额": monthly,
            "实还日期": "—",
            "实还金额": 0,
            "还款方式": "等额本息",
            "逾期天数": "0",
            "备注说明": f"由合同#{contract_id}生效自动生成第{i+1}期",
        }
        rows.append(plan)
        plans.append(plan)
    return plans


# ---------------------------------------------------------------------------
# Flow-05: 还款逾期时自动创建催收管理草稿
# ---------------------------------------------------------------------------
def flow_05_repayment_to_collection(repayment_id: int) -> dict[str, Any] | None:
    """还款记录(repayment)逾期时自动创建催收管理(collection)草稿。

    触发条件：repayment 状态变更为"逾期中"。
    执行步骤：
      1. 读取还款记录，获取关联合同和逾期金额。
      2. 在 collection 表创建"草稿"状态催收记录。
    返回：创建的催收记录，若还款不存在则返回 None。
    """
    repayment = _get_store().find("repayment", repayment_id)
    if repayment is None:
        return None
    linked_contract = repayment.get("关联合同", "")
    overdue_amount = repayment.get("应还金额", 0)
    overdue_days = repayment.get("逾期天数", "0")
    rows = _get_store().rows("collection")
    entry = {
        "id": _next_id("collection"),
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "关联合同": linked_contract,
        "逾期金额": overdue_amount,
        "逾期天数": overdue_days,
        "催收方式": "电话催收",
        "催收日期": _today(),
        "催收结果": "待催收",
        "催收人员": "系统自动指派",
        "备注说明": f"由还款#{repayment_id}逾期自动触发创建",
    }
    rows.append(entry)
    return entry


# ---------------------------------------------------------------------------
# Flow-06: 贷后检查审核通过后联动报表逾期率更新
# ---------------------------------------------------------------------------
def flow_06_review_to_report(review_id: int) -> dict[str, Any] | None:
    """贷后检查(review_report)「已审核」后联动报表统计(report)的逾期率更新。

    触发条件：review_report 状态变更为"已审核"。
    执行步骤：
      1. 读取贷后检查记录，获取风险变化数据。
      2. 遍历所有 report 表记录，更新逾期率计算。
      3. 新生成一份统计报表记录。
    返回：更新结果摘要，若检查单不存在则返回 None。
    """
    review = _get_store().find("review_report", review_id)
    if review is None:
        return None
    # 计算当前逾期率
    repayment_rows = _get_store().rows("repayment")
    total_repay = len(repayment_rows)
    overdue_count = sum(1 for r in repayment_rows if r.get("status") == "逾期中")
    overdue_rate = f"{(overdue_count / total_repay * 100):.1f}%" if total_repay > 0 else "0%"
    # 更新已有报表
    report_rows = _get_store().rows("report")
    for r in report_rows:
        r["逾期率"] = overdue_rate
    # 生成新的报表记录
    new_report = {
        "id": _next_id("report"),
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "报表名称": f"贷后联动报表-{_today()}",
        "统计周期": f"月度-{_today()[:7]}",
        "放款总额": str(total_repay),
        "还款总额": str(sum(float(r.get("应还金额", 0)) for r in repayment_rows)),
        "逾期率": overdue_rate,
        "坏账率": "0%",
        "生成日期": _today(),
        "备注说明": f"由贷后检查#{review_id}审核通过自动联动更新",
    }
    report_rows.append(new_report)
    return {"overdue_rate": overdue_rate, "new_report_id": new_report["id"]}


# ---------------------------------------------------------------------------
# Flow-07: 违约记录联动黑名单和授信额度冻结
# ---------------------------------------------------------------------------
def flow_07_default_to_blacklist_credit_freeze(repayment_id: int) -> dict[str, Any] | None:
    """还款违约联动黑名单管理(blacklist)列入和授信额度(credit_line)冻结。

    触发条件：repayment 状态为"逾期中"且逾期天数超过阈值。
    执行步骤：
      1. 读取还款记录，获取关联客户信息。
      2. 在 blacklist 表创建"待审核"状态黑名单记录。
      3. 冻结关联客户的 credit_line 额度。
    返回：联动结果摘要，若还款不存在则返回 None。
    """
    repayment = _get_store().find("repayment", repayment_id)
    if repayment is None:
        return None
    # 尝试从关联合同中解析客户信息
    linked_contract = repayment.get("关联合同", "")
    applicant_name = f"违约客户-还款#{repayment_id}"
    applicant_idno = f"DEFAULT-{repayment_id:04d}"
    # 查找关联的申请和客户信息
    contract_rows = _get_store().rows("contract")
    for c in contract_rows:
        if linked_contract in c.get("合同编号", ""):
            linked_app = c.get("关联申请", "")
            app_rows = _get_store().rows("application")
            for a in app_rows:
                if linked_app in str(a.get("id", "")):
                    applicant_name = a.get("申请人", applicant_name)
                    applicant_idno = a.get("身份证号", applicant_idno)
                    break
            break
    # 列入黑名单
    blacklist_rows = _get_store().rows("blacklist")
    black_entry = {
        "id": _next_id("blacklist"),
        "status": "待审核",
        "pending": True,
        "abnormal": True,
        "人员姓名": applicant_name,
        "身份证号": applicant_idno,
        "列入原因": f"还款记录#{repayment_id}逾期违约",
        "列入日期": _today(),
        "列入来源": "系统自动识别",
        "解除条件": "清偿全部逾期欠款",
        "名单状态": "待审核",
        "备注说明": f"由还款#{repayment_id}违约自动触发列入",
    }
    blacklist_rows.append(black_entry)
    # 冻结授信额度
    credit_line_rows = _get_store().rows("credit_line")
    frozen_count = 0
    for cl in credit_line_rows:
        if cl.get("status") == "已生效":
            cl["status"] = "已冻结"
            cl["pending"] = False
            cl["abnormal"] = True
            cl["额度状态"] = "冻结中"
            cl["备注说明"] = f"因还款#{repayment_id}违约联动冻结"
            frozen_count += 1
    return {
        "blacklist_entry_id": black_entry["id"],
        "frozen_credit_lines": frozen_count,
    }


# ---------------------------------------------------------------------------
# Flow-08: 补件后重新受理，旧轮评估失效并生成本轮风评待办
# ---------------------------------------------------------------------------
def flow_08_reaccept_to_new_risk_round(application_id: int) -> dict[str, Any] | None:
    """申请补件确认后「重新受理」：旧轮风评全部失效，按本轮证件与材料新建一份待办。

    触发条件：application 重新受理、受理轮次递增。
    执行步骤：
      1. 读取申请，确认当前受理轮次与本轮证件号、补件材料。
      2. 把该申请名下所有仍然有效（草稿/待复核等在办状态）的风评标记为「已失效」，
         已提交的评估意见、撰写人与当时材料原样保留，仅置为不可继续复核。
      3. 若本轮已存在有效风评（并发重复受理），不再生成第二份，直接返回该待办。
      4. 否则按本轮完整材料包新建一份草稿风评待办。
    返回：含新待办与失效评估 ID 列表的字典；申请不存在返回 None。
    """
    app = _get_store().find("application", application_id)
    if app is None:
        return None
    round_no = int(app.get("受理轮次", 1) or 1)
    linked_prefix = f"申请#{application_id}-"
    risk_rows = _get_store().rows("risk_assess")

    superseded: list[int] = []
    current_active: dict[str, Any] | None = None
    for risk in risk_rows:
        if not str(risk.get("关联申请", "")).startswith(linked_prefix):
            continue
        if not risk.get("有效", True) or risk.get("status") == "已失效":
            continue
        if int(risk.get("受理轮次", 1) or 1) >= round_no:
            # 本轮已有有效待办：重复受理只保留这一份。
            current_active = risk
            continue
        # 旧轮在办评估：保留全部内容与撰写人，仅切断继续复核的可能。
        risk["有效"] = False
        risk["status"] = "已失效"
        risk["pending"] = False
        risk["备注说明"] = (
            f"{risk.get('备注说明', '')}｜第{round_no}轮重新受理后该评估依据失效，意见留档可查"
        ).strip("｜")
        superseded.append(int(risk["id"]))

    if current_active is None:
        current_active = _build_risk_entry(application_id, round_no)
        if current_active is not None:
            risk_rows.append(current_active)

    if current_active is None:
        return None
    return {
        "application_id": application_id,
        "round": round_no,
        "new_risk_id": current_active["id"],
        "superseded_risk_ids": superseded,
        "risk": current_active,
    }


# ---------------------------------------------------------------------------
# 聚合入口：根据模块和动作自动触发关联数据流
# ---------------------------------------------------------------------------
DATA_FLOW_REGISTRY: dict[tuple[str, str], Any] = {
    # (module, target_status): flow_function
    ("application", "受理中"): flow_01_apply_to_risk_assess,
    ("risk_assess", "已复核"): flow_02_risk_to_approval,
    ("approval", "已通过"): flow_03_approval_to_contract_collateral,
    ("contract", "已生效"): flow_04_contract_to_repayment,
    ("repayment", "逾期中"): flow_05_repayment_to_collection,
    ("review_report", "已审核"): flow_06_review_to_report,
}


def run_flow_for_action(module: str, entry_id: int, new_status: str) -> list[dict[str, Any]]:
    """执行与模块、新状态匹配的所有数据流，返回各流产物列表。"""
    results: list[dict[str, Any]] = []
    key = (module, new_status)
    flow_fn = DATA_FLOW_REGISTRY.get(key)
    if flow_fn:
        result = flow_fn(entry_id)
        if result is not None:
            results.append({"flow": flow_fn.__name__, "result": result})
    return results


def run_flow_07_default_to_blacklist_credit_freeze(repayment_id: int) -> dict[str, Any] | None:
    """独立调用：违约联动黑名单和授信冻结。"""
    return flow_07_default_to_blacklist_credit_freeze(repayment_id)