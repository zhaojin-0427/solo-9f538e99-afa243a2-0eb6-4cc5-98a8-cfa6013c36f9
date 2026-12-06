"""ORM 模型：提示、稿件、岗位稿、就绪回报与发令留档。"""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import (
    Boolean,
    DateTime,
    ForeignKey,
    Integer,
    JSON,
    String,
    UniqueConstraint,
)
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.database import Base


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


class Cue(Base):
    """一条舞台提示（cue）。其下各版稿件按 version 递增。"""

    __tablename__ = "cues"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    title: Mapped[str] = mapped_column(String(200), nullable=False)
    current_version: Mapped[int] = mapped_column(Integer, nullable=False, default=1)
    fired: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)

    drafts: Mapped[list["Draft"]] = relationship(
        back_populates="cue", cascade="all, delete-orphan"
    )
    firing: Mapped["FiringRecord | None"] = relationship(
        back_populates="cue", cascade="all, delete-orphan", uselist=False
    )


class Draft(Base):
    """提示的某一版稿件。岗位稿以 JSON 整体存于 positions。"""

    __tablename__ = "drafts"
    __table_args__ = (UniqueConstraint("cue_id", "version"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cue_id: Mapped[int] = mapped_column(ForeignKey("cues.id"), nullable=False)
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # [{"position": "音响", "command": "音乐起", "requires": ["灯光"]}, ...]
    positions: Mapped[list] = mapped_column(JSON, nullable=False, default=list)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)

    cue: Mapped[Cue] = relationship(back_populates="drafts")


class ReadyReport(Base):
    """岗位就绪状态。

    每个岗位在一条提示下至多一行：报就绪时登记其依据的稿件版本号。
    换版时由领域逻辑维护 ready_version；旧稿回报不会提升版本号。
    """

    __tablename__ = "ready_reports"
    __table_args__ = (UniqueConstraint("cue_id", "position"),)

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cue_id: Mapped[int] = mapped_column(ForeignKey("cues.id"), nullable=False)
    position: Mapped[str] = mapped_column(String(100), nullable=False)
    ready_version: Mapped[int] = mapped_column(Integer, nullable=False)
    reported_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class FiringRecord(Base):
    """发令留档：每条提示至多一条，快照当次口令与等待关系。"""

    __tablename__ = "firing_records"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cue_id: Mapped[int] = mapped_column(
        ForeignKey("cues.id"), unique=True, nullable=False
    )
    version: Mapped[int] = mapped_column(Integer, nullable=False)
    # 与当时稿件一致的岗位口令快照
    snapshot: Mapped[list] = mapped_column(JSON, nullable=False)
    fired_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)

    cue: Mapped[Cue] = relationship(back_populates="firing")


class IntercomArchive(Base):
    """对讲漏听复盘登记档案。

    一次登记（含首次登记与补录）生成一行，只增不改：
    payload 是各岗位频道 / 舞监发话时段 / 各岗按键时段 / 日志齐全标记的原始留档，
    analysis 是登记时由同一时间轴分析引擎算出并保存的结论。
    后续补录请新建一行（seq 递增），旧档案及其依据永远可查。
    """

    __tablename__ = "intercom_archives"
    __table_args__ = (
        UniqueConstraint("cue_id", "seq", name="uq_intercom_archive_cue_seq"),
    )

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    cue_id: Mapped[int] = mapped_column(ForeignKey("cues.id"), nullable=False, index=True)
    # 同一提示下的登记序号：1=首次登记，2=第一次补录……
    seq: Mapped[int] = mapped_column(Integer, nullable=False)
    note: Mapped[str | None] = mapped_column(String(500), nullable=True)
    # [{"channel": ..., "sm_windows": [...], "positions": [...]}]
    payload: Mapped[list] = mapped_column(JSON, nullable=False)
    # analyze_registration 的完整结果（漏听 / 可听 / 待查 / 交办分组）
    analysis: Mapped[dict] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)


class IntercomOrder(Base):
    """对讲漏听交办单：凭一份已保存的复盘档案开单。

    conclusion 是开单时从档案 analysis 复制的结论快照；
    archive_id 唯一，即一份登记档案至多开一张单，补录后凭新档案另开新单。
    实现的交办方式：档案同时含确定漏听与缺档待查时，照常开单，
    确定项进入 handover_groups 交办班组，待查项在单中明确标注。
    """

    __tablename__ = "intercom_orders"

    id: Mapped[int] = mapped_column(Integer, primary_key=True)
    order_no: Mapped[str] = mapped_column(String(40), unique=True, nullable=False)
    cue_id: Mapped[int] = mapped_column(ForeignKey("cues.id"), nullable=False, index=True)
    archive_id: Mapped[int] = mapped_column(
        ForeignKey("intercom_archives.id"), unique=True, nullable=False
    )
    title: Mapped[str | None] = mapped_column(String(200), nullable=True)
    # 主送班组 / 负责人（可选；明细按抢话岗位自动分组）
    assignee: Mapped[str | None] = mapped_column(String(100), nullable=True)
    handover_note: Mapped[str | None] = mapped_column(String(1000), nullable=True)
    # 开单时刻取自所依据档案的结论快照
    conclusion: Mapped[dict] = mapped_column(JSON, nullable=False)
    # 结论中是否仍含缺档待查项（开单时已在单中标明）
    pending_marked: Mapped[bool] = mapped_column(Boolean, nullable=False, default=False)
    status: Mapped[str] = mapped_column(String(20), nullable=False, default="issued")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=_utcnow)
