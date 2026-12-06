"""HTTP 路由：对讲漏听复盘登记与交办单。"""
from __future__ import annotations

from fastapi import APIRouter, Depends, Query
from sqlalchemy.orm import Session

from app import review_service, services
from app.database import get_session
from app.schemas import (
    ArchiveCreate,
    ArchiveOut,
    OrderCreate,
    OrderDetail,
    OrderSummary,
)

router = APIRouter(prefix="/api", tags=["对讲漏听复盘"])


@router.post(
    "/cues/{cue_id}/intercom/archives",
    response_model=ArchiveOut,
    status_code=201,
    summary="登记一份对讲复盘档案（首次/补录）",
)
def register_archive(
    cue_id: int,
    body: ArchiveCreate,
    session: Session = Depends(get_session),
) -> ArchiveOut:
    """选一条**已发令**提示，登记各岗位频道、舞监各频道发话时段、
    各岗按键时段与日志齐全标记（全部整数毫秒、同一时间轴）。

    服务端立即计算漏听 / 可听 / 待查并把结论随档案保存；每次提交都是
    一份不可变新档案（补录生成新序号），旧档案不被改写。
    """
    cue = services.get_cue(session, cue_id)
    archive = review_service.register_archive(session, cue, body)
    return ArchiveOut(**review_service.archive_to_dict(session, archive))


@router.get(
    "/cues/{cue_id}/intercom/archives",
    response_model=list[ArchiveOut],
    summary="查某提示的全部复盘登记档案（按登记序号）",
)
def list_archives(cue_id: int, session: Session = Depends(get_session)) -> list[ArchiveOut]:
    """返回首次登记与历次补录档案，含各自保存的分析结论与已开单号。"""
    cue = services.get_cue(session, cue_id)
    archives = review_service.list_archives(session, cue)
    return [ArchiveOut(**review_service.archive_to_dict(session, a)) for a in archives]


@router.get(
    "/cues/{cue_id}/intercom/archives/latest",
    response_model=ArchiveOut,
    summary="查某提示最新一份复盘档案（补录后即最新）",
)
def latest_archive(cue_id: int, session: Session = Depends(get_session)) -> ArchiveOut:
    cue = services.get_cue(session, cue_id)
    archives = review_service.list_archives(session, cue)
    if not archives:
        raise services.DomainError(f"提示 {cue_id} 还没有对讲复盘登记档案", 404)
    return ArchiveOut(**review_service.archive_to_dict(session, archives[-1]))


@router.get(
    "/intercom/archives/{archive_id}",
    response_model=ArchiveOut,
    summary="查单份复盘登记档案及其结论依据",
)
def get_archive(archive_id: int, session: Session = Depends(get_session)) -> ArchiveOut:
    """取档案原文 payload 与登记时保存的 analysis（开单依据）。"""
    archive = review_service.get_archive(session, archive_id)
    return ArchiveOut(**review_service.archive_to_dict(session, archive))


@router.post(
    "/intercom/orders",
    response_model=OrderDetail,
    status_code=201,
    summary="凭已保存档案开漏听排查交办单",
)
def create_order(
    body: OrderCreate, session: Session = Depends(get_session)
) -> OrderDetail:
    """开单采用「确定项先交办、待查项标明」方式：

    - 档案中至少有一段确定漏听才可开单（否则 409）；
    - 若同时存在缺档待查，单内 ``pending`` 明确列出待查项，
      ``conclusion.handover_groups`` 只含按抢话岗位分组的确定项；
    - 结论快照与依据原文均取自 ``archive_id`` 指向的同一份已保存档案；
    - 一份档案至多开一张单；补录后请用新档案另开。
    """
    order = review_service.create_order(session, body)
    return OrderDetail(**review_service.order_to_detail_dict(session, order))


@router.get(
    "/intercom/orders",
    response_model=list[OrderSummary],
    summary="查交办单列表（可按提示过滤）",
)
def list_orders(
    cue_id: int | None = Query(None, description="只看某条提示的交办单"),
    session: Session = Depends(get_session),
) -> list[OrderSummary]:
    orders = review_service.list_orders(session, cue_id)
    return [OrderSummary(**review_service.order_to_summary_dict(session, o)) for o in orders]


@router.get(
    "/intercom/orders/{order_id}",
    response_model=OrderDetail,
    summary="查交办单详情（结论快照 + 待查标注 + 依据档案）",
)
def get_order(order_id: int, session: Session = Depends(get_session)) -> OrderDetail:
    """旧单及其依据永久可查：返回开单时的结论快照与当时档案原文。"""
    order = review_service.get_order(session, order_id)
    return OrderDetail(**review_service.order_to_detail_dict(session, order))
