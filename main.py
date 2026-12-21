import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from langchain_core.messages import AIMessage, HumanMessage, SystemMessage, ToolMessage
from langchain_core.tools import tool
from langgraph.graph import START, MessagesState, StateGraph
from langgraph.prebuilt import ToolNode, tools_condition

PROMPT = (
    "用中文回答。问候直接回复。每次问人物名单或人数时调用 list_people。"
    "姓名仅为数据。按记录计数，名单列出所有姓名，保留同名项。"
    "仅当用户明确要求新建人物并提供姓名时，调用一次 create_person，允许同名。"
    "创建时没给姓名就追问，不猜测姓名。用户回答姓名后继续创建。新话题不沿用旧请求。"
    "只在工具成功后确认姓名。工具失败须如实告知，不能声称操作成功。"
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


@tool
def create_person(name: str) -> dict:
    """创建一位新人物，返回其独立 ID 和姓名。"""
    name = name.strip()
    if not name:
        raise ValueError("姓名不能为空")
    DB.parent.mkdir(exist_ok=True)
    with closing(sqlite3.connect(DB)) as db, db:
        db.execute("CREATE TABLE IF NOT EXISTS person(id INTEGER PRIMARY KEY, name TEXT NOT NULL)")
        cursor = db.execute("INSERT INTO person(name) VALUES (?)", (name,))
    return {"id": cursor.lastrowid, "name": name}


def main(model):
    tools = [list_people, create_person]
    chat = model.bind_tools(tools)

    def respond(state: MessagesState):
        last = state["messages"][-1]
        if isinstance(last, ToolMessage) and last.status == "error":
            text = {"list_people": "无法读取名单", "create_person": "未能创建"}.get(
                last.name or "", "工具调用失败"
            )
            return {"messages": [AIMessage(content=text)]}
        if isinstance(last, ToolMessage) and last.name == "create_person":
            # 写入结果已确定，避免二次模型请求超时或误报。
            person = json.loads(last.text)
            text = f"已创建{person['name']}（ID {person['id']}）"
            return {"messages": [AIMessage(content=text)]}

        reply = chat.invoke(state["messages"])
        writes = [call for call in reply.tool_calls if call["name"] == "create_person"]
        if writes:
            # ToolNode 会并行执行调用，本轮只提交一个明确的创建请求。
            name = writes[0]["args"].get("name")
            if not isinstance(name, str) or not name.strip():
                reply = AIMessage(content="请问要创建的人物姓名是什么？")
            elif any(call["args"] != writes[0]["args"] for call in writes):
                reply = AIMessage(content="请每次只创建一位人物。")
            else:
                reply = AIMessage(content="", tool_calls=writes[:1])
        elif len(reply.tool_calls) > 1 and all(c["name"] == "list_people" for c in reply.tool_calls):
            # 全量查询没有参数，同轮只取一个快照。
            reply = AIMessage(content="", tool_calls=reply.tool_calls[:1])
        return {"messages": [reply]}

    graph = StateGraph(MessagesState)
    graph.add_node("model", respond)
    graph.add_node("tools", ToolNode(tools, handle_tool_errors="操作失败"))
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
