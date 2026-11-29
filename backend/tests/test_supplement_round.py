"""补件轮次与风评接续专项测试。

场景（对应需求描述）：
  50 万元申请仍在风评，客户发现身份证填写错误，需要更正证件并补交证明；
  原风控人员正在提交评估意见，客户经理同时按下重新受理。
  验证：
    1. 每次受理确认对应一份连贯的证件+补件材料包，旧证件不得与新材料混成同一份依据；
    2. 重新受理后旧轮评估置失效但意见、撰写人、当时材料保留可查；
    3. 同一申请只有一份可继续复核的有效评估待办，重复受理不产生第二份；
    4. 按旧证件继续复核被拒，按本轮新材料复核成功；
    5. 审批不得采用上轮失效依据；
    6. 两位经办并发操作时上述约束仍然成立。
"""
from __future__ import annotations

import os
import sys
import threading
import importlib

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

import app.seed as seed_mod
import app.store as store_mod


def _reload_store():
    importlib.reload(seed_mod)
    importlib.reload(store_mod)
    from app.store import store
    return store


def _run_tests():
    results = {"pass": 0, "fail": 0, "errors": []}

    def check(condition, msg):
        if condition:
            results["pass"] += 1
        else:
            results["fail"] += 1
            results["errors"].append(msg)
            print(f"  FAIL: {msg}")

    # ---------- 构造 50 万申请并完成首轮受理 ----------
    print("=== 场景准备：50万申请首轮受理并生成风评 ===")
    store = _reload_store()
    from app.services import service_for

    app_svc = service_for("application")
    risk_svc = service_for("risk_assess")
    appr_svc = service_for("approval")

    app_entry, missing = app_svc.create_entry({
        "申请人": "张三",
        "身份证号": "11010119900101001X",
        "贷款金额": 50.0,
        "贷款期限": "2027-11-29",
        "贷款用途": "个人住房装修",
        "申请渠道": "线下网点",
        "申请日期": "2026-11-29",
        "备注说明": "50万装修贷款",
    })
    check(not missing, f"申请登记不应缺字段 (missing={missing})")
    app_id = app_entry["id"]
    check(int(app_entry["受理轮次"]) == 0, "新登记申请受理轮次应为0")

    app_entry, msg = app_svc.run_action(app_id, "受理申请")
    check(app_entry is not None, f"首轮受理应成功 (msg={msg})")
    check(app_entry["status"] == "受理中", f"受理后状态应为受理中 (got {app_entry['status']})")
    check(int(app_entry["受理轮次"]) == 1, "首轮受理后轮次应为1")
    check(len(app_entry["受理历史"]) == 1, "受理历史应留存第1轮快照")
    check(app_entry["受理历史"][0]["证件号"] == "11010119900101001X", "首轮快照证件应为旧证件")

    risks_for_app = [
        r for r in store.rows("risk_assess")
        if str(r.get("关联申请", "")).startswith(f"申请#{app_id}-")
    ]
    check(len(risks_for_app) == 1, f"首轮受理应只生成1份风评待办 (got {len(risks_for_app)})")
    old_risk = risks_for_app[0]
    old_risk_id = old_risk["id"]
    check(old_risk["受理轮次"] == 1, "首轮风评应归属第1轮")
    check(old_risk["证件号"] == "11010119900101001X", "首轮风评应绑定旧证件")
    check(old_risk["有效"] is True, "首轮风评初始应为有效")

    # 风控人员在旧轮评估上撰写意见（模拟"正在提交意见"）
    old_risk["评估人员"] = "风控专员A"
    old_risk["评估结论"] = "低风险，建议通过"
    old_risk["信用评分"] = "A级-720分"
    old_risk["材料依据"] = "首轮基础材料"

    # ---------- 状态机：退回补充 -> 补件确认 -> 重新受理 ----------
    print("=== 补件流程：退回补充、补件确认、重新受理 ===")
    app_entry, msg = app_svc.run_action(app_id, "退回补充")
    check(app_entry is not None and app_entry["status"] == "待补件", f"退回补充后应为待补件 (msg={msg})")

    # 未补件直接重新受理应被拒（此时状态也不允许）
    blocked, msg = app_svc.run_action(app_id, "重新受理")
    check(blocked is None, f"待补件状态不可直接重新受理 (msg={msg})")

    # 补件确认缺材料应被拒：证件与材料必须构成完整一轮
    blocked, msg = app_svc.run_action(
        app_id, "补件确认", {"当前证件号": "110101199001010011", "补件材料": ""}
    )
    check(blocked is None, "缺补交证明时补件确认应被拒绝")

    # 证件未变化应被拒
    blocked, msg = app_svc.run_action(
        app_id, "补件确认",
        {"当前证件号": "11010119900101001X", "补件材料": "公安身份证明+情况说明"},
    )
    check(blocked is None, "证件号未更正时不应开启补件轮次")

    app_entry, msg = app_svc.run_action(
        app_id, "补件确认",
        {"当前证件号": "110101199001010011", "补件材料": "公安身份证明+情况说明"},
    )
    check(app_entry is not None and app_entry["status"] == "待受理", f"补件确认后应为待受理 (msg={msg})")
    check(app_entry["当前证件号"] == "110101199001010011", "补件确认后当前证件应更新为新证件")
    check(app_entry["身份证号"] == "110101199001010011", "申请单证件号应同步更正")

    # ---------- 两位经办并发：风控提交旧意见 vs 客户经理重新受理 ----------
    print("=== 并发：原意见提交与重新受理同时发生 ===")
    outcomes: list[tuple[str, object, str]] = []

    def officer_submit():
        # 风控人员尝试按旧证件继续复核旧评估
        entry, message = risk_svc.run_action(old_risk_id, "复核评估")
        outcomes.append(("officer", entry, message))

    def manager_reaccept():
        # 客户经理按下重新受理（携带本轮完整材料）
        entry, message = app_svc.run_action(app_id, "重新受理")
        outcomes.append(("manager", entry, message))

    t1 = threading.Thread(target=officer_submit)
    t2 = threading.Thread(target=manager_reaccept)
    t1.start()
    t2.start()
    t1.join()
    t2.join()

    manager_outcomes = [o for o in outcomes if o[0] == "manager"]
    officer_outcomes = [o for o in outcomes if o[0] == "officer"]
    check(len(manager_outcomes) == 1 and manager_outcomes[0][1] is not None,
          f"重新受理应恰好成功一次 (outcomes={outcomes})")
    check(manager_outcomes[0][1]["status"] == "受理中", "重新受理后申请回到受理中")
    check(int(manager_outcomes[0][1]["受理轮次"]) == 2, "重新受理后轮次应递增为2")

    # 并发下两种交错都合法：
    #   A. 风控先拿锁 -> 旧单复核成功并自动产生审批，随后重新受理把旧单置失效、意见留档；
    #   B. 客户经理先拿锁 -> 旧单先失效，风控复核被拒。
    # 两种时序的共同不变量：旧单最终失效且内容留档、仅一份新轮有效待办、
    # 引用旧单的审批一律不得通过。
    check(any("失效" in o[2] for o in officer_outcomes)
          or all(o[1] is not None and store.find("risk_assess", old_risk_id)["status"] == "已失效"
                 for o in officer_outcomes),
          "风控操作要么被拒、要么其成果随后被失效处理")

    # ---------- 待办唯一性与旧意见留档 ----------
    print("=== 待办唯一性、旧轮失效留档、本轮材料一致性 ===")
    risks_for_app = [
        r for r in store.rows("risk_assess")
        if str(r.get("关联申请", "")).startswith(f"申请#{app_id}-")
    ]
    active = [r for r in risks_for_app if r.get("有效", True) and r.get("status") != "已失效"]
    check(len(risks_for_app) == 2, f"应保留新旧共2份评估记录 (got {len(risks_for_app)})")
    check(len(active) == 1, f"同一申请只能有1份有效待办 (got {len(active)})")

    old_after = store.find("risk_assess", old_risk_id)
    check(old_after["status"] == "已失效", "旧轮评估应置为已失效")
    check(old_after["有效"] is False, "旧轮评估有效标记应为False")
    check(old_after["pending"] is False, "失效评估不应再占待办")
    # 旧意见仍可回查：撰写人、结论、当时材料、旧证件原样保留
    check(old_after["评估人员"] == "风控专员A", "旧评估撰写人应保留可查")
    check(old_after["评估结论"] == "低风险，建议通过", "旧评估意见内容应保留可查")
    check(old_after["材料依据"] == "首轮基础材料", "旧评估当时材料应保留可查")
    check(old_after["证件号"] == "11010119900101001X", "旧评估证件快照应保持旧证件")

    new_risk = active[0]
    new_risk_id = new_risk["id"]
    check(new_risk["id"] != old_risk_id, "本轮应生成新的评估待办而非复用旧单")
    check(new_risk["受理轮次"] == 2, "新待办应归属第2轮")
    check(new_risk["证件号"] == "110101199001010011",
          f"新待办必须绑定本轮新证件 (got {new_risk['证件号']})")
    check("公安身份证明" in str(new_risk["材料依据"]), "新待办必须关联本轮补交材料")
    check(new_risk["status"] == "草稿" and new_risk["pending"] is True, "新待办应为草稿态待办")

    # 受理历史两轮快照互不串证
    app_after = store.find("application", app_id)
    check(len(app_after["受理历史"]) == 2, "受理历史应包含两轮快照")
    check(app_after["受理历史"][0]["证件号"] == "11010119900101001X", "第1轮历史保留旧证件")
    check(app_after["受理历史"][1]["证件号"] == "110101199001010011", "第2轮历史记录新证件")
    check("公安身份证明" in app_after["受理历史"][1]["补件材料"], "第2轮历史应含补件材料")

    # ---------- 重复受理只能留下一份有效待办 ----------
    print("=== 重复受理幂等：不产生第二份有效待办 ===")
    # 再次退回并补件后重新受理一轮，验证每轮始终只有一份有效待办
    app_svc.run_action(app_id, "退回补充")
    app_svc.run_action(
        app_id, "补件确认",
        {"当前证件号": "110101199001010038", "补件材料": "二次补件-户籍证明"},
    )
    app_svc.run_action(app_id, "重新受理")
    risks_for_app = [
        r for r in store.rows("risk_assess")
        if str(r.get("关联申请", "")).startswith(f"申请#{app_id}-")
    ]
    active = [r for r in risks_for_app if r.get("有效", True) and r.get("status") != "已失效"]
    check(len(active) == 1, f"第3轮后仍只能有1份有效待办 (got {len(active)})")
    check(active[0]["受理轮次"] == 3, "唯一有效待办应归属最新第3轮")
    check(active[0]["证件号"] == "110101199001010038", "第3轮待办应绑定第3轮证件")
    check(sum(1 for r in risks_for_app if r["status"] == "已失效") == 2, "前两轮评估均应失效留档")

    # 直接调用 Flow-08 模拟并发重复触发：不应新建第二份
    from app.services.data_flow import flow_08_reaccept_to_new_risk_round
    before = len(store.rows("risk_assess"))
    dup_result = flow_08_reaccept_to_new_risk_round(app_id)
    after = len(store.rows("risk_assess"))
    check(after == before, "同轮重复触发 Flow-08 不得再建评估单")
    check(dup_result["new_risk_id"] == active[0]["id"], "重复触发应返回本轮已有待办")
    check(dup_result["superseded_risk_ids"] == [], "同轮重复触发无新增失效单")

    # ---------- 旧证件复核被拒、新轮材料复核成功 ----------
    print("=== 复核接续：旧单拒绝、新单通过 ===")
    blocked, msg = risk_svc.run_action(old_risk_id, "复核评估")
    check(blocked is None, f"按旧证件复核旧单必须被拒 (msg={msg})")
    check("失效" in msg and str(old_risk_id) in msg, "拒绝提示应带旧单号与失效说明")

    current_risk_id = active[0]["id"]
    entry, msg = risk_svc.run_action(current_risk_id, "复核评估")
    check(entry is not None and entry["status"] == "已复核", f"按本轮材料复核应成功 (msg={msg})")

    # 复核通过自动生成的审批单必须挂本轮来源
    approvals = [a for a in store.rows("approval") if a.get("来源评估单") == current_risk_id]
    check(len(approvals) == 1, "本轮复核应生成1张引用新评估的审批单")
    new_approval = approvals[0]
    check(new_approval["受理轮次"] == 3, "审批单应记录第3轮来源")
    check(new_approval["依据证件号"] == "110101199001010038", "审批单依据证件应为新证件")

    # ---------- 审批不得采用上轮失效依据 ----------
    print("=== 审批防线：失效评估单不得审批 ===")
    # 并发时序 A 下旧单复核可能已自动生成引用旧评估的审批单，它们同样必须被拦截
    stale_approvals = [a for a in store.rows("approval") if a.get("来源评估单") == old_risk_id]
    for stale in stale_approvals:
        blocked_stale, stale_msg = appr_svc.run_action(stale["id"], "审批通过")
        check(blocked_stale is None and "失效" in stale_msg,
              f"并发产生的旧轮审批单#{stale['id']}必须被拦截 (msg={stale_msg})")

    # 人工构造一张引用已失效旧评估的审批单，验证审批拦截
    bad_approval = {
        "id": max(int(a["id"]) for a in store.rows("approval")) + 1,
        "status": "草稿",
        "pending": True,
        "abnormal": False,
        "关联申请": f"申请#{app_id}-张三",
        "来源评估单": old_risk_id,
        "受理轮次": 1,
        "依据证件号": "11010119900101001X",
        "审批节点": "风控复核节点",
        "审批人员": "审批主管A",
    }
    store.rows("approval").append(bad_approval)
    blocked, msg = appr_svc.run_action(bad_approval["id"], "审批通过")
    check(blocked is None, f"引用失效评估的审批必须被拦截 (msg={msg})")
    check("失效" in msg, "审批拦截提示应说明依据失效")

    # 本轮有效评估对应的审批可以通过
    entry, msg = appr_svc.run_action(new_approval["id"], "审批通过")
    check(entry is not None and entry["status"] == "已通过", f"本轮有效依据审批应通过 (msg={msg})")

    # 旧意见最终仍可回查
    final_old = store.find("risk_assess", old_risk_id)
    check(final_old is not None and final_old["评估结论"] == "低风险，建议通过", "流程结束后旧意见仍可回查")
    check(final_old["评估人员"] == "风控专员A", "流程结束后旧意见撰写人仍可回查")

    # ---------- 状态机守卫：首次受理入口不能用于补件轮次 ----------
    print("=== 入口守卫：已受理申请不能再走首次受理 ===")
    blocked, msg = app_svc.run_action(app_id, "受理申请")
    check(blocked is None, f"已受理申请再次走首次受理应被拒 (msg={msg})")

    # 全新申请首轮链路仍正常
    fresh, _ = app_svc.create_entry({
        "申请人": "李四", "身份证号": "NEW-0001", "贷款金额": 20.0,
        "贷款期限": "2027-01-01", "贷款用途": "消费", "申请渠道": "线上APP",
        "申请日期": "2026-11-29", "备注说明": "",
    })
    entry, msg = app_svc.run_action(fresh["id"], "受理申请")
    check(entry is not None and entry["受理轮次"] == 1, f"全新申请首轮受理应正常 (msg={msg})")

    # ---------- 汇总 ----------
    print(f"\n{'='*50}")
    print(f"补件轮次测试结果: {results['pass']} 通过, {results['fail']} 失败")
    if results["errors"]:
        for err in results["errors"]:
            print(f"  - {err}")
    return results


if __name__ == "__main__":
    _results = _run_tests()
    sys.exit(1 if _results["fail"] else 0)
