"""请求 / 响应 Pydantic 模型（/docs 中据此展示中文接口说明）。"""
from __future__ import annotations

from datetime import datetime
from typing import Literal

from pydantic import BaseModel, Field, field_validator, model_validator


class PositionIn(BaseModel):
    """单岗位口令及其必须先就绪的前置岗位。"""

    position: str = Field(..., min_length=1, max_length=100, description="岗位名，如 音响/灯光/幕工")
    command: str = Field(..., min_length=1, max_length=300, description="该岗位在本提示下的口令原文")
    requires: list[str] = Field(
        default_factory=list, description="须先就绪的岗位名列表（直接前置）"
    )

    @field_validator("position", "command")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("不能为空字符串")
        return v

    @field_validator("requires")
    @classmethod
    def _strip_requires(cls, v: list[str]) -> list[str]:
        return [r.strip() for r in v]


class CueCreate(BaseModel):
    title: str = Field(..., min_length=1, max_length=200, description="提示名称，如 开场提示")
    positions: list[PositionIn] = Field(..., min_length=1, description="各岗位口令与等待关系")


class CueRevise(BaseModel):
    positions: list[PositionIn] = Field(..., min_length=1, description="新版完整稿件（原稿照用的岗位原样回填）")
    note: str | None = Field(None, max_length=500, description="改版备注，可选")


class ReadyIn(BaseModel):
    position: str = Field(..., min_length=1, max_length=100, description="报就绪的岗位名")
    version: int = Field(..., ge=1, description="岗位据以报就绪的稿号（稿件版本号）")


class FireIn(BaseModel):
    version: int = Field(..., ge=1, description="舞监据以发令的稿号")


class PositionState(BaseModel):
    position: str
    command: str
    requires: list[str]
    ready: bool = Field(..., description="是否已按现行稿报就绪")
    ready_version: int | None = Field(None, description="已报就绪所依据的稿号")
    missing_requires: list[str] = Field(
        default_factory=list, description="尚未按现行稿就绪的前置岗位"
    )
    accepted: bool | None = Field(
        None, description="报就绪是否会被受理：前置齐备且稿号现行时为 true"
    )


class CueState(BaseModel):
    cue_id: int
    title: str
    current_version: int
    fired: bool
    all_ready: bool
    positions: list[PositionState]


class ReviseResult(BaseModel):
    cue_id: int
    version: int = Field(..., description="新稿号")
    invalidated: list[str] = Field(..., description="须重报就绪的岗位（含被改岗位及传递依赖）")
    carried: list[str] = Field(..., description="保留现行稿就绪状态的岗位")
    removed: list[str] = Field(..., description="新版中已删除的岗位")


class ReadyResult(BaseModel):
    cue_id: int
    position: str
    version: int = Field(..., description="受理后登记的稿号")
    state: CueState


class FireResult(BaseModel):
    cue_id: int
    version: int
    fired_at: datetime
    snapshot: list[PositionIn] = Field(..., description="当次口令留档快照")


class WaitRow(BaseModel):
    position: str
    waiting_for: list[str] = Field(..., description="直接前置中尚未按现行稿就绪者")
    transitive_unready: list[str] = Field(
        ..., description="传递依赖上尚未就绪的全部岗位（去重、不含直接项）"
    )
    ready: bool


class WaitOverview(BaseModel):
    cue_id: int
    current_version: int
    rows: list[WaitRow]


class FiringRecordOut(BaseModel):
    cue_id: int
    version: int
    fired_at: datetime
    snapshot: list[PositionIn]


class CueSummary(BaseModel):
    cue_id: int
    title: str
    current_version: int
    fired: bool
    all_ready: bool


# ==================== 对讲漏听复盘 ====================

class MsWindowIn(BaseModel):
    """同一时间轴上的整数毫秒时段，半开区间 [start_ms, end_ms)。"""

    start_ms: int = Field(..., ge=0, description="开始时刻（含），整数毫秒，≥0")
    end_ms: int = Field(..., ge=1, description="结束时刻（不含），整数毫秒，必须大于 start_ms")

    @model_validator(mode="after")
    def _check_order(self) -> "MsWindowIn":
        if self.end_ms <= self.start_ms:
            raise ValueError("end_ms 必须大于 start_ms")
        return self


class PositionLogIn(BaseModel):
    """某岗位在某频道上的按键时段与日志齐全标记。"""

    position: str = Field(..., min_length=1, max_length=100, description="岗位名，须为该已发提示留档中的岗位")
    ptt_windows: list[MsWindowIn] = Field(
        default_factory=list, description="该岗位的按键（PTT）时段列表，整数毫秒；允许重叠，服务端合并"
    )
    logs_complete: bool = Field(
        ..., description="该岗位本次对讲日志/按键记录是否齐全；false 表示缺档"
    )

    @field_validator("position")
    @classmethod
    def _strip_position(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("岗位名不能为空字符串")
        return v


class ChannelRegistrationIn(BaseModel):
    """一个对讲频道的登记：舞监在该频道的发话时段 + 频道内各岗位记录。"""

    channel: str = Field(..., min_length=1, max_length=100, description="频道名/编号，如 CH1-主控、灯光专频")
    sm_windows: list[MsWindowIn] = Field(
        default_factory=list, description="舞监在该频道的发话时段列表，整数毫秒"
    )
    positions: list[PositionLogIn] = Field(
        ..., min_length=1, description="该频道上各岗位的按键时段与日志齐全情况（至少一个岗位）"
    )

    @field_validator("channel")
    @classmethod
    def _strip_channel(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("频道名不能为空字符串")
        return v


_ARCHIVE_EXAMPLE = {
    "note": "《开场提示》首演复盘首次登记：灯光专频日志缺档",
    "channels": [
        {
            "channel": "CH1-主控",
            "sm_windows": [{"start_ms": 10000, "end_ms": 20000}],
            "positions": [
                {"position": "音响", "ptt_windows": [{"start_ms": 12000, "end_ms": 15000}], "logs_complete": True},
                {"position": "灯光", "ptt_windows": [], "logs_complete": True},
            ],
        },
        {
            "channel": "CH2-灯光专频",
            "sm_windows": [{"start_ms": 30000, "end_ms": 40000}],
            "positions": [
                {"position": "灯光", "ptt_windows": [{"start_ms": 32000, "end_ms": 34000}], "logs_complete": False}
            ],
        },
        {
            "channel": "CH3-幕工专频",
            "sm_windows": [{"start_ms": 50000, "end_ms": 56000}],
            "positions": [
                {"position": "幕工", "ptt_windows": [], "logs_complete": True}
            ],
        },
    ],
}


class ArchiveCreate(BaseModel):
    """登记一份对讲复盘档案（首次登记或补录均走此接口；每次提交生成不可变新档案）。"""

    note: str | None = Field(None, max_length=500, description="登记备注，如补录说明")
    channels: list[ChannelRegistrationIn] = Field(
        ..., min_length=1, description="各岗位所属频道、舞监各频道发话时段、各岗按键时段与日志齐全标记"
    )

    model_config = {"json_schema_extra": {"example": _ARCHIVE_EXAMPLE}}


class InterrupterOut(BaseModel):
    position: str = Field(..., description="抢话者（实际按键的岗位）")
    start_ms: int = Field(..., description="该抢话按键与漏听段的重叠起点")
    end_ms: int = Field(..., description="该抢话按键与漏听段的重叠终点")
    duration_ms: int
    ptt_start_ms: int = Field(..., description="对应按键窗起点")
    ptt_end_ms: int = Field(..., description="对应按键窗终点")


class MissedFindingOut(BaseModel):
    finding_id: str = Field(..., description="漏听编号，如 M001")
    kind: Literal["missed"] = "missed"
    channel: str
    start_ms: int = Field(..., description="漏听（重叠）时段起点")
    end_ms: int = Field(..., description="漏听（重叠）时段终点")
    duration_ms: int
    affected_positions: list[str] = Field(
        ..., description="受影响岗位：该频道登记在册、本应接收舞监发话的全部岗位"
    )
    interrupters: list[InterrupterOut] = Field(..., description="抢话者及其重叠子段")


class AudibleSegmentOut(BaseModel):
    item_id: str
    kind: Literal["audible"] = "audible"
    channel: str
    start_ms: int
    end_ms: int
    duration_ms: int
    positions: list[str] = Field(..., description="该频道日志齐全的岗位")


class PendingItemOut(BaseModel):
    item_id: str = Field(..., description="待查编号，如 P001")
    kind: Literal["pending"] = "pending"
    channel: str
    start_ms: int
    end_ms: int
    duration_ms: int
    reason: str
    missing_positions: list[str] = Field(..., description="日志缺档的岗位")


class HandoverGroupOut(BaseModel):
    group_id: str
    position: str = Field(..., description="抢话岗位")
    team: str = Field(..., description="建议交办班组，如 音响班组")
    finding_ids: list[str]
    channels: list[str]
    overlap_ms: int = Field(..., description="该抢话岗位累计重叠毫秒")


class ReviewCounts(BaseModel):
    channels: int
    missed_segments: int
    missed_overlap_ms: int
    audible_segments: int
    audible_ms: int
    pending_segments: int
    pending_ms: int
    handover_groups: int


class ReviewAnalysisOut(BaseModel):
    """登记时由同一份档案保存的复盘结论。"""

    timeline_unit: str = "integer_ms"
    verdict: str = Field(..., description="中文总结论")
    counts: ReviewCounts
    missed: list[MissedFindingOut]
    audible: list[AudibleSegmentOut]
    pending: list[PendingItemOut]
    handover_groups: list[HandoverGroupOut]


class ArchiveOut(BaseModel):
    archive_id: int
    cue_id: int
    seq: int = Field(..., description="该提示下的登记序号：1 首次，2 起为补录")
    note: str | None
    created_at: datetime
    payload: list[ChannelRegistrationIn] = Field(..., description="登记留档原文（同一份已保存日志）")
    analysis: ReviewAnalysisOut = Field(..., description="登记时算定并保存的结论与依据")
    order_id: int | None = Field(None, description="凭本档案已开的交办单 id（一档案至多一单）")


class OrderCreate(BaseModel):
    """凭一份已保存档案开交办单。

    采用「先交办确定项并标明待查项」方式：档案含确定漏听即可开单，
    缺档待查项会在单中以 pending 明示；无确定漏听则拒绝开单。
    """

    archive_id: int = Field(..., ge=1, description="所依据的复盘登记档案 id")
    title: str | None = Field(None, max_length=200, description="交办单标题，缺省自动生成")
    assignee: str | None = Field(None, max_length=100, description="主送班组/负责人，可选")
    handover_note: str | None = Field(None, max_length=1000, description="交办备注，如排查要求")

    model_config = {
        "json_schema_extra": {
            "example": {
                "archive_id": 1,
                "assignee": "灯光班组、音响班组",
                "handover_note": "请各班核对当班按键记录与频道日志，48 小时内回填排查结论。",
            }
        }
    }


class OrderSummary(BaseModel):
    order_id: int
    order_no: str
    cue_id: int
    cue_title: str
    archive_id: int
    archive_seq: int
    status: str
    pending_marked: bool = Field(..., description="开单时是否含缺档待查项并已在单中标明")
    missed_count: int
    pending_count: int
    assignee: str | None
    title: str | None
    created_at: datetime


class OrderDetail(OrderSummary):
    handover_note: str | None
    conclusion: ReviewAnalysisOut = Field(..., description="开单时从依据档案复制的结论快照")
    pending: list[PendingItemOut] = Field(..., description="待查项（已在交办单中标明，不随确定项交办）")
    handover_groups: list[HandoverGroupOut] = Field(..., description="按抢话岗位分组的确定交办项")
    basis: ArchiveOut = Field(..., description="结论所依据的同一份已保存登记档案")
