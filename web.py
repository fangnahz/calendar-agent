import json
from pathlib import Path

from fastapi import FastAPI
from fastapi.responses import FileResponse, StreamingResponse
from langchain_core.messages import HumanMessage, SystemMessage, ToolMessage
from langgraph.graph import MessagesState
from pydantic import BaseModel, Field

from main import QUERY_PROMPT, build_agent, configured_model, list_people


class Turn(BaseModel):
    message: str = Field(pattern=r"\S")


def event(**fields):
    return f"data: {json.dumps(fields, ensure_ascii=False)}\n\n"


def create_app(model=None):
    app = FastAPI()
    agent = build_agent(model or configured_model(), [list_people])

    @app.get("/")
    def index():
        return FileResponse(Path(__file__).parent / "frontend/index.html")

    def stream(message):
        prompt = QUERY_PROMPT + "网页只支持问候和查询，不支持创建人物。"
        state: MessagesState = {"messages": [SystemMessage(prompt), HumanMessage(message)]}
        try:
            for part in agent.stream(state, stream_mode=["custom", "updates"], version="v2"):
                if part["type"] == "custom" and part["data"] == "model_start":
                    yield event(step="正在请求模型")
                    continue
                if part["type"] != "updates":
                    continue
                reply = next(iter(part["data"].values()))["messages"][-1]
                if isinstance(reply, ToolMessage):
                    if reply.status == "success":
                        yield event(step=f"list_people 返回 {len(json.loads(reply.text))} 人")
                elif reply.tool_calls:
                    yield event(step="正在调用 list_people")
                else:
                    yield event(answer=reply.text.strip() or "模型未返回有效答复，请稍后再试。")
        except Exception:
            yield event(answer="模型请求失败，请稍后再试。")

    @app.post("/chat")
    def chat(turn: Turn):
        return StreamingResponse(stream(turn.message), media_type="text/event-stream")

    return app
