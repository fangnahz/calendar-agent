import json
import sqlite3
from contextlib import closing, contextmanager
from pathlib import Path
from queue import SimpleQueue
from threading import Event, Lock, Thread
from uuid import UUID, uuid4

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import MessagesState
from pydantic import BaseModel, Field

from main import DB, PROMPT, build_agent, configured_model, list_people


class Turn(BaseModel):
    session: UUID | None = None
    message: str = Field(pattern=r"\S")


def event(**fields):
    return f"data: {json.dumps(fields, ensure_ascii=False)}\n\n"


def create_app(model=None):
    app = FastAPI()
    agent = build_agent(model or configured_model())
    active = {}
    lock = Lock()

    @contextmanager
    def database():
        with closing(sqlite3.connect(DB.with_name("sessions.sqlite3"))) as db, db:
            db.row_factory = sqlite3.Row
            yield db

    DB.parent.mkdir(exist_ok=True)
    with database() as db:
        db.execute("""CREATE TABLE IF NOT EXISTS turn(
            id INTEGER PRIMARY KEY, session TEXT NOT NULL, message TEXT NOT NULL,
            answer TEXT, people TEXT, steps TEXT DEFAULT '[]')""")

    @app.get("/people")
    def people():
        try:
            return json.loads(list_people.invoke({}))
        except (OSError, sqlite3.Error):
            raise HTTPException(503, "无法读取名单") from None

    @app.get("/sessions")
    def sessions():
        result = {}
        with lock, database() as db:
            for row in db.execute("SELECT * FROM turn ORDER BY id"):
                result.setdefault(row["session"], []).append({
                    **public_turn(row), "running": not row["answer"] and row["id"] in active,
                })
        return result

    def public_turn(row):
        return {"id": row["id"], "message": row["message"], "answer": row["answer"],
                "steps": json.loads(row["steps"])}

    @app.get("/turns/{key}")
    def wait_for_turn(key: int):
        with lock:
            done = active.get(key)
        if done:
            done.wait()
        with database() as db:
            row = db.execute("SELECT * FROM turn WHERE id=?", (key,)).fetchone()
            if not row:
                raise HTTPException(404)
            return public_turn(row)

    @app.get("/")
    def index():
        return FileResponse(Path(__file__).parent / "frontend/index.html")

    @app.post("/chat")
    def chat(turn: Turn):
        session = str(turn.session or uuid4())
        frames = SimpleQueue()
        done = Event()

        def run():
            try:
                for frame in stream(turn, session, key):
                    frames.put(frame)
            finally:
                with lock:
                    del active[key]
                    done.set()
                frames.put(None)

        with lock, database() as db:
            last = db.execute("SELECT max(id) FROM turn WHERE session=?", (session,)).fetchone()[0]
            if last in active:
                raise HTTPException(409, "会话正在执行")
            key = db.execute("INSERT INTO turn(session,message) VALUES (?,?)",
                             (session, turn.message)).lastrowid
            db.commit()
            active[key] = done
            Thread(target=run).start()
        return StreamingResponse(iter(frames.get, None), media_type="text/event-stream")

    def stream(turn, session, key):
        history = []
        with database() as db:
            for row in db.execute("SELECT * FROM turn WHERE session=? ORDER BY id", (session,)):
                if row["answer"]:
                    answer = row["answer"]
                    if row["people"]:
                        answer += "\n当时的名单（仅用于指代，现状须重新查询）：" + row["people"]
                    history.extend([HumanMessage(row["message"]), AIMessage(answer)])
        snapshot = None
        steps = []

        def record(**fields):
            if "step" in fields:
                steps.append(fields["step"])
            try:
                with database() as db:
                    db.execute("UPDATE turn SET steps=?, people=?, answer=? WHERE id=?",
                               (json.dumps(steps, ensure_ascii=False), snapshot, fields.get("answer"), key))
            except (OSError, sqlite3.Error):
                fields["warning"] = "历史保存失败，请保留本页结果。"
            return event(**fields)

        user = HumanMessage(turn.message)
        state: MessagesState = {"messages": [SystemMessage(PROMPT), *history, user]}
        created = False
        try:
            for part in agent.stream(state, stream_mode=["custom", "updates"], version="v2"):
                if part["type"] == "custom" and part["data"] == "model_start":
                    yield record(step="正在请求模型")
                    continue
                if part["type"] != "updates":
                    continue
                reply = next(iter(part["data"].values()))["messages"][-1]
                if isinstance(reply, ToolMessage):
                    if reply.status == "error":
                        continue
                    if reply.name == "create_person":
                        created = True
                    else:
                        snapshot = reply.text
                        yield record(step=f"list_people 返回 {len(json.loads(reply.text))} 人")
                elif reply.tool_calls:
                    yield record(step=f"正在调用 {reply.tool_calls[0]['name']}")
                else:
                    answer = reply.text.strip() or "模型未返回有效答复，请稍后再试。"
                    # 创建详情与确认共用一帧，避免断流时只收到其中一项。
                    if created:
                        yield record(step=f"create_person {answer}", answer=answer)
                    else:
                        yield record(answer=answer)
        except Exception:
            yield record(answer="模型请求失败，请稍后再试。")

    return app
