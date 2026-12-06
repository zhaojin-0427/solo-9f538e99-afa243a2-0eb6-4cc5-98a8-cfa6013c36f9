"""FastAPI 应用入口。"""
from __future__ import annotations

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse

from app import services
from app.database import init_db
from app.routes import router
from app.review_routes import router as review_router


@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    yield


openapi_tags = [
    {"name": "提示与稿件", "description": "建提示、稿件改版、循环等待检测与现行稿查询"},
    {"name": "就绪回报", "description": "岗位凭稿号报就绪、前置门槛与等待视图"},
    {"name": "发令留档", "description": "全员就绪后凭稿号发令，每提示一次并快照留档"},
    {
        "name": "对讲漏听复盘",
        "description": (
            "选已发提示登记频道/舞监发话/岗位按键/日志齐全（整数毫秒同一时间轴）；"
            "重叠即确定漏听并列出受影响岗位、时段、抢话者；余段日志齐全判可听、缺档列待查；"
            "凭已保存档案开交办单（确定项先交办、待查项标明），补录后可另开新单，旧单与依据可查。"
        ),
    },
    {"name": "系统", "description": "健康检查"},
]


app = FastAPI(
    title="舞监发令与对讲漏听复盘服务",
    version="1.1.0",
    description=(
        "剧场合排舞监服务：\n\n"
        "**发令主线**：每条提示列出各岗位口令与须先就绪的前置岗位，"
        "岗位凭稿号报就绪、前置齐备才受理；未发令可改稿，改版后受影响岗位须重报；"
        "有循环等待直接退回；现行稿全员就绪才发令，每条提示只发一次并留档。\n\n"
        "**对讲漏听复盘**：对已发提示登记各岗位频道、舞监各频道发话时段、"
        "各岗按键时段与日志齐全标记（全为同一时间轴整数毫秒）；"
        "舞监发话与同频道岗位按键重叠部分算确定漏听（受影响岗位/时段/抢话者），"
        "其余时段频道日志齐全才算可听、缺档列待查；可凭档案开交办单把串话交班组排查，"
        "支持补录后另开新单且旧单依据可查。\n\n"
        "数据持久化于 SQLite（命名卷挂载 /data），可在本页 /docs 按 README 流程直接演示。"
    ),
    lifespan=lifespan,
    openapi_tags=openapi_tags,
)


@app.exception_handler(services.DomainError)
async def domain_error_handler(request: Request, exc: services.DomainError) -> JSONResponse:
    return JSONResponse(status_code=exc.status_code, content={"detail": exc.message})


@app.get("/health", tags=["系统"], summary="健康检查")
def health() -> dict:
    return {"status": "ok"}


app.include_router(router)
app.include_router(review_router)
