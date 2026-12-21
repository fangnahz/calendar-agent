import json
from pathlib import Path
from uuid import UUID

from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import MessagesState
from pydantic import BaseModel, Field

from main import PROMPT, build_agent, configured_model


class Turn(BaseModel):
    session: UUID | None = None
    message: str = Field(pattern=r"\S")


def event(**fields):
    return f"data: {json.dumps(fields, ensure_ascii=False)}\n\n"


def create_app(model=None):
    app = FastAPI()
    agent = build_agent(model or configured_model())
    sessions = {}

    @app.get("/")
    def index():
        return FileResponse(Path(__file__).parent / "frontend/index.html")

    def stream(turn: Turn):
        history = sessions.get(turn.session, [])
        user = HumanMessage(turn.message)
        state: MessagesState = {"messages": [SystemMessage(PROMPT), *history, user]}
        created = False
        try:
            for part in agent.stream(state, stream_mode=["custom", "updates"], version="v2"):
                if part["type"] == "custom" and part["data"] == "model_start":
                    yield event(step="正在请求模型")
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
                        yield event(step=f"list_people 返回 {len(json.loads(reply.text))} 人")
                elif reply.tool_calls:
                    yield event(step=f"正在调用 {reply.tool_calls[0]['name']}")
                else:
                    answer = reply.text.strip() or "模型未返回有效答复，请稍后再试。"
                    if turn.session:
                        sessions[turn.session] = [*history, user, AIMessage(content=answer)]
                    # 创建详情与确认共用一帧，避免断流时只收到其中一项。
                    if created:
                        yield event(step=f"create_person {answer}", answer=answer)
                    else:
                        yield event(answer=answer)
        except Exception:
            yield event(answer="模型请求失败，请稍后再试。")

    @app.post("/chat")
    def chat(turn: Turn):
        return StreamingResponse(stream(turn), media_type="text/event-stream")

    return app
