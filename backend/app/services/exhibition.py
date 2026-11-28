"""会展布展协作引擎：跨模块面积/功率配额校验、DAG拓扑推进、变更传播回退、
交场门禁、冲突检测和执行历史重建。

所有领域规则集中在这里，每个模块 service 通过本引擎完成跨模块校验和联动。
"""
from __future__ import annotations

import copy
from collections import deque
from datetime import datetime, timedelta
from typing import Any

from app.store import store


# ---------- 面积配额 ----------

def check_venue_capacity(vendor_id: int) -> dict[str, Any]:
    """校验场馆内所有展位面积之和是否超过场馆可用面积。"""
    venue = store.find("venue", vendor_id)
    if venue is None:
        return {"ok": False, "reason": f"场馆 {vendor_id} 不存在", "quota": {}}

    try:
        venue_area = float(str(venue.get("可用面积", "0")).replace("平米", "").replace("㎡", "").strip())
    except (ValueError, AttributeError):
        return {"ok": False, "reason": "场馆可用面积字段无法解析", "quota": {}}

    all_booths = store.rows("booth")
    booth_areas: list[dict[str, Any]] = []
    total_booth_area = 0.0
    for booth in all_booths:
        booth_venue = str(booth.get("所属区域", ""))
        if booth_venue == str(venue.get("场馆名称", "")):
            try:
                area_text = str(booth.get("面积尺寸", "0")).replace("平米", "").replace("㎡", "").strip()
                area = float(area_text)
            except (ValueError, AttributeError):
                area = 0.0
            total_booth_area += area
            booth_areas.append({
                "booth_no": booth.get("展位编号", ""),
                "area": area,
                "status": booth.get("status", ""),
            })

    ok = total_booth_area <= venue_area
    return {
        "ok": ok,
        "reason": "" if ok else f"展位总面积 {total_booth_area}㎡ 超过场馆可用面积 {venue_area}㎡",
        "quota": {
            "venue_area": venue_area,
            "total_booth_area": total_booth_area,
            "remaining": venue_area - total_booth_area,
            "booths": booth_areas,
        },
    }


# ---------- 功率配额 ----------

def check_electrical_quota(booth_no: str) -> dict[str, Any]:
    """校验展位用电回路额定功率之和是否超过展位分配的设计负荷。"""
    booth = store.find_booth(booth_no)
    if booth is None:
        return {"ok": False, "reason": f"展位 {booth_no} 不存在", "quota": {}}

    designs = store.rows("design")
    design_load = 0.0
    for design in designs:
        d_booth = str(design.get("备注说明", ""))
        if d_booth == booth_no:
            try:
                design_load = float(str(design.get("用电负荷", "0")).replace("kW", "").strip())
            except (ValueError, AttributeError):
                design_load = 0.0
            break

    circuits = store.booth_electrical(booth_no)
    total_power = 0.0
    circuit_details: list[dict[str, Any]] = []
    for circuit in circuits:
        try:
            power = float(str(circuit.get("额定功率", "0")).replace("kW", "").replace("W", "").strip())
        except (ValueError, AttributeError):
            power = 0.0
        total_power += power
        circuit_details.append({
            "circuit_id": circuit.get("回路编号", ""),
            "power": power,
            "status": circuit.get("status", ""),
        })

    ok = True
    reason = ""
    if design_load > 0 and total_power > design_load:
        ok = False
        reason = f"用电回路总功率 {total_power}kW 超过展位 {booth_no} 的设计负荷 {design_load}kW"

    return {
        "ok": ok,
        "reason": reason,
        "quota": {
            "booth_no": booth_no,
            "design_load": design_load,
            "total_circuit_power": total_power,
            "over_draw": total_power - design_load if total_power > design_load else 0,
            "circuits": circuit_details,
        },
    }


# ---------- DAG 拓扑推进 ----------

def detect_cycle(nodes: list[dict[str, Any]]) -> list[str] | None:
    """检测前置节点依赖图中是否存在环，有环返回环上节点名称列表。"""
    name_to_id: dict[str, int] = {}
    for node in nodes:
        name = str(node.get("节点名称", ""))
        if name:
            name_to_id[name] = int(node.get("id", 0))

    graph: dict[str, list[str]] = {}
    for node in nodes:
        name = str(node.get("节点名称", ""))
        if not name:
            continue
        pred_text = str(node.get("前置节点", "")).strip()
        preds = [p.strip() for p in pred_text.split(",") if p.strip()]
        graph[name] = preds

    WHITE, GRAY, BLACK = 0, 1, 2
    color: dict[str, int] = {name: WHITE for name in graph}
    parent: dict[str, str | None] = {name: None for name in graph}

    def dfs(u: str) -> bool:
        color[u] = GRAY
        for v in graph.get(u, []):
            if v not in color:
                color[v] = WHITE
                parent[v] = u
                if dfs(v):
                    return True
            elif color.get(v) == GRAY:
                return True
        color[u] = BLACK
        return False

    for node_name in graph:
        if color.get(node_name) == WHITE:
            if dfs(node_name):
                # Find cycle by traversing back
                return [node_name]
    return None


def build_dag_order(nodes: list[dict[str, Any]]) -> list[str]:
    """返回拓扑排序后的节点名称列表。"""
    name_to_node: dict[str, dict[str, Any]] = {}
    for node in nodes:
        name = str(node.get("节点名称", ""))
        if name:
            name_to_node[name] = node

    pred_counts: dict[str, int] = {}
    successors: dict[str, list[str]] = {}
    for node in nodes:
        name = str(node.get("节点名称", ""))
        if not name:
            continue
        pred_text = str(node.get("前置节点", "")).strip()
        preds = [p.strip() for p in pred_text.split(",") if p.strip()]
        pred_counts[name] = len(preds)
        for pred in preds:
            successors.setdefault(pred, []).append(name)

    queue: deque[str] = deque()
    for name in name_to_node:
        if pred_counts.get(name, 0) == 0:
            queue.append(name)

    result: list[str] = []
    while queue:
        current = queue.popleft()
        result.append(current)
        for succ in successors.get(current, []):
            pred_counts[succ] -= 1
            if pred_counts[succ] == 0:
                queue.append(succ)

    return result


def validate_dag_advance(node_id: int) -> dict[str, Any]:
    """检查进度节点是否可以推进（所有前置节点必须已完成）。"""
    node = store.find("construction", node_id)
    if node is None:
        return {"ok": False, "reason": f"进度节点 {node_id} 不存在"}

    all_nodes = store.rows("construction")
    dag_order = build_dag_order(all_nodes)

    node_name = str(node.get("节点名称", ""))
    pred_text = str(node.get("前置节点", "")).strip()
    preds = [p.strip() for p in pred_text.split(",") if p.strip()]

    # 检测环
    cycle = detect_cycle(all_nodes)
    if cycle:
        return {"ok": False, "reason": f"前置依赖存在环：{cycle}", "cycle": cycle}

    # 检查每个前置节点是否已确认
    unfinished_preds: list[str] = []
    for pred_name in preds:
        pred_node = None
        for n in all_nodes:
            if str(n.get("节点名称", "")) == pred_name:
                pred_node = n
                break
        if pred_node and pred_node.get("status") != "已确认":
            unfinished_preds.append(pred_name)

    if unfinished_preds:
        return {
            "ok": False,
            "reason": f"前置节点未完成：{'、'.join(unfinished_preds)}，不能跳过前置节点",
            "unfinished_predecessors": unfinished_preds,
        }

    return {
        "ok": True,
        "reason": "前置条件已满足",
        "node": node_name,
        "predecessors": preds,
        "dag_order": dag_order,
    }


def topological_advance(node_id: int) -> dict[str, Any]:
    """推进进度节点（含 DAG 前置校验）。"""
    validation = validate_dag_advance(node_id)
    if not validation["ok"]:
        return validation

    node = store.find("construction", node_id)
    before_state = copy.deepcopy(node)
    node["status"] = "已确认"
    node["pending"] = False
    node["完成日期"] = validation.get("timestamp", "")

    store.event_log.record(
        module="construction",
        entry_id=node_id,
        action="拓扑推进",
        before=before_state,
        after=copy.deepcopy(node),
        extra={"node_name": node.get("节点名称", ""), "dag_order": validation.get("dag_order", [])},
    )
    return {"ok": True, "reason": f"节点 {node.get('节点名称', '')} 已推进", "node": node, "validation": validation}


# ---------- 安全巡检门禁 ----------

def check_safety_gate(booth_no: str) -> dict[str, Any]:
    """检查展位安全巡检是否全部通过（所有巡检记录状态为已确认）。"""
    inspections = store.booth_safety(booth_no)
    failed: list[dict[str, Any]] = []
    for insp in inspections:
        if insp.get("status") != "已确认":
            failed.append({
                "id": insp.get("id"),
                "point": insp.get("检查点位", ""),
                "level": insp.get("隐患等级", ""),
                "status": insp.get("status", ""),
            })

    return {
        "ok": len(failed) == 0,
        "reason": "" if len(failed) == 0 else f"展位 {booth_no} 有 {len(failed)} 条巡检未通过",
        "total_inspections": len(inspections),
        "failed_inspections": failed,
    }


# ---------- 验收签收门禁 ----------

def validate_checklist_signoff(checklist_id: int) -> dict[str, Any]:
    """验收签收前检查：安全巡检未通过时对应验收项不可签收。"""
    item = store.find("checklist", checklist_id)
    if item is None:
        return {"ok": False, "reason": f"验收项 {checklist_id} 不存在"}

    booth_no = str(item.get("负责班组", ""))
    safety_result = check_safety_gate(booth_no)
    if not safety_result["ok"]:
        return {
            "ok": False,
            "reason": f"展位 {booth_no} 安全巡检未通过，验收项「{item.get('验收条目', '')}」不可签收",
            "safety_check": safety_result,
        }

    return {"ok": True, "reason": "巡检已通过，可以签收", "item": item, "safety_check": safety_result}


# ---------- 交场门禁 ----------

def validate_handover(handover_id: int) -> dict[str, Any]:
    """交场确认必须消费验收清单的完整结论，未签收的验收项导致交场被拒。"""
    handover = store.find("handover", handover_id)
    if handover is None:
        return {"ok": False, "reason": f"交场单 {handover_id} 不存在"}

    booth_no = str(handover.get("遗留事项", ""))
    checklist_items = store.booth_checklist(booth_no)
    unsigned: list[dict[str, Any]] = []
    for item in checklist_items:
        if item.get("status") != "已确认":
            unsigned.append({
                "id": item.get("id"),
                "item": item.get("验收条目", ""),
                "status": item.get("status", ""),
            })

    if unsigned:
        return {
            "ok": False,
            "reason": f"展位 {booth_no} 有 {len(unsigned)} 条验收项未签收，交场被拒绝",
            "unsigned_items": unsigned,
            "checklist_total": len(checklist_items),
        }

    return {
        "ok": True,
        "reason": "验收清单全部签收，可以交场",
        "handover": handover,
        "checklist_total": len(checklist_items),
    }


def do_handover(handover_id: int) -> dict[str, Any]:
    """执行交场确认（含验收门禁校验）。"""
    validation = validate_handover(handover_id)
    if not validation["ok"]:
        return validation

    handover = store.find("handover", handover_id)
    before_state = copy.deepcopy(handover)
    handover["status"] = "已确认"
    handover["pending"] = False

    booth_no = str(handover.get("遗留事项", ""))
    store.event_log.record(
        module="handover",
        entry_id=handover_id,
        action="完成交场",
        before=before_state,
        after=copy.deepcopy(handover),
        extra={"booth_no": booth_no, "checklist_validated": True,
                "checklist_total": validation.get("checklist_total", 0)},
    )
    return {"ok": True, "reason": "交场完成", "handover": handover, "validation": validation}


# ---------- 变更传播与回退 ----------

def propagate_change_order(change_id: int) -> dict[str, Any]:
    """签发变更指令后，受影响展位的进度节点回到'待确认'并需要重新验收。"""
    change = store.find("change_order", change_id)
    if change is None:
        return {"ok": False, "reason": f"变更单 {change_id} 不存在"}

    booth_no_list = str(change.get("影响展位", "")).split(",")
    booth_no_list = [b.strip() for b in booth_no_list if b.strip()]
    affected_nodes: list[dict[str, Any]] = []
    affected_checklists: list[dict[str, Any]] = []

    for booth_no in booth_no_list:
        # 回退进度节点
        construction_nodes = store.rows("construction")
        for node in construction_nodes:
            node_booth = str(node.get("备注说明", ""))
            if booth_no in node_booth and node.get("status") == "已确认":
                node["status"] = "待确认"
                node["pending"] = True
                node["abnormal"] = True
                affected_nodes.append({"id": node.get("id"), "name": node.get("节点名称", "")})

        # 标记验收项需重新验收
        checklist_items = store.rows("checklist")
        for item in checklist_items:
            if str(item.get("负责班组", "")) == booth_no and item.get("status") == "已确认":
                item["status"] = "待确认"
                item["pending"] = True
                item["abnormal"] = True
                affected_checklists.append({"id": item.get("id"), "item": item.get("验收条目", "")})

    before_state = copy.deepcopy(change)
    change["status"] = "已确认"
    change["pending"] = False

    store.event_log.record(
        module="change_order",
        entry_id=change_id,
        action="签发变更-传播回退",
        before=before_state,
        after=copy.deepcopy(change),
        extra={
            "affected_booths": booth_no_list,
            "reverted_nodes": len(affected_nodes),
            "reverted_checklists": len(affected_checklists),
        },
    )
    store.rebuild_indices()

    return {
        "ok": True,
        "reason": f"变更已签发，{len(affected_nodes)} 个进度节点和 {len(affected_checklists)} 条验收项已回退",
        "affected_booths": booth_no_list,
        "affected_nodes": affected_nodes,
        "affected_checklists": affected_checklists,
    }


# ---------- 展品运输排期冲突检测 ----------

def detect_schedule_conflicts() -> list[dict[str, Any]]:
    """检测展品运输预计到达晚于布展起始时的排期冲突。"""
    transports = store.rows("transport")
    schedules = store.rows("schedule")
    conflicts: list[dict[str, Any]] = []

    for transport in transports:
        if transport.get("status") != "已确认":
            continue
        arrival = str(transport.get("预计到达", ""))
        for schedule in schedules:
            if schedule.get("status") != "已确认":
                continue
            setup_start = str(schedule.get("布展起始", ""))
            if arrival and setup_start and arrival > setup_start:
                conflicts.append({
                    "transport_id": transport.get("id"),
                    "exhibit": transport.get("展品名称", ""),
                    "arrival": arrival,
                    "schedule_id": schedule.get("id"),
                    "event": schedule.get("活动名称", ""),
                    "setup_start": setup_start,
                    "conflict": f"展品 {transport.get('展品名称', '')} 预计到达 {arrival} 晚于布展起始 {setup_start}",
                })

    return conflicts


# ---------- 执行历史重建 ----------

def booth_execution_history(booth_no: str) -> dict[str, Any]:
    """从事件日志中重建展位的完整执行历史。"""
    booth = store.find_booth(booth_no)
    events = store.event_log.for_booth(booth_no)

    # 也可能包含 booth 自身的事件
    for event in store.event_log.for_module("booth"):
        after = event.get("after") or {}
        if after.get("展位编号") == booth_no:
            if event not in events:
                events.append(event)

    events.sort(key=lambda e: e["timestamp"])

    # 汇总当前状态
    design = None
    for d in store.rows("design"):
        if str(d.get("备注说明", "")) == booth_no:
            design = d
            break

    return {
        "booth_no": booth_no,
        "booth": booth,
        "design": design,
        "events": events,
        "event_count": len(events),
        "current_safety": check_safety_gate(booth_no),
        "current_electrical": check_electrical_quota(booth_no),
        "schedule_conflicts": [c for c in detect_schedule_conflicts()
                                if booth_no in str(c)],
    }


# ---------- 幂等请求识别 ----------

def ensure_idempotent(module: str, entry_id: int, action: str) -> dict[str, Any]:
    """检查请求是否已经处理过（基于事件日志），返回已处理结果或 None。"""
    for event in reversed(store.event_log.for_module(module, entry_id)):
        if event["action"] == action:
            after = event.get("after")
            if after:
                return {"idempotent": True, "cached_result": after, "event_id": event["id"]}
    return {"idempotent": False}


# ---------- 家具跨展位搬移 ----------

MOVE_STATUS_WAITING = "待搬移"
MOVE_STATUS_MOVING = "搬移中"
MOVE_STATUS_DONE = "已完成"

OCCUPANCY_OCCUPIED = "占用"
OCCUPANCY_RESERVED = "预留"
OCCUPANCY_MOVING = "搬移中"
OCCUPANCY_RELEASED = "已释放"

PASSAGE_WAITING = "待通行"
PASSAGE_USING = "通行中"
PASSAGE_DONE = "已通行"


def _row_by(module: str, field: str, value: Any) -> dict[str, Any] | None:
    for row in store.rows(module):
        if str(row.get(field, "")) == str(value):
            return row
    return None


def find_furniture_move(ref: int | str) -> dict[str, Any] | None:
    """按 id 或搬移单号查找家具搬移单。"""
    if isinstance(ref, int) or str(ref).isdigit():
        row = store.find("furniture_move", int(ref))
        if row is not None:
            return row
    return _row_by("furniture_move", "搬移单号", ref)


def find_furniture_item(item_no: str) -> dict[str, Any] | None:
    return _row_by("furniture_item", "单件编号", item_no)


def find_occupancy(occupancy_no: str) -> dict[str, Any] | None:
    return _row_by("occupancy", "占位编号", occupancy_no)


def find_passage_reservation(reservation_no: str) -> dict[str, Any] | None:
    return _row_by("passage_reservation", "预约编号", reservation_no)


def _parse_time(text: Any) -> datetime | None:
    raw = str(text or "").strip()
    if not raw:
        return None
    for fmt in ("%Y-%m-%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(raw, fmt)
        except ValueError:
            continue
    try:
        return datetime.fromisoformat(raw)
    except ValueError:
        return None


def _fmt_time(moment: datetime) -> str:
    return moment.strftime("%Y-%m-%d %H:%M")


def has_confirmed_furniture_config(booth_no: str) -> bool:
    """家具配置按展位确认：只有该展位有已确认的家具方案才能发起搬移。"""
    return any(
        row.get("status") == "已确认" and str(row.get("备注说明", "")) == booth_no
        for row in store.rows("furniture")
    )


def occupancy_free(occupancy_no: str) -> dict[str, Any]:
    """判断一个占位是否真正空出：只有已释放的占位才算空位。

    搬移中的占位表示货还没搬走，依旧被原展位占用，不能提前放给下一台推车。
    """
    occupancy = find_occupancy(occupancy_no)
    if occupancy is None:
        return {"ok": False, "free": False, "reason": f"占位 {occupancy_no} 不存在"}
    status = str(occupancy.get("status", ""))
    free = status == OCCUPANCY_RELEASED
    reason = "" if free else f"占位 {occupancy_no} 当前为「{status}」，货未搬离不能当成空位"
    return {
        "ok": True,
        "free": free,
        "occupancy": occupancy,
        "status": status,
        "booth_no": occupancy.get("展位", ""),
        "reason": reason,
    }


def _source_occupancy_for(item_no: str, source_booth: str) -> dict[str, Any] | None:
    for row in store.rows("occupancy"):
        if (str(row.get("家具单件", "")) == item_no
                and str(row.get("展位", "")) == source_booth
                and str(row.get("status", "")) in (OCCUPANCY_OCCUPIED, OCCUPANCY_MOVING)):
            return row
    return None


def issue_furniture_move(values: dict[str, Any]) -> dict[str, Any]:
    """以家具单件 + 通行预约出具家具搬移单。

    同一请求编号重复提交时直接返回已有搬移单，且不会二次生成目标占位。
    """
    required = ["家具单件", "源展位", "目标展位", "接收人", "通行预约", "请求编号"]
    missing = [f for f in required if not str(values.get(f) or "").strip()]
    if missing:
        return {"ok": False, "reason": f"缺少必填字段：{'、'.join(missing)}", "created": False}

    request_no = str(values["请求编号"]).strip()
    existing = _row_by("furniture_move", "请求编号", request_no)
    if existing is not None:
        # 幂等：同一请求只认第一张搬移单和第一次生成的占位
        return {
            "ok": True,
            "reason": f"请求 {request_no} 已处理过，返回原搬移单 {existing.get('搬移单号', '')}",
            "move": existing,
            "created": False,
            "idempotent": True,
            "occupancies": _move_occupancies(existing),
        }

    item_no = str(values["家具单件"]).strip()
    source_booth = str(values["源展位"]).strip()
    target_booth = str(values["目标展位"]).strip()
    receiver = str(values["接收人"]).strip()
    reservation_no = str(values["通行预约"]).strip()

    if source_booth == target_booth:
        return {"ok": False, "reason": "源展位与目标展位相同，不需要跨展位搬移", "created": False}

    item = find_furniture_item(item_no)
    if item is None:
        return {"ok": False, "reason": f"家具单件 {item_no} 不存在", "created": False}
    if store.find_booth(source_booth) is None:
        return {"ok": False, "reason": f"源展位 {source_booth} 不存在", "created": False}
    if store.find_booth(target_booth) is None:
        return {"ok": False, "reason": f"目标展位 {target_booth} 不存在", "created": False}
    if str(item.get("所属展位", "")) != source_booth:
        return {"ok": False, "reason": f"家具单件 {item_no} 不在展位 {source_booth}", "created": False}
    if item.get("status") == "搬移中":
        return {"ok": False, "reason": f"家具单件 {item_no} 已在搬移途中，只能有一位当前保管人", "created": False}

    # 家具配置只有按展位确认后，才能为该展位的单件出具搬移单
    if not has_confirmed_furniture_config(source_booth):
        return {"ok": False, "reason": f"展位 {source_booth} 家具配置尚未按展位确认", "created": False}

    reservation = find_passage_reservation(reservation_no)
    if reservation is None:
        return {"ok": False, "reason": f"通行预约 {reservation_no} 不存在", "created": False}
    reserved_move = str(reservation.get("搬移单", "")).strip()
    if reserved_move:
        other = find_furniture_move(reserved_move)
        if other is not None and str(other.get("家具单件", "")) != item_no:
            return {"ok": False, "reason": f"通行预约 {reservation_no} 已绑定搬移单 {reserved_move}", "created": False}

    source_occupancy = _source_occupancy_for(item_no, source_booth)
    if source_occupancy is None:
        return {"ok": False, "reason": f"家具单件 {item_no} 在展位 {source_booth} 没有有效占位", "created": False}
    if str(source_occupancy.get("status", "")) == OCCUPANCY_RELEASED:
        return {"ok": False, "reason": f"源占位 {source_occupancy.get('占位编号', '')} 已释放", "created": False}
    if source_occupancy.get("status") == OCCUPANCY_MOVING:
        return {"ok": False, "reason": "该家具已在搬移途中，不能重复出具搬移单", "created": False}

    target_occupancy = find_occupancy(str(values.get("目标占位", "")).strip()) if values.get("目标占位") else None
    if target_occupancy is not None:
        if str(target_occupancy.get("展位", "")) != target_booth:
            return {"ok": False, "reason": f"目标占位 {target_occupancy.get('占位编号', '')} 不属于展位 {target_booth}", "created": False}
        target_status = str(target_occupancy.get("status", ""))
        if target_status not in (OCCUPANCY_RESERVED, OCCUPANCY_RELEASED):
            return {"ok": False, "reason": f"目标占位 {target_occupancy.get('占位编号', '')} 已被占用", "created": False}
        target_no = str(target_occupancy.get("占位编号", ""))
    else:
        target_no = _next_occupancy_no(target_booth)

    explicit_move_no = str(values.get("搬移单号", "")).strip()
    if explicit_move_no and _row_by("furniture_move", "搬移单号", explicit_move_no) is not None:
        return {"ok": False, "reason": f"搬移单号 {explicit_move_no} 已存在", "created": False}
    move_id = store.next_id("furniture_move")
    move_no = explicit_move_no or f"FUMO-{move_id:04d}"

    move = {
        "id": move_id,
        "status": MOVE_STATUS_WAITING,
        "pending": True,
        "abnormal": False,
        "搬移单号": move_no,
        "家具单件": item_no,
        "家具类型": item.get("家具类型", ""),
        "源展位": source_booth,
        "目标展位": target_booth,
        "当前保管人": str(item.get("保管人", "")),
        "接收人": receiver,
        "通行预约": reservation_no,
        "源占位": str(source_occupancy.get("占位编号", "")),
        "目标占位": target_no,
        "请求编号": request_no,
        "登记编号": move_no,
        "负责人": str(values.get("负责人", "")),
        "生效版本": str(values.get("生效版本", "v1.0")),
        "备注说明": str(values.get("备注说明", "")),
    }

    created_target = False
    if target_occupancy is None:
        target_occupancy = {
            "id": store.next_id("occupancy"),
            "status": OCCUPANCY_RESERVED,
            "pending": True,
            "abnormal": False,
            "占位编号": target_no,
            "展位": target_booth,
            "位置": str(values.get("目标位置", "待搬入")) or "待搬入",
            "家具单件": item_no,
            "释放展位": "",
            "关联搬移单": move_no,
            "登记编号": target_no,
            "备注说明": f"请求 {request_no} 预留",
        }
        store.rows("occupancy").append(target_occupancy)
        created_target = True
    else:
        target_occupancy["status"] = OCCUPANCY_RESERVED
        target_occupancy["pending"] = True
        target_occupancy["家具单件"] = item_no
        target_occupancy["关联搬移单"] = move_no

    source_occupancy["关联搬移单"] = move_no
    reservation["搬移单"] = move_no
    reservation.setdefault("status", PASSAGE_WAITING)

    store.rows("furniture_move").append(move)
    store.event_log.record(
        module="furniture_move",
        entry_id=int(move["id"]),
        action="出具搬移单",
        after=copy.deepcopy(move),
        extra={
            "booth_no": source_booth,
            "target_booth": target_booth,
            "request_no": request_no,
            "passage": reservation.get("通道", ""),
            "created_target_occupancy": created_target,
        },
    )
    return {
        "ok": True,
        "reason": f"家具搬移单 {move_no} 已出具",
        "move": move,
        "created": True,
        "idempotent": False,
        "target_occupancy_created": created_target,
        "occupancies": _move_occupancies(move),
    }


def _move_occupancies(move: dict[str, Any]) -> list[dict[str, Any]]:
    source = find_occupancy(str(move.get("源占位", "")))
    target = find_occupancy(str(move.get("目标占位", "")))
    return [row for row in (source, target) if row is not None]


def _next_occupancy_no(target_booth: str) -> str:
    """按展位生成下一个未被占用的占位编号，避免不同展位的编号互相踩到。"""
    prefix = f"SLOT-{target_booth.replace('BOOT-', '')}-"
    used = [
        int(str(row.get("占位编号", ""))[len(prefix):])
        for row in store.rows("occupancy")
        if str(row.get("占位编号", "")).startswith(prefix)
        and str(row.get("占位编号", ""))[len(prefix):].isdigit()
    ]
    return f"{prefix}{(max(used) + 1) if used else 1:02d}"


def handoff_furniture_move(ref: int | str, custodian: str) -> dict[str, Any]:
    """把单件交给搬运组：搬移途中只允许一个当前保管人。"""
    move = find_furniture_move(ref)
    if move is None:
        return {"ok": False, "reason": f"搬移单 {ref} 不存在"}
    custodian = str(custodian or "").strip()
    if not custodian:
        return {"ok": False, "reason": "交接必须指定唯一的当前保管人"}
    if move.get("status") == MOVE_STATUS_DONE:
        return {"ok": False, "reason": f"搬移单 {move.get('搬移单号', '')} 已完成"}
    if move.get("status") == MOVE_STATUS_MOVING:
        current = str(move.get("当前保管人", ""))
        if current != custodian:
            return {"ok": False, "reason": f"搬移途中保管人已是 {current}，不能同时交给 {custodian}"}
        return {
            "ok": True,
            "reason": f"保管人仍为 {custodian}",
            "move": move,
            "idempotent": True,
            "custodian": custodian,
        }

    item = find_furniture_item(str(move.get("家具单件", "")))
    if item is None:
        return {"ok": False, "reason": f"家具单件 {move.get('家具单件', '')} 不存在"}

    before_move = copy.deepcopy(move)
    before_item = copy.deepcopy(item)
    move["当前保管人"] = custodian
    move["status"] = MOVE_STATUS_MOVING
    move["pending"] = True
    item["保管人"] = custodian
    item["status"] = "搬移中"
    item["pending"] = True

    source = find_occupancy(str(move.get("源占位", "")))
    if source is not None:
        # 货还没搬走，源占位继续保持占用，不能提前当成空位
        source["status"] = OCCUPANCY_MOVING
        source["pending"] = True

    reservation = find_passage_reservation(str(move.get("通行预约", "")))
    if reservation is not None and reservation.get("status") == PASSAGE_WAITING:
        reservation["status"] = PASSAGE_USING
        reservation["pending"] = True

    store.event_log.record(
        module="furniture_move",
        entry_id=int(move["id"]),
        action="交接保管人",
        before=before_move,
        after=copy.deepcopy(move),
        extra={
            "booth_no": move.get("源展位", ""),
            "item_no": move.get("家具单件", ""),
            "custodian": custodian,
            "source_occupancy": move.get("源占位", ""),
        },
    )
    store.event_log.record(
        module="furniture_item",
        entry_id=int(item["id"]),
        action="保管人变更",
        before=before_item,
        after=copy.deepcopy(item),
    )
    return {
        "ok": True,
        "reason": f"家具单件 {move.get('家具单件', '')} 已交给 {custodian}，源占位仍为搬移中",
        "move": move,
        "item": item,
        "source_occupancy": source,
        "custodian": custodian,
        "idempotent": False,
    }


def release_occupancy(occupancy_no: str, booth_no: str,
                      allow_while_moving: bool = False) -> dict[str, Any]:
    """释放占位。同一占位只能由所属展位释放一次，不能从两个展位分别释放。"""
    occupancy = find_occupancy(occupancy_no)
    if occupancy is None:
        return {"ok": False, "reason": f"占位 {occupancy_no} 不存在"}
    owner = str(occupancy.get("展位", ""))
    booth_no = str(booth_no or "").strip()
    if not booth_no:
        return {"ok": False, "reason": "释放占位必须指明展位"}
    if booth_no != owner:
        return {
            "ok": False,
            "reason": f"占位 {occupancy_no} 属于展位 {owner}，不能由展位 {booth_no} 释放",
            "owner_booth": owner,
        }
    if occupancy.get("status") == OCCUPANCY_RELEASED:
        released_by = str(occupancy.get("释放展位", "")) or owner
        return {
            "ok": True,
            "reason": f"占位 {occupancy_no} 已由展位 {released_by} 释放，不会重复释放",
            "occupancy": occupancy,
            "idempotent": True,
        }
    if occupancy.get("status") == OCCUPANCY_MOVING and not allow_while_moving:
        move = find_furniture_move(str(occupancy.get("关联搬移单", "")))
        if move is not None and move.get("status") != MOVE_STATUS_DONE:
            return {
                "ok": False,
                "reason": f"占位 {occupancy_no} 的家具尚未搬离，不能提前当成空位",
                "move": move,
            }

    before = copy.deepcopy(occupancy)
    occupancy["status"] = OCCUPANCY_RELEASED
    occupancy["pending"] = False
    occupancy["释放展位"] = booth_no
    store.event_log.record(
        module="occupancy",
        entry_id=int(occupancy["id"]),
        action="释放占位",
        before=before,
        after=copy.deepcopy(occupancy),
        extra={"booth_no": booth_no, "occupancy_no": occupancy_no},
    )
    return {
        "ok": True,
        "reason": f"占位 {occupancy_no} 已释放",
        "occupancy": occupancy,
        "idempotent": False,
    }


def complete_furniture_move(ref: int | str, receiver: str | None = None) -> dict[str, Any]:
    """搬移完成：单件落到目标展位，源占位由源展位释放，目标占位转为占用。"""
    move = find_furniture_move(ref)
    if move is None:
        return {"ok": False, "reason": f"搬移单 {ref} 不存在"}
    if move.get("status") == MOVE_STATUS_DONE:
        return {
            "ok": True,
            "reason": f"搬移单 {move.get('搬移单号', '')} 已完成，不重复落位",
            "move": move,
            "idempotent": True,
            "occupancies": _move_occupancies(move),
        }
    if move.get("status") != MOVE_STATUS_MOVING:
        return {"ok": False, "reason": "搬移单尚未交接保管人，车还没有出门"}

    custodian = str(move.get("当前保管人", ""))
    if not custodian:
        return {"ok": False, "reason": "搬移途中没有当前保管人"}
    receiver = str(receiver or move.get("接收人", "")).strip()
    if not receiver:
        return {"ok": False, "reason": "目标展位必须有接收人"}

    item = find_furniture_item(str(move.get("家具单件", "")))
    if item is None:
        return {"ok": False, "reason": f"家具单件 {move.get('家具单件', '')} 不存在"}
    target_booth = str(move.get("目标展位", ""))
    if store.find_booth(target_booth) is None:
        return {"ok": False, "reason": f"目标展位 {target_booth} 不存在"}

    source = find_occupancy(str(move.get("源占位", "")))
    if source is not None:
        # 家具确实已到目标展位，源展位此刻才真正释放占位
        released = release_occupancy(
            str(source.get("占位编号", "")), str(move.get("源展位", "")),
            allow_while_moving=True)
        if not released["ok"]:
            return released

    target = find_occupancy(str(move.get("目标占位", "")))
    if target is not None:
        if str(target.get("展位", "")) != target_booth:
            return {"ok": False, "reason": f"目标占位 {target.get('占位编号', '')} 不属于展位 {target_booth}"}
        target["status"] = OCCUPANCY_OCCUPIED
        target["pending"] = False
        target["家具单件"] = str(move.get("家具单件", ""))
        target["关联搬移单"] = str(move.get("搬移单号", ""))

    before_move = copy.deepcopy(move)
    before_item = copy.deepcopy(item)
    item["所属展位"] = target_booth
    item["占用位"] = str(move.get("目标占位", ""))
    item["保管人"] = receiver
    item["status"] = "在场"
    item["pending"] = False

    move["当前保管人"] = receiver
    move["status"] = MOVE_STATUS_DONE
    move["pending"] = False
    move["abnormal"] = False

    reservation = find_passage_reservation(str(move.get("通行预约", "")))
    if reservation is not None:
        reservation["status"] = PASSAGE_DONE
        reservation["pending"] = False

    store.event_log.record(
        module="furniture_move",
        entry_id=int(move["id"]),
        action="完成搬移",
        before=before_move,
        after=copy.deepcopy(move),
        extra={
            "booth_no": str(move.get("源展位", "")),
            "target_booth": target_booth,
            "receiver": receiver,
            "source_occupancy": str(move.get("源占位", "")),
            "target_occupancy": str(move.get("目标占位", "")),
        },
    )
    store.event_log.record(
        module="furniture_item",
        entry_id=int(item["id"]),
        action="接收落位",
        before=before_item,
        after=copy.deepcopy(item),
        extra={"booth_no": target_booth, "receiver": receiver},
    )
    return {
        "ok": True,
        "reason": f"家具单件 {move.get('家具单件', '')} 已到 {target_booth}，由 {receiver} 接收",
        "move": move,
        "item": item,
        "receiver": receiver,
        "occupancies": _move_occupancies(move),
        "idempotent": False,
    }


def _reservation_interval(reservation: dict[str, Any]) -> tuple[datetime, datetime] | None:
    start = _parse_time(reservation.get("时段起"))
    end = _parse_time(reservation.get("时段止"))
    if start is None or end is None:
        return None
    if end <= start:
        end = start + timedelta(minutes=30)
    return start, end


def _move_receiver(move_no: str) -> tuple[str, str, str]:
    move = find_furniture_move(move_no)
    if move is None:
        return "", "", ""
    return (
        str(move.get("接收人", "")),
        str(move.get("目标展位", "")),
        str(move.get("当前保管人", "")),
    )


def passage_conflicts(passage: str | None = None) -> dict[str, Any]:
    """同一通道的通行预约是否重叠；同一时段只够一辆推车通过。"""
    reservations = [
        r for r in store.rows("passage_reservation")
        if r.get("status") != PASSAGE_DONE
        and (passage is None or str(r.get("通道", "")) == passage)
    ]
    conflicts: list[dict[str, Any]] = []
    for index, left in enumerate(reservations):
        left_interval = _reservation_interval(left)
        if left_interval is None:
            continue
        for right in reservations[index + 1:]:
            if str(left.get("通道", "")) != str(right.get("通道", "")):
                continue
            right_interval = _reservation_interval(right)
            if right_interval is None:
                continue
            if left_interval[0] < right_interval[1] and right_interval[0] < left_interval[1]:
                first, second = sorted(
                    (left, right),
                    key=lambda r: (_reservation_interval(r)[0], int(r.get("id", 0))),
                )
                overlap_start = _fmt_time(max(left_interval[0], right_interval[0]))
                overlap_end = _fmt_time(min(left_interval[1], right_interval[1]))
                conflicts.append({
                    "passage": str(left.get("通道", "")),
                    "first_reservation": first.get("预约编号", ""),
                    "first_move": first.get("搬移单", ""),
                    "second_reservation": second.get("预约编号", ""),
                    "second_move": second.get("搬移单", ""),
                    "overlap_start": overlap_start,
                    "overlap_end": overlap_end,
                    "reason": (
                        f"通道 {left.get('通道', '')} 在 {overlap_start}–{overlap_end} "
                        "两笔通行预约重叠，只够一辆推车通过"
                    ),
                })
    return {"conflicts": conflicts, "count": len(conflicts)}


def passage_order(passage: str) -> dict[str, Any]:
    """按搬移状态给出通道使用顺序：谁能先用、车到目标展位时谁接收。"""
    reservations = [
        r for r in store.rows("passage_reservation")
        if str(r.get("通道", "")) == passage and r.get("status") != PASSAGE_DONE
    ]
    active: list[dict[str, Any]] = []
    for reservation in reservations:
        interval = _reservation_interval(reservation)
        sort_key = interval[0] if interval else datetime.max
        move_no = str(reservation.get("搬移单", ""))
        receiver, target_booth, custodian = _move_receiver(move_no)
        move = find_furniture_move(move_no)
        active.append({
            "reservation_no": reservation.get("预约编号", ""),
            "move_no": move_no,
            "move_status": move.get("status", "") if move else "",
            "passage": passage,
            "window_start": reservation.get("时段起", ""),
            "window_end": reservation.get("时段止", ""),
            "cart_count": reservation.get("推车数", 1),
            "custodian": custodian,
            "receiver": receiver,
            "target_booth": target_booth,
            "_start": sort_key,
        })
    active.sort(key=lambda r: (r["_start"], r["reservation_no"]))
    for item in active:
        item.pop("_start", None)
    conflicts = passage_conflicts(passage)
    first = active[0] if active else None
    return {
        "passage": passage,
        "can_use_first": first,
        "queue": active,
        "conflicts": conflicts["conflicts"],
        "conflict_count": conflicts["count"],
        "reason": (
            f"通道 {passage} 当前由 {first['move_no']}（{first['move_status']}）先用，"
            f"车到 {first['target_booth']} 时由 {first['receiver']} 接收"
            if first else f"通道 {passage} 暂无待通行预约"
        ),
    }


def passage_board(move_status: str | None = None) -> dict[str, Any]:
    """按搬移状态查询通道占用和接收人，供展位编排安排下一台推车。"""
    moves = [
        m for m in store.rows("furniture_move")
        if move_status is None or str(m.get("status", "")) == move_status
    ]
    passages: dict[str, dict[str, Any]] = {}
    for move in moves:
        reservation_no = str(move.get("通行预约", ""))
        reservation = find_passage_reservation(reservation_no)
        if reservation is None:
            continue
        passage = str(reservation.get("通道", ""))
        passages.setdefault(passage, {"passage": passage, "reservations": []})
        receiver, target_booth, custodian = _move_receiver(str(move.get("搬移单号", "")))
        passages[passage]["reservations"].append({
            "reservation_no": reservation_no,
            "move_no": move.get("搬移单号", ""),
            "move_status": move.get("status", ""),
            "custodian": custodian,
            "receiver": receiver,
            "target_booth": target_booth,
            "window_start": reservation.get("时段起", ""),
            "window_end": reservation.get("时段止", ""),
        })
    board: list[dict[str, Any]] = []
    for passage, group in passages.items():
        order = passage_order(passage)
        board.append({
            "passage": passage,
            "can_use_first": order.get("can_use_first"),
            "conflict_count": order.get("conflict_count", 0),
            "reservations": sorted(group["reservations"], key=lambda r: r.get("window_start", "")),
        })
    return {
        "move_status": move_status or "全部",
        "passages": board,
        "moves": moves,
        "total": len(moves),
    }


def move_trace(ref: int | str) -> dict[str, Any]:
    """用搬移单回查关联的家具单件、占位和接收人。"""
    move = find_furniture_move(ref)
    if move is None:
        return {"ok": False, "reason": f"搬移单 {ref} 不存在"}
    item = find_furniture_item(str(move.get("家具单件", "")))
    reservation = find_passage_reservation(str(move.get("通行预约", "")))
    source = find_occupancy(str(move.get("源占位", "")))
    target = find_occupancy(str(move.get("目标占位", "")))
    return {
        "ok": True,
        "move": move,
        "item": item,
        "reservation": reservation,
        "source_occupancy": source,
        "target_occupancy": target,
        "receiver": move.get("接收人", ""),
        "custodian": move.get("当前保管人", ""),
        "source_released": bool(source and source.get("status") == OCCUPANCY_RELEASED),
        "source_is_free": bool(source and source.get("status") == OCCUPANCY_RELEASED),
        "occupancy_count": sum(1 for row in (source, target) if row is not None),
    }


# ---------- 跨模块关联查询 ----------

def booth_venue_info(booth_no: str) -> dict[str, Any]:
    """查找展位所属的场馆信息（展位→场馆）。"""
    booth = store.find_booth(booth_no)
    if booth is None:
        return {"ok": False, "reason": f"展位 {booth_no} 不存在"}
    venue_name = str(booth.get("所属区域", ""))
    for venue in store.rows("venue"):
        if str(venue.get("场馆名称", "")) == venue_name:
            return {"ok": True, "booth": booth, "venue": venue, "venue_name": venue_name}
    return {"ok": False, "reason": f"展位 {booth_no} 的场馆 {venue_name} 不存在", "booth": booth}


def exhibitor_booth_info(exhibitor_id: int) -> dict[str, Any]:
    """查找参展商关联的展位信息（参展商→展位）。"""
    exhibitor = store.find("exhibitor", exhibitor_id)
    if exhibitor is None:
        return {"ok": False, "reason": f"参展商 {exhibitor_id} 不存在"}
    remark = str(exhibitor.get("备注说明", ""))
    booth = store.find_booth(remark) if remark else None
    return {
        "ok": True,
        "exhibitor": exhibitor,
        "booth": booth,
        "booth_no": remark,
        "linked": booth is not None,
    }


def design_booth_info(design_id: int) -> dict[str, Any]:
    """查找设计方案对应的展位信息（设计→展位）。"""
    design = store.find("design", design_id)
    if design is None:
        return {"ok": False, "reason": f"设计方案 {design_id} 不存在"}
    remark = str(design.get("备注说明", ""))
    booth = store.find_booth(remark) if remark else None
    return {
        "ok": True,
        "design": design,
        "booth": booth,
        "booth_no": remark,
        "linked": booth is not None,
    }


def material_design_info(material_id: int) -> dict[str, Any]:
    """查找物料对应的设计方案信息（物料→设计）。"""
    material = store.find("material", material_id)
    if material is None:
        return {"ok": False, "reason": f"物料 {material_id} 不存在"}
    remark = str(material.get("备注说明", ""))
    designs = store.rows("design")
    matched_design = None
    for design in designs:
        if str(design.get("备注说明", "")) == remark:
            matched_design = design
            break
    booth = store.find_booth(remark) if remark else None
    return {
        "ok": True,
        "material": material,
        "design": matched_design,
        "booth": booth,
        "booth_no": remark,
        "linked": matched_design is not None,
    }


def incident_venue_info(incident_id: int) -> dict[str, Any]:
    """查找突发事件对应的场馆信息（事件→场馆）。"""
    incident = store.find("incident", incident_id)
    if incident is None:
        return {"ok": False, "reason": f"事件记录 {incident_id} 不存在"}
    location = str(incident.get("发生位置", ""))
    matched_venue = None
    for venue in store.rows("venue"):
        if str(venue.get("场馆名称", "")) in location or location in str(venue.get("场馆名称", "")):
            matched_venue = venue
            break
    booth_no = location.split("顶部")[0] if "顶部" in location else location
    booth = store.find_booth(booth_no) if booth_no else None
    if booth and not matched_venue:
        venue_name = str(booth.get("所属区域", ""))
        for venue in store.rows("venue"):
            if str(venue.get("场馆名称", "")) == venue_name:
                matched_venue = venue
                break
    return {
        "ok": True,
        "incident": incident,
        "venue": matched_venue,
        "booth": booth,
        "linked": matched_venue is not None or booth is not None,
    }


def handover_schedule_info(handover_id: int) -> dict[str, Any]:
    """查找交场确认对应的排期信息（交场→排期）。"""
    handover = store.find("handover", handover_id)
    if handover is None:
        return {"ok": False, "reason": f"交场单 {handover_id} 不存在"}
    schedules = store.rows("schedule")
    active_schedule = None
    for schedule in schedules:
        if schedule.get("status") == "已确认":
            active_schedule = schedule
            break
    booth_no = str(handover.get("遗留事项", ""))
    booth = store.find_booth(booth_no) if booth_no else None
    return {
        "ok": True,
        "handover": handover,
        "schedule": active_schedule,
        "booth": booth,
        "linked": active_schedule is not None,
    }


def cross_module_snapshot(booth_no: str) -> dict[str, Any]:
    """跨模块全局快照：查询展位的全链路关联数据。"""
    booth = store.find_booth(booth_no)
    if booth is None:
        return {"ok": False, "reason": f"展位 {booth_no} 不存在"}

    venue_name = str(booth.get("所属区域", ""))
    venue = None
    for v in store.rows("venue"):
        if str(v.get("场馆名称", "")) == venue_name:
            venue = v
            break

    exhibitors = [e for e in store.rows("exhibitor")
                  if str(e.get("备注说明", "")) == booth_no]
    designs = [d for d in store.rows("design")
               if str(d.get("备注说明", "")) == booth_no]
    materials = [m for m in store.rows("material")
                 if str(m.get("备注说明", "")) == booth_no]
    electricals = store.booth_electrical(booth_no)
    safeties = store.booth_safety(booth_no)
    lightings = [l for l in store.rows("lighting")
                 if booth_no in str(l.get("备注说明", ""))]
    audio_visuals = [av for av in store.rows("audio_visual")
                     if booth_no in str(av.get("备注说明", ""))]
    furnitures = [f for f in store.rows("furniture")
                  if booth_no in str(f.get("备注说明", ""))]
    furniture_items = [fi for fi in store.rows("furniture_item")
                       if str(fi.get("所属展位", "")) == booth_no]
    occupancies = [o for o in store.rows("occupancy")
                   if str(o.get("展位", "")) == booth_no]
    furniture_moves = [m for m in store.rows("furniture_move")
                       if booth_no in (str(m.get("源展位", "")), str(m.get("目标展位", "")))]
    constructions = [c for c in store.rows("construction")
                     if booth_no in str(c.get("备注说明", ""))]
    checklists = store.booth_checklist(booth_no)
    change_orders = [co for co in store.rows("change_order")
                     if booth_no in str(co.get("影响展位", ""))]
    handovers = store.booth_handover(booth_no)
    incidents = [inc for inc in store.rows("incident")
                 if booth_no in str(inc.get("发生位置", ""))]

    return {
        "ok": True,
        "booth_no": booth_no,
        "booth": booth,
        "venue": venue,
        "exhibitors": exhibitors,
        "designs": designs,
        "materials": materials,
        "electricals": electricals,
        "safeties": safeties,
        "lightings": lightings,
        "audio_visuals": audio_visuals,
        "furnitures": furnitures,
        "furniture_items": furniture_items,
        "occupancies": occupancies,
        "furniture_moves": furniture_moves,
        "constructions": constructions,
        "checklists": checklists,
        "change_orders": change_orders,
        "handovers": handovers,
        "incidents": incidents,
        "module_count": sum(1 for v in [
            booth, venue, exhibitors, designs, materials, electricals,
            safeties, lightings, audio_visuals, furnitures, furniture_items,
            occupancies, furniture_moves, constructions,
            checklists, change_orders, handovers, incidents
        ] if v),
    }


# ---------- 配额综合视图 ----------

def quota_summary() -> dict[str, Any]:
    """全场面积配额与功率配额的综合结论。"""
    venues = store.rows("venue")
    booths = store.rows("booth")
    quota_results: list[dict[str, Any]] = []

    for venue in venues:
        if venue.get("status") != "已确认":
            continue
        v_result = check_venue_capacity(int(venue.get("id", 0)))
        quota_results.append({
            "venue": venue.get("场馆名称", ""),
            "venue_id": venue.get("id"),
            **v_result,
        })

    booth_power_results: list[dict[str, Any]] = []
    for booth in booths:
        if booth.get("status") != "已确认":
            continue
        booth_no = str(booth.get("展位编号", ""))
        if booth_no:
            p_result = check_electrical_quota(booth_no)
            if p_result.get("quota"):
                booth_power_results.append(p_result)

    schedule_conflicts = detect_schedule_conflicts()
    dag_cycle = detect_cycle(store.rows("construction"))

    return {
        "area_quotas": quota_results,
        "power_quotas": booth_power_results,
        "schedule_conflicts": schedule_conflicts,
        "schedule_conflict_count": len(schedule_conflicts),
        "dag_cycle": dag_cycle,
        "dag_ok": dag_cycle is None,
        "overall_ok": all(q.get("ok", True) for q in quota_results)
                       and all(p.get("ok", True) for p in booth_power_results)
                       and len(schedule_conflicts) == 0
                       and dag_cycle is None,
    }