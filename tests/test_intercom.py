"""对讲漏听复盘 API 自测：

- 仅已发提示可登记；
- 整数毫秒时段校验、频道/岗位结构校验；
- 重叠 => 确定漏听（受影响岗位/时段/抢话者），余段按日志齐全判可听或缺档待查；
- 交办方式：确定项先交办 + 待查项标明；无确定漏听拒开；一档案一单；
- 补录新建档案、另开新单，旧单结论快照与旧依据永久可查。
"""
from __future__ import annotations

from app.intercom import analyze_registration, merge_intervals, subtract_intervals

# 与 test_flows 一致的三岗位稿件（音响 -> 灯光 -> 幕工）
CUE_BODY = {
    "title": "开场提示",
    "positions": [
        {"position": "音响", "command": "音效起", "requires": []},
        {"position": "灯光", "command": "面光起", "requires": ["音响"]},
        {"position": "幕工", "command": "开幕", "requires": ["灯光", "音响"]},
    ],
}

# 补录前档案：CH1 主控共享频道有抢话；CH2 灯光专频重叠且日志缺档；CH3 幕工可听
ARCHIVE_V1 = {
    "note": "首次登记：灯光专频日志缺档",
    "channels": [
        {
            "channel": "CH1-主控",
            "sm_windows": [{"start_ms": 10000, "end_ms": 20000}],
            "positions": [
                {"position": "音响", "ptt_windows": [{"start_ms": 12000, "end_ms": 15000}],
                 "logs_complete": True},
                {"position": "灯光", "ptt_windows": [], "logs_complete": True},
            ],
        },
        {
            "channel": "CH2-灯光专频",
            "sm_windows": [{"start_ms": 30000, "end_ms": 40000}],
            "positions": [
                {"position": "灯光",
                 "ptt_windows": [{"start_ms": 32000, "end_ms": 34000}],
                 "logs_complete": False},
            ],
        },
        {
            "channel": "CH3-幕工专频",
            "sm_windows": [{"start_ms": 50000, "end_ms": 56000}],
            "positions": [
                {"position": "幕工", "ptt_windows": [], "logs_complete": True},
            ],
        },
    ],
}

# 补录后档案：仅把 CH2 灯光日志补为齐全（时间轴数据不变）
ARCHIVE_V2 = {
    "note": "补录：灯光专频缺失日志已补齐并复核",
    "channels": [
        dict(ch, positions=[dict(p) for p in ch["positions"]])
        for ch in ARCHIVE_V1["channels"]
    ],
}
ARCHIVE_V2["channels"][1]["positions"][0]["logs_complete"] = True


def _fired_cue(client) -> int:
    """建提示 -> 按依赖全员就绪 -> 凭 v1 发令留档，返回 cue_id。"""
    cue_id = client.post("/api/cues", json=CUE_BODY).json()["cue_id"]
    for pos in ("音响", "灯光", "幕工"):
        r = client.post(f"/api/cues/{cue_id}/ready",
                        json={"position": pos, "version": 1})
        assert r.status_code == 200, r.text
    r = client.post(f"/api/cues/{cue_id}/fire", json={"version": 1})
    assert r.status_code == 200, r.text
    return cue_id


def _register(client, cue_id: int, body: dict):
    return client.post(f"/api/cues/{cue_id}/intercom/archives", json=body)


# ---------- 前置与校验 ----------

def test_review_requires_fired_cue(client):
    cue_id = client.post("/api/cues", json=CUE_BODY).json()["cue_id"]
    r = _register(client, cue_id, ARCHIVE_V1)
    assert r.status_code == 409
    assert "尚未发令" in r.json()["detail"]


def test_archive_validation(client):
    cue_id = _fired_cue(client)

    # 时段 end <= start -> 422
    bad_window = {
        "channels": [{
            "channel": "CH",
            "sm_windows": [{"start_ms": 100, "end_ms": 100}],
            "positions": [{"position": "音响", "ptt_windows": [], "logs_complete": True}],
        }]
    }
    assert _register(client, cue_id, bad_window).status_code == 422

    # 负毫秒 -> 422
    bad_neg = {
        "channels": [{
            "channel": "CH",
            "sm_windows": [{"start_ms": -1, "end_ms": 100}],
            "positions": [{"position": "音响", "ptt_windows": [], "logs_complete": True}],
        }]
    }
    assert _register(client, cue_id, bad_neg).status_code == 422

    # 空频道列表 -> 422；频道无岗位 -> 422
    assert _register(client, cue_id, {"channels": []}).status_code == 422
    empty_pos = {"channels": [{"channel": "CH", "sm_windows": [], "positions": []}]}
    assert _register(client, cue_id, empty_pos).status_code == 422

    # 同一份登记频道重名 -> 400
    dup_channel = {
        "channels": [
            {"channel": "CH1", "sm_windows": [],
             "positions": [{"position": "音响", "ptt_windows": [], "logs_complete": True}]},
            {"channel": "CH1", "sm_windows": [],
             "positions": [{"position": "灯光", "ptt_windows": [], "logs_complete": True}]},
        ]
    }
    r = _register(client, cue_id, dup_channel)
    assert r.status_code == 400 and "重复出现" in r.json()["detail"]

    # 岗位不在发令快照中 -> 400
    unknown_pos = {
        "channels": [{
            "channel": "CHX",
            "sm_windows": [{"start_ms": 0, "end_ms": 1000}],
            "positions": [{"position": "客串", "ptt_windows": [], "logs_complete": True}],
        }]
    }
    r = _register(client, cue_id, unknown_pos)
    assert r.status_code == 400 and "不在已发提示" in r.json()["detail"]

    # 同频道岗位重复 -> 400
    dup_pos = {
        "channels": [{
            "channel": "CH1",
            "sm_windows": [],
            "positions": [
                {"position": "音响", "ptt_windows": [], "logs_complete": True},
                {"position": "音响", "ptt_windows": [], "logs_complete": True},
            ],
        }]
    }
    r = _register(client, cue_id, dup_pos)
    assert r.status_code == 400 and "重复登记" in r.json()["detail"]

    # 不存在的提示 -> 404
    r = _register(client, 9999, ARCHIVE_V1)
    assert r.status_code == 404


# ---------- 分析判定 ----------

def test_analysis_missed_audible_pending(client):
    cue_id = _fired_cue(client)
    r = _register(client, cue_id, ARCHIVE_V1)
    assert r.status_code == 201, r.text
    archive = r.json()
    assert archive["archive_id"] == 1
    assert archive["seq"] == 1
    assert archive["order_id"] is None
    analysis = archive["analysis"]
    c = analysis["counts"]
    assert c["missed_segments"] == 2
    assert c["missed_overlap_ms"] == 5000
    assert c["audible_segments"] == 3
    assert c["audible_ms"] == 13000
    assert c["pending_segments"] == 2
    assert c["pending_ms"] == 8000
    assert "确定漏听" in analysis["verdict"] and "待查" in analysis["verdict"]

    by_id = {m["finding_id"]: m for m in analysis["missed"]}
    m1 = by_id["M001"]
    assert m1["channel"] == "CH1-主控"
    assert (m1["start_ms"], m1["end_ms"], m1["duration_ms"]) == (12000, 15000, 3000)
    # 受影响岗位 = 该共享频道登记在册的全部岗位
    assert m1["affected_positions"] == ["音响", "灯光"]
    assert len(m1["interrupters"]) == 1
    it = m1["interrupters"][0]
    assert it["position"] == "音响"  # 抢话者
    assert (it["start_ms"], it["end_ms"]) == (12000, 15000)
    assert (it["ptt_start_ms"], it["ptt_end_ms"]) == (12000, 15000)

    m2 = by_id["M002"]
    assert m2["channel"] == "CH2-灯光专频"
    assert (m2["start_ms"], m2["end_ms"]) == (32000, 34000)
    assert m2["affected_positions"] == ["灯光"]
    assert m2["interrupters"][0]["position"] == "灯光"

    # 可听余段：CH1 扣除重叠后的两段 + CH3 整段
    audible = {(a["channel"], a["start_ms"], a["end_ms"]) for a in analysis["audible"]}
    assert ("CH1-主控", 10000, 12000) in audible
    assert ("CH1-主控", 15000, 20000) in audible
    assert ("CH3-幕工专频", 50000, 56000) in audible

    # 缺档频道的余段全部待查，并列出缺档岗位
    pending = analysis["pending"]
    assert [(p["start_ms"], p["end_ms"]) for p in pending] == [
        (30000, 32000), (34000, 40000)
    ]
    assert all(p["channel"] == "CH2-灯光专频" for p in pending)
    assert all(p["missing_positions"] == ["灯光"] for p in pending)
    assert all("缺档" in p["reason"] for p in pending)

    # 交办分组按抢话岗位
    groups = {g["position"]: g for g in analysis["handover_groups"]}
    assert set(groups) == {"音响", "灯光"}
    assert groups["音响"]["team"] == "音响班组"
    assert groups["音响"]["finding_ids"] == ["M001"]
    assert groups["灯光"]["finding_ids"] == ["M002"]

    # 档案原文与结论可经独立接口查回，且与登记响应一致
    got = client.get(f"/api/intercom/archives/{archive['archive_id']}")
    assert got.status_code == 200
    assert got.json()["analysis"] == analysis
    assert len(got.json()["payload"]) == 3
    listed = client.get(f"/api/cues/{cue_id}/intercom/archives").json()
    assert [a["seq"] for a in listed] == [1]
    latest = client.get(f"/api/cues/{cue_id}/intercom/archives/latest")
    assert latest.status_code == 200 and latest.json()["archive_id"] == archive["archive_id"]


def test_engine_merges_overlapping_and_multi_interrupter():
    # 同一岗位两段重叠按键合并为一个抢话段
    r = analyze_registration([{
        "channel": "C",
        "sm_windows": [{"start_ms": 0, "end_ms": 100}],
        "positions": [{
            "position": "音响",
            "ptt_windows": [{"start_ms": 10, "end_ms": 30},
                             {"start_ms": 25, "end_ms": 40}],
            "logs_complete": True,
        }],
    }])
    assert len(r["missed"]) == 1
    m = r["missed"][0]
    assert (m["start_ms"], m["end_ms"]) == (10, 40)
    assert len(m["interrupters"]) == 1
    assert m["interrupters"][0]["duration_ms"] == 30

    # 两个岗位按键相接/重叠桥接成一段漏听，抢话者各记一条
    r2 = analyze_registration([{
        "channel": "C",
        "sm_windows": [{"start_ms": 0, "end_ms": 100}],
        "positions": [
            {"position": "音响", "ptt_windows": [{"start_ms": 10, "end_ms": 20}],
             "logs_complete": True},
            {"position": "灯光", "ptt_windows": [{"start_ms": 19, "end_ms": 30}],
             "logs_complete": True},
        ],
    }])
    assert len(r2["missed"]) == 1
    m2 = r2["missed"][0]
    assert (m2["start_ms"], m2["end_ms"]) == (10, 30)
    assert {i["position"] for i in m2["interrupters"]} == {"音响", "灯光"}
    assert m2["affected_positions"] == ["音响", "灯光"]

    # 区间代数基础性质
    assert merge_intervals([(5, 9), (0, 4), (4, 6)]) == [(0, 9)]
    assert subtract_intervals([(0, 100)], [(10, 30), (40, 50)]) == [(0, 10), (30, 40), (50, 100)]


# ---------- 开交办单（方式 A：确定项先交办 + 待查标明） ----------

def test_create_order_partial_assignment_and_duplicate_rejected(client):
    cue_id = _fired_cue(client)
    archive_id = _register(client, cue_id, ARCHIVE_V1).json()["archive_id"]

    r = client.post("/api/intercom/orders", json={
        "archive_id": archive_id,
        "assignee": "音响班组、灯光班组",
        "handover_note": "请核对当班按键记录，48 小时内回填排查结论。",
    })
    assert r.status_code == 201, r.text
    order = r.json()
    assert order["order_id"] == 1
    assert order["order_no"].startswith("JD")
    assert order["cue_id"] == cue_id
    assert order["cue_title"] == "开场提示"
    assert order["archive_id"] == archive_id
    assert order["archive_seq"] == 1
    assert order["status"] == "issued"
    assert order["pending_marked"] is True  # 含缺档待查，已标明
    assert order["missed_count"] == 2
    assert order["pending_count"] == 2
    assert len(order["conclusion"]["missed"]) == 2
    assert len(order["pending"]) == 2
    assert {g["position"] for g in order["handover_groups"]} == {"音响", "灯光"}
    # 依据就是同一份已保存档案
    assert order["basis"]["archive_id"] == archive_id
    assert order["basis"]["seq"] == 1
    assert len(order["basis"]["payload"]) == 3
    assert order["basis"]["analysis"] == order["conclusion"]

    # 列表与详情可查
    listed = client.get("/api/intercom/orders").json()
    assert len(listed) == 1 and listed[0]["order_id"] == 1
    by_cue = client.get(f"/api/intercom/orders?cue_id={cue_id}").json()
    assert len(by_cue) == 1
    assert client.get("/api/intercom/orders/1").status_code == 200
    assert client.get("/api/intercom/orders/9999").status_code == 404

    # 同一档案重复开单 -> 409
    r = client.post("/api/intercom/orders", json={"archive_id": archive_id})
    assert r.status_code == 409 and "已开过交办单" in r.json()["detail"]

    # 档案回带 order_id
    got = client.get(f"/api/intercom/archives/{archive_id}").json()
    assert got["order_id"] == 1


def test_order_rejected_when_no_confirmed_missed(client):
    cue_id = _fired_cue(client)

    # 只有缺档待查、没有重叠漏听
    pending_only = {"channels": [{
        "channel": "CH-缺档",
        "sm_windows": [{"start_ms": 0, "end_ms": 1000}],
        "positions": [{"position": "幕工", "ptt_windows": [], "logs_complete": False}],
    }]}
    a1 = _register(client, cue_id, pending_only).json()
    assert a1["analysis"]["counts"]["missed_segments"] == 0
    assert a1["analysis"]["counts"]["pending_segments"] == 1
    r = client.post("/api/intercom/orders", json={"archive_id": a1["archive_id"]})
    assert r.status_code == 409 and "没有确定漏听" in r.json()["detail"]

    # 全部可听、无任何问题
    all_clear = {"channels": [{
        "channel": "CH-齐全",
        "sm_windows": [{"start_ms": 0, "end_ms": 1000}],
        "positions": [{"position": "幕工",
                       "ptt_windows": [{"start_ms": 200, "end_ms": 300}],
                       "logs_complete": True}],
    }]}
    # 注意 200-300 与发话重叠 -> 其实有漏听；改成无重叠按键
    all_clear["channels"][0]["positions"][0]["ptt_windows"] = [
        {"start_ms": 2000, "end_ms": 2100}
    ]
    a2 = _register(client, cue_id, all_clear).json()
    assert a2["analysis"]["counts"]["missed_segments"] == 0
    assert a2["analysis"]["counts"]["pending_segments"] == 0
    r = client.post("/api/intercom/orders", json={"archive_id": a2["archive_id"]})
    assert r.status_code == 409 and "未发现漏听" in r.json()["detail"]

    # 不存在的档案开单 -> 404
    r = client.post("/api/intercom/orders", json={"archive_id": 9999})
    assert r.status_code == 404
    assert client.get("/api/intercom/orders").json() == []


# ---------- 补录前后：另开新单，旧单旧依据可查 ----------

def test_supplement_new_archive_new_order_old_preserved(client):
    cue_id = _fired_cue(client)

    # —— 补录前：档案 1 有确定漏听 + 缺档待查，开单 1（先交办确定项、标明待查）——
    a1 = _register(client, cue_id, ARCHIVE_V1).json()
    o1 = client.post("/api/intercom/orders",
                     json={"archive_id": a1["archive_id"],
                           "handover_note": "首次交办：灯光频道日志待补"}).json()
    assert o1["pending_marked"] is True
    assert o1["pending_count"] == 2

    # —— 补录：提交第二份完整档案（灯光日志补齐），序号 2 ——
    r2 = _register(client, cue_id, ARCHIVE_V2)
    assert r2.status_code == 201, r2.text
    a2 = r2.json()
    assert a2["seq"] == 2
    an2 = a2["analysis"]
    assert an2["counts"]["missed_segments"] == 2  # 重叠事实不变
    assert an2["counts"]["pending_segments"] == 0  # 缺档消除
    audible_keys = {(a["channel"], a["start_ms"], a["end_ms"]) for a in an2["audible"]}
    assert ("CH2-灯光专频", 30000, 32000) in audible_keys
    assert ("CH2-灯光专频", 34000, 40000) in audible_keys

    # —— 补录后另开新单 2 ——
    o2_resp = client.post("/api/intercom/orders", json={"archive_id": a2["archive_id"]})
    assert o2_resp.status_code == 201, o2_resp.text
    o2 = o2_resp.json()
    assert o2["order_id"] == 2
    assert o2["archive_seq"] == 2
    assert o2["pending_marked"] is False
    assert o2["pending"] == []
    assert o2["missed_count"] == 2

    # 列表中两单齐全、顺序为开单先后
    orders = client.get(f"/api/intercom/orders?cue_id={cue_id}").json()
    assert [o["order_id"] for o in orders] == [1, 2]
    assert [o["archive_seq"] for o in orders] == [1, 2]
    assert orders[0]["pending_marked"] is True
    assert orders[1]["pending_marked"] is False

    # 旧单 1 的结论快照仍是补录前的（含 2 条待查）
    old = client.get("/api/intercom/orders/1").json()
    assert old["pending_count"] == 2
    assert [p["item_id"] for p in old["pending"]] == ["P001", "P002"]
    assert old["conclusion"]["counts"]["pending_segments"] == 2
    # 旧单依据仍是档案 1 的原文与旧结论
    assert old["basis"]["archive_id"] == a1["archive_id"]
    assert old["basis"]["seq"] == 1
    assert old["basis"]["analysis"]["counts"]["pending_segments"] == 2
    assert old["basis"]["note"] == ARCHIVE_V1["note"]

    # 新单 2 依据档案 2
    new = client.get("/api/intercom/orders/2").json()
    assert new["basis"]["archive_id"] == a2["archive_id"]
    assert new["basis"]["seq"] == 2
    assert new["basis"]["analysis"]["counts"]["pending_segments"] == 0
    assert new["basis"]["note"] == ARCHIVE_V2["note"]

    # 档案 1 本身未被补录改写，仍可查；两档案列表齐全且各自回带单号
    a1_again = client.get(f"/api/intercom/archives/{a1['archive_id']}").json()
    assert a1_again["seq"] == 1
    assert a1_again["analysis"]["counts"]["pending_segments"] == 2
    assert a1_again["order_id"] == 1
    a2_again = client.get(f"/api/intercom/archives/{a2['archive_id']}").json()
    assert a2_again["order_id"] == 2
    archives = client.get(f"/api/cues/{cue_id}/intercom/archives").json()
    assert [a["seq"] for a in archives] == [1, 2]
    assert [a["order_id"] for a in archives] == [1, 2]

    # 最新档案指向补录后的第 2 份
    latest = client.get(f"/api/cues/{cue_id}/intercom/archives/latest").json()
    assert latest["archive_id"] == a2["archive_id"]

    # 档案 2 也只能开一张单
    assert client.post("/api/intercom/orders",
                       json={"archive_id": a2["archive_id"]}).status_code == 409

    # 其他提示的交办单过滤不受影响（全局列表仍为两单）
    assert len(client.get("/api/intercom/orders").json()) == 2
