#!/usr/bin/env bash
# 对讲漏听复盘：补录前后的交办端到端演示 + 轻量断言。
#
# 用法一（推荐，对接已启动的服务）：
#   CUE_DB_PATH=/tmp/intercom-demo/stage.db \
#     .venv/bin/uvicorn app.main:app --host 127.0.0.1 --port 8012
#   bash scripts/intercom_demo.sh
#
# 用法二（脚本自启临时 uvicorn，跑完自动关闭）：
#   START_SERVER=1 PYTHON=.venv/bin/python bash scripts/intercom_demo.sh
#
# 所有时间均为同一时间轴上的整数毫秒。
set -euo pipefail

ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
BASE="${BASE:-http://127.0.0.1:8012}"
PORT="${PORT:-8012}"
OUT="${OUT:-/tmp/intercom-demo}"
mkdir -p "$OUT"

SERVER_PID=""
cleanup() {
  if [ -n "$SERVER_PID" ]; then
    kill "$SERVER_PID" 2>/dev/null || true
    wait "$SERVER_PID" 2>/dev/null || true
  fi
}
trap cleanup EXIT

if ! curl -sf "$BASE/health" >/dev/null 2>&1; then
  if [ "${START_SERVER:-0}" != "1" ]; then
    echo "服务未在 $BASE 运行。请先启动 uvicorn（见 README「对讲漏听复盘」），" >&2
    echo "或用 START_SERVER=1 PYTHON=.venv/bin/python bash scripts/intercom_demo.sh 自启临时服务。" >&2
    exit 1
  fi
  export CUE_DB_PATH="${CUE_DB_PATH:-$OUT/stage.db}"
  PY="${PYTHON:-python3}"
  echo "== 自启服务 $BASE （DB=$CUE_DB_PATH, log=$OUT/server.log） =="
  ( cd "$ROOT" && exec "$PY" -m uvicorn app.main:app --host 127.0.0.1 --port "$PORT" ) \
    >"$OUT/server.log" 2>&1 &
  SERVER_PID=$!
  curl -sf --retry 40 --retry-connrefused --retry-delay 1 "$BASE/health" >/dev/null
fi

pp() { python3 -c "import sys,json;print(json.dumps(json.load(sys.stdin),ensure_ascii=False,indent=2));"; }
code() { curl -s -o "$OUT/resp.json" -w "%{http_code}" "$@"; }

# ---------- 0. 准备一条已发提示（沿用发令主线） ----------
cat > "$OUT/cue.json" <<'JSON'
{
  "title": "开场提示（复盘演示）",
  "positions": [
    {"position": "音响", "command": "音效起", "requires": []},
    {"position": "灯光", "command": "面光起", "requires": ["音响"]},
    {"position": "幕工", "command": "开幕", "requires": ["灯光", "音响"]}
  ]
}
JSON

echo "== 1. 建提示并按依赖顺序全员报就绪、凭 v1 发令 =="
CUE_CODE=$(code -X POST "$BASE/api/cues" -H 'Content-Type: application/json' --data @"$OUT/cue.json")
echo "POST /api/cues -> $CUE_CODE"
CID=$(python3 -c "import json;print(json.load(open('$OUT/resp.json'))['cue_id'])")
echo "cue_id=$CID"
for P in 音响 灯光 幕工; do
  RC=$(code -X POST "$BASE/api/cues/$CID/ready" -H 'Content-Type: application/json' \
    -d "{\"position\":\"$P\",\"version\":1}")
  echo "ready $P -> $RC"
done
FIRE_CODE=$(code -X POST "$BASE/api/cues/$CID/fire" -H 'Content-Type: application/json' -d '{"version":1}')
echo "fire -> $FIRE_CODE"
[ "$FIRE_CODE" = "200" ]

# ---------- 1. 补录前登记：2 段确定漏听 + 2 段缺档待查 ----------
cat > "$OUT/archive_v1.json" <<'JSON'
{
  "note": "首次登记：CH2 灯光专频日志缺档",
  "channels": [
    {
      "channel": "CH1-主控",
      "sm_windows": [{"start_ms": 10000, "end_ms": 20000}],
      "positions": [
        {"position": "音响", "ptt_windows": [{"start_ms": 12000, "end_ms": 15000}], "logs_complete": true},
        {"position": "灯光", "ptt_windows": [], "logs_complete": true}
      ]
    },
    {
      "channel": "CH2-灯光专频",
      "sm_windows": [{"start_ms": 30000, "end_ms": 40000}],
      "positions": [
        {"position": "灯光", "ptt_windows": [{"start_ms": 32000, "end_ms": 34000}], "logs_complete": false}
      ]
    },
    {
      "channel": "CH3-幕工专频",
      "sm_windows": [{"start_ms": 50000, "end_ms": 56000}],
      "positions": [
        {"position": "幕工", "ptt_windows": [], "logs_complete": true}
      ]
    }
  ]
}
JSON

echo "== 2. 补录前：登记档案 #1（含确定漏听与缺档） =="
A1_CODE=$(code -X POST "$BASE/api/cues/$CID/intercom/archives" \
  -H 'Content-Type: application/json' --data @"$OUT/archive_v1.json")
echo "POST archives -> $A1_CODE"
[ "$A1_CODE" = "201" ]
cp "$OUT/resp.json" "$OUT/a1.json"
python3 - <<'PY'
import json
a = json.load(open('/tmp/intercom-demo/a1.json'))
an = a['analysis']
print("archive_id=%s seq=%s verdict=%s" % (a['archive_id'], a['seq'], an['verdict']))
for m in an['missed']:
    print("  漏听 %s %s [%s,%s) 受影响=%s 抢话者=%s" % (
        m['finding_id'], m['channel'], m['start_ms'], m['end_ms'],
        m['affected_positions'], [i['position'] for i in m['interrupters']]))
for p in an['pending']:
    print("  待查 %s %s [%s,%s) 缺档岗位=%s" % (
        p['item_id'], p['channel'], p['start_ms'], p['end_ms'], p['missing_positions']))
PY
A1_ID=$(python3 -c "import json;print(json.load(open('$OUT/a1.json'))['archive_id'])")

echo "== 3. 凭档案 #1 开交办单 #1：确定项先交办，待查项标明 =="
cat > "$OUT/order_v1.json" <<JSON
{"archive_id": $A1_ID, "assignee": "音响班组、灯光班组",
 "handover_note": "请核对当班按键记录与频道日志，排查串话来源；灯光专频缺档待补。"}
JSON
O1_CODE=$(code -X POST "$BASE/api/intercom/orders" \
  -H 'Content-Type: application/json' --data @"$OUT/order_v1.json")
echo "POST orders -> $O1_CODE"
[ "$O1_CODE" = "201" ]
cp "$OUT/resp.json" "$OUT/o1.json"
python3 -c "import json;o=json.load(open('$OUT/o1.json'));print('order',o['order_no'],'pending_marked=',o['pending_marked'],'missed=',o['missed_count'],'pending=',o['pending_count'])"

echo "== 4. 重复凭档案 #1 开单应 409 =="
DUP_CODE=$(code -X POST "$BASE/api/intercom/orders" \
  -H 'Content-Type: application/json' --data @"$OUT/order_v1.json")
echo "duplicate order -> $DUP_CODE ($(python3 -c "import json;print(json.load(open('$OUT/resp.json'))['detail'])"))"
[ "$DUP_CODE" = "409" ]

# ---------- 2. 补录：灯光专频日志补齐，另开档案 #2 ----------
cat > "$OUT/archive_v2.json" <<'JSON'
{
  "note": "补录：CH2 灯光专频缺失日志已补齐并复核（时间轴数据不变）",
  "channels": [
    {
      "channel": "CH1-主控",
      "sm_windows": [{"start_ms": 10000, "end_ms": 20000}],
      "positions": [
        {"position": "音响", "ptt_windows": [{"start_ms": 12000, "end_ms": 15000}], "logs_complete": true},
        {"position": "灯光", "ptt_windows": [], "logs_complete": true}
      ]
    },
    {
      "channel": "CH2-灯光专频",
      "sm_windows": [{"start_ms": 30000, "end_ms": 40000}],
      "positions": [
        {"position": "灯光", "ptt_windows": [{"start_ms": 32000, "end_ms": 34000}], "logs_complete": true}
      ]
    },
    {
      "channel": "CH3-幕工专频",
      "sm_windows": [{"start_ms": 50000, "end_ms": 56000}],
      "positions": [
        {"position": "幕工", "ptt_windows": [], "logs_complete": true}
      ]
    }
  ]
}
JSON

echo "== 5. 补录后登记档案 #2（新序号，旧档案不改） =="
A2_CODE=$(code -X POST "$BASE/api/cues/$CID/intercom/archives" \
  -H 'Content-Type: application/json' --data @"$OUT/archive_v2.json")
echo "POST archives -> $A2_CODE"
[ "$A2_CODE" = "201" ]
cp "$OUT/resp.json" "$OUT/a2.json"
python3 - <<'PY'
import json
a = json.load(open('/tmp/intercom-demo/a2.json'))
an = a['analysis']
print("archive_id=%s seq=%s missed=%s pending=%s audible=%s" % (
    a['archive_id'], a['seq'], an['counts']['missed_segments'],
    an['counts']['pending_segments'], an['counts']['audible_segments']))
print("verdict:", an['verdict'])
PY
A2_ID=$(python3 -c "import json;print(json.load(open('$OUT/a2.json'))['archive_id'])")

echo "== 6. 凭档案 #2 另开交办单 #2（无待查） =="
cat > "$OUT/order_v2.json" <<JSON
{"archive_id": $A2_ID, "assignee": "音响班组、灯光班组",
 "handover_note": "补录后复核：剩余发话时段均可听，继续排查两段串话抢话来源。"}
JSON
O2_CODE=$(code -X POST "$BASE/api/intercom/orders" \
  -H 'Content-Type: application/json' --data @"$OUT/order_v2.json")
echo "POST orders -> $O2_CODE"
[ "$O2_CODE" = "201" ]
cp "$OUT/resp.json" "$OUT/o2.json"
python3 -c "import json;o=json.load(open('$OUT/o2.json'));print('order',o['order_no'],'pending_marked=',o['pending_marked'],'missed=',o['missed_count'],'pending=',o['pending_count'])"

# ---------- 3. 旧单与旧依据仍可查；列表核对 ----------
echo "== 7. 交办单列表与旧单 #1 快照核对 =="
curl -s "$BASE/api/intercom/orders?cue_id=$CID" | pp
curl -s "$BASE/api/intercom/orders/1" > "$OUT/order1_full.json"
curl -s "$BASE/api/intercom/orders/2" > "$OUT/order2_full.json"
curl -s "$BASE/api/cues/$CID/intercom/archives" > "$OUT/archives_list.json"

python3 - <<'PY'
import json
o1 = json.load(open('/tmp/intercom-demo/order1_full.json'))
o2 = json.load(open('/tmp/intercom-demo/order2_full.json'))
a1 = json.load(open('/tmp/intercom-demo/a1.json'))
a2 = json.load(open('/tmp/intercom-demo/a2.json'))
assert o1['pending_count'] == 2 and o1['pending_marked'] is True
assert o1['basis']['seq'] == 1 and o1['basis']['analysis']['counts']['pending_segments'] == 2
assert o1['conclusion']['counts']['pending_segments'] == 2, "旧单结论快照必须停留在补录前"
assert o2['pending_count'] == 0 and o2['pending_marked'] is False
assert o2['basis']['seq'] == 2 and o2['basis']['analysis']['counts']['pending_segments'] == 0
assert a1['analysis']['counts']['pending_segments'] == 2, "旧档案不得被补录改写"
assert [a['seq'] for a in json.load(open('/tmp/intercom-demo/archives_list.json'))] == [1, 2]
print("ASSERT OK: 补录前单含 2 条待查；补录后新单无待查；旧单/旧档案依据原样可查")
PY

echo "== 8. SQLite 卷中新表落盘核对 =="
DB="${CUE_DB_PATH:-/tmp/intercom-demo/stage.db}"
python3 - "$DB" <<'PY'
import sqlite3, sys
con = sqlite3.connect(sys.argv[1])
tables = [r[0] for r in con.execute(
    "select name from sqlite_master where type='table' order by name")]
print("tables:", tables)
assert "intercom_archives" in tables and "intercom_orders" in tables
print("archives:", con.execute("select id, cue_id, seq, note from intercom_archives").fetchall())
print("orders:", con.execute("select id, order_no, cue_id, archive_id, pending_marked, status from intercom_orders").fetchall())
PY

echo "INTERCOM DEMO OK"
