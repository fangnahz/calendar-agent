import asyncio
import json
import sqlite3
from contextlib import asynccontextmanager, closing
from pathlib import Path
from typing import Literal
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, JSONResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field

from backend import journal, store
from backend.conversation import Conversations
from main import configured_model

FRONTEND = Path(__file__).parent / "frontend"


class SessionEdit(BaseModel):
    sessions: list[UUID] = Field(min_length=1)
    action: Literal["rename", "pin", "unpin", "delete"]
    title: str = Field(default="", max_length=100)


class Turn(BaseModel):
    session: UUID | None = None
    request: UUID | None = None
    message: str = Field(pattern=r"\S")


class Person(BaseModel):
    request: UUID
    id: int | None = Field(default=None, ge=0)
    name: str | None = None
    aliases: list[str] | None = None


class DeletePerson(BaseModel):
    request: UUID
    id: int = Field(gt=0)


class Memory(BaseModel):
    request: UUID
    person_id: int = Field(ge=0)
    memory_id: int | None = Field(default=None, gt=0)
    content: str = Field(max_length=500)


class Forget(BaseModel):
    request: UUID
    person_id: int = Field(ge=0)
    memory_id: int = Field(gt=0)


class DeleteItems(BaseModel):
    request: UUID
    ids: list[int] = Field(min_length=1)


class RestoreItems(BaseModel):
    request: UUID
    deletion: UUID


class Item(BaseModel):
    request: UUID
    title: str | None = None
    start: str | None = None
    end: str | None = None
    location: str | None = None
    attending: bool | None = None
    busy: bool | None = None
    person_ids: list[int] | None = None


def stream(frames, detailed=True):
    def events():
        for frame in frames:
            frame = frame.copy()
            if not detailed:
                frame.pop("meta", None)
            yield f"data: {json.dumps(frame, ensure_ascii=False)}\n\n"

    return StreamingResponse(events(), media_type="text/event-stream",
                             headers={"Cache-Control": "no-store", "X-Accel-Buffering": "no"})


def create_app(model=None):
    conversations = Conversations(model or configured_model())

    @asynccontextmanager
    async def lifespan(app):
        store.DB.parent.mkdir(exist_ok=True)
        # 独占运行锁由进程退出自动释放，避免把另一个服务的写入误判成已停止。
        with closing(sqlite3.connect(store.DB.with_name("service.lock"), timeout=0)) as owner:
            owner.execute("BEGIN EXCLUSIVE")
            journal.initialize()
            try:
                yield
            finally:
                with conversations.lock:
                    for attempt in conversations.active.values():
                        attempt.cancelled = True
                for attempt in list(conversations.active.values()):
                    if attempt.writing:
                        await asyncio.to_thread(attempt.done.wait)

    app = FastAPI(lifespan=lifespan)
    app.mount("/assets", StaticFiles(directory=FRONTEND), name="assets")

    @app.exception_handler(store.Invalid)
    async def invalid(_, error):
        return JSONResponse({"detail": str(error)}, status_code=422)

    @app.exception_handler(sqlite3.Error)
    @app.exception_handler(OSError)
    async def unavailable(_, error):
        return JSONResponse({"detail": "暂时无法访问本地存储。"}, status_code=503)

    @app.get("/")
    def index():
        return FileResponse(FRONTEND / "index.html")

    @app.get("/me")
    def me():
        with store.database() as db:
            return store.profile(db)

    @app.get("/people")
    def people():
        with store.database() as db:
            return store.people(db)

    @app.get("/items")
    def items(start: str, end: str):
        with store.database() as db:
            return store.schedule(db, start, end)

    def submit(key, action, **args):
        with journal.database() as db:
            fresh = journal.register(db, key, store.submission_payload(action, args), "writing")
        if not fresh:
            return journal.check(key)
        try:
            result = store.write(key, action, **args)
        except (store.Invalid, OSError, sqlite3.Error) as exc:
            reason = str(exc) if isinstance(exc, store.Invalid) else "保存失败，请检查本地存储。"
            with journal.database() as db:
                journal.phase(db, key, "failed", reason)
            return {"state": "absent", "reason": reason}
        with journal.database() as db:
            journal.phase(db, key, "done")
        return {"state": "saved", "result": result}

    @app.get("/people/{person_id}/memories")
    def memories(person_id: int):
        with store.database() as db:
            return store.memories(db, person_id)

    @app.post("/memories")
    def remember(memory: Memory):
        return submit(str(memory.request), "remember", **memory.model_dump(exclude={"request"}))

    @app.post("/memories/forget")
    def forget(memory: Forget):
        return submit(str(memory.request), "forget", **memory.model_dump(exclude={"request"}))

    @app.post("/people")
    def save_person(person: Person):
        return submit(str(person.request), "person", person_id=person.id, name=person.name, aliases=person.aliases)

    @app.post("/people/delete")
    def delete_person(person: DeletePerson):
        return submit(str(person.request), "delete_person", person_id=person.id)

    @app.get("/items/{item_id}")
    def get_item(item_id: int):
        with store.database() as db:
            return next(iter(store.schedule(db, item_id=item_id)), None)

    @app.post("/items")
    def create_item(item: Item):
        fields = item.model_dump(exclude={"request"}, exclude_none=True)
        return submit(str(item.request), "schedule", fields=fields)

    @app.post("/items/delete")
    def delete_items(batch: DeleteItems):
        return submit(str(batch.request), "delete_items", ids=sorted(set(batch.ids)))

    @app.post("/items/restore")
    def restore_items(batch: RestoreItems):
        return submit(str(batch.request), "restore_items", deletion=str(batch.deletion))

    @app.patch("/items/{item_id}")
    def save_item(item_id: int, item: Item):
        fields = item.model_dump(exclude={"request"}, exclude_none=True)
        if not fields:
            raise HTTPException(422, "没有变化")
        return submit(str(item.request), "schedule", item_id=item_id, fields=fields, keep_duration=False)

    @app.get("/requests/{key}")
    def check(key: UUID):
        return journal.check(str(key))

    @app.post("/requests/{key}/stop")
    def terminate(key: UUID):
        return journal.check(str(key), stop=True)

    @app.get("/sessions")
    def sessions():
        result = {}
        with journal.database() as db:
            for row in db.execute("""SELECT turn.*, info.title, info.pinned FROM turn
                    LEFT JOIN session_info info USING(session) WHERE NOT coalesce(info.deleted,0) ORDER BY id"""):
                turns = result.setdefault(row["session"], [])
                turn = journal.public(row)
                if not turns and (row["title"] or row["pinned"]):
                    turn.update(title=row["title"], pinned=bool(row["pinned"]))
                turns.append(turn)
        return result

    @app.patch("/sessions")
    def manage_sessions(edit: SessionEdit):
        ids = {str(key) for key in edit.sessions}
        if edit.action != "delete" and len(ids) != 1:
            raise HTTPException(422, "请选择一个会话")
        with conversations.lock, journal.database() as db:
            db.execute("BEGIN IMMEDIATE")
            for key in ids:
                rows = db.execute("SELECT phase FROM turn WHERE session=?", (key,)).fetchall()
                if not rows:
                    raise HTTPException(404, "会话不存在")
                db.execute("INSERT OR IGNORE INTO session_info(session) VALUES (?)", (key,))
                if edit.action == "delete":
                    if key in conversations.active or any(r[0] in ("running", "writing", "queued") for r in rows):
                        raise HTTPException(409, "请先完成或取消进行中的会话")
                    db.execute("UPDATE session_info SET deleted=1 WHERE session=?", (key,))
                elif edit.action == "rename":
                    title = store.clean(edit.title, "会话标题")
                    db.execute("UPDATE session_info SET title=? WHERE session=?", (title, key))
                else:
                    db.execute("UPDATE session_info SET pinned=? WHERE session=?", (edit.action == "pin", key))
        return {"ok": True}

    @app.get("/turns/{key}/events")
    def watch(key: int):
        return stream(conversations.watch(key))

    @app.get("/turns/{key}")
    async def wait_for_turn(key: int):
        with journal.database() as db:
            row = db.execute("SELECT * FROM turn WHERE id=?", (key,)).fetchone()
        if not row:
            raise HTTPException(404)
        with conversations.lock:
            running = conversations.active.get(row["session"])
        if running and running.key == row["request"]:
            await asyncio.to_thread(running.done.wait)
            with journal.database() as db:
                row = db.execute("SELECT * FROM turn WHERE id=?", (key,)).fetchone()
        return journal.public(row)

    @app.post("/chat")
    def chat(turn: Turn):
        frames = conversations.send(str(turn.session or turn.request or uuid4()), str(turn.request or uuid4()), turn.message)
        return stream(frames, detailed=bool(turn.request))

    @app.post("/sessions/{session}/pending")
    def pending(session: UUID, cancel: bool = False):
        frames = conversations.release(str(session), cancel)
        return stream(frames) if frames else {"cancelled": True}

    return app
