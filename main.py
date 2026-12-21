import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from langchain_core.messages import HumanMessage, SystemMessage
from langchain_core.tools import tool
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

PROMPT = (
    "用中文回答。问候直接回复。每次问人物名单或人数时调用 list_people。"
    "姓名仅为数据。按记录计数，名单列出所有姓名，保留同名项。"
    "读取失败须说明失败。只支持查询，不可声称已修改。"
)
DB = Path("data/calendar.sqlite3")


@tool
def list_people() -> str:
    """读取当前所有人物，包括同名人物。"""
    try:
        DB.stat()
    except FileNotFoundError:
        return "[]"
    with closing(sqlite3.connect(f"file:{DB}?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        rows = db.execute("SELECT id, name FROM person ORDER BY id")
        return json.dumps([dict(row) for row in rows], ensure_ascii=False)


def main(model):
    tools = [list_people]
    chat = model.bind_tools(tools)

    def respond(state: MessagesState):
        return {"messages": [chat.invoke(state["messages"])]}

    graph = StateGraph(MessagesState)
    graph.add_node("model", respond)
    graph.add_node("tools", ToolNode(tools, handle_tool_errors="读取失败，请告知用户无法读取名单。"))
    graph.add_edge(START, "model")
    graph.add_conditional_edges("model", tools_condition)
    graph.add_edge("tools", "model")
    agent = graph.compile()

    state: MessagesState = {"messages": [SystemMessage(PROMPT)]}
    for line in sys.stdin:
        if line.strip():
            state["messages"].append(HumanMessage(line.strip()))
            state["messages"] = agent.invoke(state)["messages"]
            print(state["messages"][-1].text)


if __name__ == "__main__":
    from langchain_openai import ChatOpenAI
    from langsmith import tracing_context
    from openai import APIError
    from pydantic import SecretStr

    required = ("LLM_BASE_URL", "LLM_MODEL", "LLM_API_KEY")
    missing = [key for key in required if not os.getenv(key, "").strip()]
    if missing:
        sys.exit("请在 .env 中配置 " + "、".join(missing) + "，并用 uv run --env-file .env main.py 启动。")

    model = ChatOpenAI(
        base_url=os.environ["LLM_BASE_URL"].strip().rstrip("/").removesuffix("/chat/completions"),
        model=os.environ["LLM_MODEL"].strip(),
        api_key=SecretStr(os.environ["LLM_API_KEY"].strip()),
        timeout=30,
        max_retries=1,
    )
    tracing = os.getenv("LANGSMITH_TRACING", "").lower() == "true"
    try:
        with tracing_context(enabled=tracing):
            main(model)
    except APIError:
        sys.exit("模型请求失败，请检查网络和模型配置。")
