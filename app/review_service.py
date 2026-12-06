"""对讲漏听复盘的持久化与交办规则。

与发令服务共用同一个 SQLite 库（app.database 的引擎 / 会话）。
核心约束：
- 复盘只能选**已发令留档**的提示，登记岗位必须在当次发令快照中；
- 每份登记档案只增不改，分析结论在登记时算定并随档案保存；
- 开单只读取该档案已保存的 analysis（结论）与 payload（依据原文），
  并把结论复制进交办单快照；一份档案至多开一张单；
- 交办方式（二选一已实现其一）：档案同时有确定漏听与缺档待查时，
  照常开单——确定漏听按抢话岗位分组交办班组，待查项在单中明示标注；
  补录后另建档案、另开新单，旧单及其依据不受影响、仍可查。
"""
from __future__ import annotations

import copy
from datetime import datetime, timezone

from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.intercom import analyze_registration
from app.models import Cue, FiringRecord, IntercomArchive, IntercomOrder
from app.schemas import ArchiveCreate, OrderCreate
from app.services import DomainError, get_cue


def _firing_snapshot_names(session: Session, cue: Cue) -> list[str]:
    """已发提示的留档岗位名；未发令则拒绝复盘。"""
    record = session.scalar(
        select(FiringRecord).where(FiringRecord.cue_id == cue.id)
    )
    if record is None:
        raise DomainError(
            f"提示 {cue.id}《{cue.title}》尚未发令留档；对讲复盘只能选择已发提示",
            409,
        )
    return [item["position"] for item in record.snapshot]


def register_archive(session: Session, cue: Cue, body: ArchiveCreate) -> IntercomArchive:
    """登记一份复盘档案（首次 / 补录均新建一行），并保存分析结论。"""
    snapshot_names = _firing_snapshot_names(session, cue)
    payload_channels = body.model_dump()["channels"]

    seen_channels: set[str] = set()
    for channel in payload_channels:
        channel_name = channel["channel"].strip()
        if channel_name in seen_channels:
            raise DomainError(
                f"频道 {channel_name} 在同一份登记中重复出现，请将其时段与岗位合并到同一频道"
            )
        seen_channels.add(channel_name)

        seen_positions: set[str] = set()
        for pos in channel["positions"]:
            position_name = pos["position"].strip()
            if position_name not in snapshot_names:
                raise DomainError(
                    f"岗位 {position_name} 不在已发提示《{cue.title}》的留档岗位中"
                    f"（留档岗位：{'、'.join(snapshot_names)}）",
                    400,
                )
            if position_name in seen_positions:
                raise DomainError(
                    f"岗位 {position_name} 在频道 {channel_name} 下重复登记，请合并其按键时段"
                )
            seen_positions.add(position_name)

    # 结论与依据在同一刻由同一份登记数据算出并保存
    analysis = analyze_registration(payload_channels)

    max_seq = session.scalar(
        select(func.coalesce(func.max(IntercomArchive.seq), 0)).where(
            IntercomArchive.cue_id == cue.id
        )
    )
    archive = IntercomArchive(
        cue_id=cue.id,
        seq=int(max_seq) + 1,
        note=body.note.strip() if body.note else None,
        payload=payload_channels,
        analysis=analysis,
    )
    session.add(archive)
    session.flush()
    return archive


def list_archives(session: Session, cue: Cue) -> list[IntercomArchive]:
    return list(
        session.scalars(
            select(IntercomArchive)
            .where(IntercomArchive.cue_id == cue.id)
            .order_by(IntercomArchive.seq, IntercomArchive.id)
        ).all()
    )


def get_archive(session: Session, archive_id: int) -> IntercomArchive:
    archive = session.get(IntercomArchive, archive_id)
    if archive is None:
        raise DomainError(f"复盘登记档案 {archive_id} 不存在", 404)
    return archive


def _order_for_archive(session: Session, archive_id: int) -> IntercomOrder | None:
    return session.scalar(
        select(IntercomOrder).where(IntercomOrder.archive_id == archive_id)
    )


def archive_to_dict(session: Session, archive: IntercomArchive) -> dict:
    order = _order_for_archive(session, archive.id)
    return {
        "archive_id": archive.id,
        "cue_id": archive.cue_id,
        "seq": archive.seq,
        "note": archive.note,
        "created_at": archive.created_at,
        "payload": archive.payload,
        "analysis": archive.analysis,
        "order_id": order.id if order is not None else None,
    }


def create_order(session: Session, body: OrderCreate) -> IntercomOrder:
    """凭已保存档案开交办单（实现：确定项先交办 + 待查项标明）。"""
    archive = get_archive(session, body.archive_id)
    analysis = archive.analysis or {}
    missed = analysis.get("missed") or []
    pending = analysis.get("pending") or []

    if not missed:
        if pending:
            raise DomainError(
                "该档案只有缺档待查项、没有确定漏听项，不能开交办单；"
                "请补录日志后新建登记档案（新序号）再开单",
                409,
            )
        raise DomainError("该档案未发现漏听（无串话重叠），无需开具排查交办单", 409)

    existing = _order_for_archive(session, archive.id)
    if existing is not None:
        raise DomainError(
            f"该登记档案（第 {archive.seq} 次登记）已开过交办单 {existing.order_no}；"
            "补录后请新建登记档案，再凭新档案另开一单",
            409,
        )

    cue = session.get(Cue, archive.cue_id)
    if cue is None:  # 理论不可达
        raise DomainError("档案关联的提示缺失，数据异常", 500)

    title = body.title.strip() if body.title and body.title.strip() else None
    if title is None:
        title = f"《{cue.title}》对讲漏听排查交办（第{archive.seq}次登记）"

    now = datetime.now(timezone.utc)
    order = IntercomOrder(
        order_no=f"JD{now.strftime('%Y%m%d')}-A{archive.id:04d}",
        cue_id=cue.id,
        archive_id=archive.id,
        title=title,
        assignee=body.assignee.strip() if body.assignee and body.assignee.strip() else None,
        handover_note=body.handover_note.strip()
        if body.handover_note and body.handover_note.strip()
        else None,
        # 结论快照：开单后即使有新补录档案，本单结论不变
        conclusion=copy.deepcopy(analysis),
        pending_marked=bool(pending),
        status="issued",
    )
    session.add(order)
    session.flush()
    return order


def list_orders(session: Session, cue_id: int | None = None) -> list[IntercomOrder]:
    stmt = select(IntercomOrder).order_by(IntercomOrder.id)
    if cue_id is not None:
        get_cue(session, cue_id)  # 不存在则 404
        stmt = stmt.where(IntercomOrder.cue_id == cue_id)
    return list(session.scalars(stmt).all())


def get_order(session: Session, order_id: int) -> IntercomOrder:
    order = session.get(IntercomOrder, order_id)
    if order is None:
        raise DomainError(f"交办单 {order_id} 不存在", 404)
    return order


def order_to_summary_dict(session: Session, order: IntercomOrder) -> dict:
    cue = session.get(Cue, order.cue_id)
    archive = session.get(IntercomArchive, order.archive_id)
    conclusion = order.conclusion or {}
    return {
        "order_id": order.id,
        "order_no": order.order_no,
        "cue_id": order.cue_id,
        "cue_title": cue.title if cue is not None else None,
        "archive_id": order.archive_id,
        "archive_seq": archive.seq if archive is not None else None,
        "status": order.status,
        "pending_marked": order.pending_marked,
        "missed_count": len(conclusion.get("missed") or []),
        "pending_count": len(conclusion.get("pending") or []),
        "assignee": order.assignee,
        "title": order.title,
        "created_at": order.created_at,
    }


def order_to_detail_dict(session: Session, order: IntercomOrder) -> dict:
    summary = order_to_summary_dict(session, order)
    conclusion = order.conclusion or {}
    archive = session.get(IntercomArchive, order.archive_id)
    return {
        **summary,
        "handover_note": order.handover_note,
        "conclusion": conclusion,
        "pending": conclusion.get("pending") or [],
        "handover_groups": conclusion.get("handover_groups") or [],
        # 依据：同一份已保存的登记档案（原文 + 当时结论）
        "basis": archive_to_dict(session, archive) if archive is not None else None,
    }
