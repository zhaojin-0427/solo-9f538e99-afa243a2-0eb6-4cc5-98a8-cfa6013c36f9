"""对讲漏听复盘的纯时间轴分析引擎（不依赖数据库 / Web 框架）。

时间约定
--------
- 所有时刻都是**同一时间轴上的整数毫秒**；
- 时段统一用半开区间 ``[start_ms, end_ms)`` 表示，要求 ``0 <= start < end``；
- 输入时段允许乱序、重叠，引擎先做合并（merge）再做交集 / 差集。

判定规则（与需求逐条对应）
--------------------------
1. 舞监在某频道的发话窗，与**同频道**某岗位的按键（PTT）窗相交，
   交集部分一律算「确定漏听」（串话重叠），输出受影响岗位、重叠时段与抢话者；
2. 从舞监发话窗中扣除全部重叠后得到「其余时段」：
   - 该频道内各岗位日志均登记为齐全 => 判定「可听」；
   - 任一岗位日志缺档 => 该余段列为「待查」，并列出缺档岗位；
3. 分析结果是纯数据 dict，登记时随档案一起落库；开单只取档案中这份已保存结论。
"""
from __future__ import annotations

from collections import defaultdict
from typing import Iterable

Interval = tuple[int, int]


# ---------- 区间代数 ----------

def merge_intervals(intervals: Iterable[Interval]) -> list[Interval]:
    """合并相交或首尾相接的区间，返回按起点排序的不相交区间列表。"""
    cleaned: list[list[int]] = []
    for start, end in intervals:
        if end <= start:
            continue
        cleaned.append([int(start), int(end)])
    cleaned.sort()
    merged: list[list[int]] = []
    for start, end in cleaned:
        if not merged or start > merged[-1][1]:
            merged.append([start, end])
        else:
            merged[-1][1] = max(merged[-1][1], end)
    return [(s, e) for s, e in merged]


def intersect_intervals(a: list[Interval], b: list[Interval]) -> list[Interval]:
    """两个已合并、各自有序不相交区间序列的交集。"""
    i = j = 0
    out: list[Interval] = []
    while i < len(a) and j < len(b):
        start = max(a[i][0], b[j][0])
        end = min(a[i][1], b[j][1])
        if start < end:
            out.append((start, end))
        if a[i][1] < b[j][1]:
            i += 1
        else:
            j += 1
    return out


def subtract_intervals(source: list[Interval], cuts: list[Interval]) -> list[Interval]:
    """从 source（已合并）中扣除 cuts（已合并），返回余段。"""
    result: list[Interval] = []
    for src_start, src_end in source:
        cursor = src_start
        for cut_start, cut_end in cuts:
            if cut_end <= cursor:
                continue
            if cut_start >= src_end:
                break
            if cut_start > cursor:
                result.append((cursor, min(cut_start, src_end)))
            cursor = max(cursor, cut_end)
            if cursor >= src_end:
                break
        if cursor < src_end:
            result.append((cursor, src_end))
    return result


# ---------- 复盘分析 ----------

def _verdict(missed: list[dict], audible: list[dict], pending: list[dict]) -> str:
    n_missed, n_audible, n_pending = len(missed), len(audible), len(pending)
    if n_missed and n_pending:
        return (
            f"发现 {n_missed} 段确定漏听（舞监发话与同频道岗位按键重叠），"
            f"另有 {n_pending} 段因频道日志缺档列为待查；"
            "可先交办确定项，并在交办单中标明待查项，补录后可另开新单。"
        )
    if n_missed:
        return (
            f"发现 {n_missed} 段确定漏听；其余舞监发话时段所在频道日志齐全，"
            f"判定可听 {n_audible} 段。"
        )
    if n_pending:
        return (
            f"未发现串话重叠；{n_pending} 段舞监发话时段因日志缺档列为待查，"
            "补齐日志并新建登记档案后再开交办单。"
        )
    return "未发现漏听：舞监各频道发话时段与岗位按键无重叠，且相关频道日志齐全，全部判定可听。"


def analyze_registration(channels: list[dict]) -> dict:
    """对一份登记的频道数据做复盘分析。

    参数结构（与请求体一致）::

        [{"channel": str,
          "sm_windows": [{"start_ms": int, "end_ms": int}, ...],
          "positions": [{"position": str,
                          "ptt_windows": [{"start_ms": int, "end_ms": int}, ...],
                          "logs_complete": bool}, ...]}]

    返回可直接 JSON 落库 / 序列化的分析 dict。
    """
    missed: list[dict] = []
    audible: list[dict] = []
    pending: list[dict] = []

    # 抢话岗位 -> 交办分组累积
    groups: dict[str, dict] = {}

    seq_missed = seq_audible = seq_pending = 0
    missed_ms = audible_ms = pending_ms = 0

    for channel_data in channels:
        channel = channel_data["channel"]
        sm_windows = merge_intervals(
            (w["start_ms"], w["end_ms"]) for w in channel_data.get("sm_windows", [])
        )
        positions = channel_data.get("positions", [])
        channel_positions = [p["position"] for p in positions]
        channel_logs_complete = all(bool(p.get("logs_complete")) for p in positions)
        missing_positions = [
            p["position"] for p in positions if not bool(p.get("logs_complete"))
        ]

        # 每个岗位按键窗先合并；逐对求与舞监发话窗的交集（重叠证据片）
        collision_pieces: list[dict] = []
        for pos in positions:
            position = pos["position"]
            ptt_windows = merge_intervals(
                (w["start_ms"], w["end_ms"]) for w in pos.get("ptt_windows", [])
            )
            for ptt_start, ptt_end in ptt_windows:
                for ov_start, ov_end in intersect_intervals(
                    sm_windows, [(ptt_start, ptt_end)]
                ):
                    collision_pieces.append(
                        {
                            "position": position,
                            "start_ms": ov_start,
                            "end_ms": ov_end,
                            "ptt_start_ms": ptt_start,
                            "ptt_end_ms": ptt_end,
                        }
                    )

        # 同频道所有重叠片合并成漏听时段段（跨抢话者桥接时仍为连续段）
        collision_segments = merge_intervals(
            (piece["start_ms"], piece["end_ms"]) for piece in collision_pieces
        )
        collision_union = collision_segments

        for seg_start, seg_end in collision_segments:
            seq_missed += 1
            finding_id = f"M{seq_missed:03d}"
            duration = seg_end - seg_start
            missed_ms += duration

            interrupters: list[dict] = []
            seen: set[tuple] = set()
            for piece in collision_pieces:
                if piece["end_ms"] <= seg_start or piece["start_ms"] >= seg_end:
                    continue
                ov_start = max(piece["start_ms"], seg_start)
                ov_end = min(piece["end_ms"], seg_end)
                entry_key = (
                    piece["position"], ov_start, ov_end,
                    piece["ptt_start_ms"], piece["ptt_end_ms"],
                )
                if entry_key in seen:
                    continue
                seen.add(entry_key)
                interrupters.append(
                    {
                        "position": piece["position"],
                        "start_ms": ov_start,
                        "end_ms": ov_end,
                        "duration_ms": ov_end - ov_start,
                        "ptt_start_ms": piece["ptt_start_ms"],
                        "ptt_end_ms": piece["ptt_end_ms"],
                    }
                )

                group = groups.get(piece["position"])
                if group is None:
                    group = {
                        "group_id": f"G{len(groups) + 1:03d}",
                        "position": piece["position"],
                        "team": f"{piece['position']}班组",
                        "finding_ids": [],
                        "channels": [],
                        "overlap_ms": 0,
                    }
                    groups[piece["position"]] = group
                if finding_id not in group["finding_ids"]:
                    group["finding_ids"].append(finding_id)
                if channel not in group["channels"]:
                    group["channels"].append(channel)
                group["overlap_ms"] += ov_end - ov_start

            missed.append(
                {
                    "finding_id": finding_id,
                    "kind": "missed",
                    "channel": channel,
                    "start_ms": seg_start,
                    "end_ms": seg_end,
                    "duration_ms": duration,
                    # 该频道登记在册、本应接收舞监发话的全部岗位
                    "affected_positions": list(channel_positions),
                    # 重叠段内实际按键的岗位（抢话者）及其重叠子段
                    "interrupters": interrupters,
                }
            )

        # 其余时段：舞监发话扣除全部串话重叠
        for rem_start, rem_end in subtract_intervals(sm_windows, collision_union):
            duration = rem_end - rem_start
            if channel_logs_complete:
                seq_audible += 1
                audible_ms += duration
                audible.append(
                    {
                        "item_id": f"A{seq_audible:03d}",
                        "kind": "audible",
                        "channel": channel,
                        "start_ms": rem_start,
                        "end_ms": rem_end,
                        "duration_ms": duration,
                        "positions": list(channel_positions),
                    }
                )
            else:
                seq_pending += 1
                pending_ms += duration
                missing_text = "、".join(missing_positions) or "（未登记岗位日志状态）"
                pending.append(
                    {
                        "item_id": f"P{seq_pending:03d}",
                        "kind": "pending",
                        "channel": channel,
                        "start_ms": rem_start,
                        "end_ms": rem_end,
                        "duration_ms": duration,
                        "reason": (
                            f"频道 {channel} 日志不齐（缺档岗位：{missing_text}）；"
                            "该非重叠发话时段无法确认可听，列为待查"
                        ),
                        "missing_positions": list(missing_positions),
                    }
                )

    handover_groups = list(groups.values())
    # 组内 finding 编号按出现顺序整理
    for group in handover_groups:
        group["finding_ids"] = sorted(
            group["finding_ids"], key=lambda fid: int(fid[1:])
        )

    return {
        "timeline_unit": "integer_ms",
        "verdict": _verdict(missed, audible, pending),
        "counts": {
            "channels": len(channels),
            "missed_segments": len(missed),
            "missed_overlap_ms": missed_ms,
            "audible_segments": len(audible),
            "audible_ms": audible_ms,
            "pending_segments": len(pending),
            "pending_ms": pending_ms,
            "handover_groups": len(handover_groups),
        },
        "missed": missed,
        "audible": audible,
        "pending": pending,
        "handover_groups": handover_groups,
    }
