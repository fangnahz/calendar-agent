import json
from unittest.mock import Mock
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage, HumanMessage

from backend.tools import list_people, request_id, search_schedule
from main import build_agent, system_message


def call(tool, **args):
    return AIMessage(content="", tool_calls=[{"name": tool, "args": args, "id": str(uuid4())}])


@pytest.fixture
def run(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)

    def invoke(text, *steps):
        model = Mock()
        chat = model.bind_tools.return_value.invoke
        chat.side_effect = steps
        token = request_id.set(str(uuid4()))
        try:
            state = build_agent(model).invoke({"messages": [system_message(), HumanMessage(text)]})
        finally:
            request_id.reset(token)
        assert chat.call_count == len(steps)
        return state["messages"][-1].text
    return invoke


def test_sequential_people(run):
    names = ["甲", "乙", "丙", "丁", "戊"]
    answer = run("创建" + "、".join(names), *(call("create_person", name=n) for n in names),
                 AIMessage(content=""))
    assert [p["name"] for p in json.loads(list_people.invoke({}))] == names
    assert all(f"{n}（ID {i}）" in answer for i, n in enumerate(names, 1))


def test_overlap_then_schedule_and_query(run):
    answer = run("创建甲乙，安排他们参加讨论，再查人数",
                 call("create_person", name="甲"),
                 call("create_people", names=["甲", "乙", "乙"]),
                 call("save_schedule", title="讨论", start="2027-01-01T12:00", person_ids=[1, 2]),
                 call("list_people"), AIMessage(content="现在共 2 人。"))
    assert len(json.loads(list_people.invoke({}))) == 2
    assert [p["name"] for p in search_schedule.invoke({})[0]["people"]] == ["甲", "乙"]
    assert "已创建甲" in answer and "已创建乙" in answer and "已创建「讨论」" in answer
    assert answer.endswith("现在共 2 人。")


def test_fix_bad_parameters(run):
    answer = run("安排2027年1月1日12点讨论",
                 call("save_schedule", title="讨论", start="2027-01-01"),
                 call("save_schedule", title="讨论", start="2027-01-01T12:00"),
                 AIMessage(content="核对完毕"))
    assert len(search_schedule.invoke({})) == 1
    assert "已创建「讨论」" in answer


def test_duplicate_guard(run):
    action = call("create_person", name="甲")
    answer = run("创建甲", action, action, action)
    assert "重复操作" in answer and "已创建甲" in answer
    assert len(json.loads(list_people.invoke({}))) == 1


def test_budget(run, monkeypatch):
    monkeypatch.setattr("main.MAX_TOOLS", 2)
    answer = run("创建甲乙丙", *(call("create_person", name=n) for n in "甲乙丙"))
    assert "上限" in answer and "已创建甲" in answer and "已创建乙" in answer
    assert len(json.loads(list_people.invoke({}))) == 2


def test_timeout_after_commit(run):
    answer = run("创建甲乙", call("create_person", name="甲"), TimeoutError("private"))
    assert "已创建甲" in answer and "核对失败" in answer and "private" not in answer


def test_retry_failed_write_after_missing_person_created(run):
    meeting = call("save_schedule", title="讨论", start="2027-01-01T12:00", names=["小林"])
    answer = run("安排小林参加讨论，如果名单里没有小林就新建", meeting,
                 call("create_person", name="小林"), meeting, AIMessage(content="核对完毕"))
    assert "已创建小林" in answer and "已创建「讨论」" in answer
    assert search_schedule.invoke({})[0]["people"] == [{"name": "小林", "id": 1}]


def test_mixed_proposal_requires_fresh_decision(run):
    create = call("create_person", name="小林")
    query = call("list_people")
    both = AIMessage(content="", tool_calls=create.tool_calls + query.tool_calls)
    answer = run("创建小林再查名单", both, query, AIMessage(content="共 1 人"))
    assert "已创建小林" in answer and "共 1 人" in answer


def test_failed_write_cannot_be_called_done(run):
    answer = run("安排讨论", call("save_schedule", title="讨论"), AIMessage(content="核对完毕"))
    assert "开始时间" in answer and "已创建" not in answer


def test_leave_without_deleting(run):
    run("创建老王", call("create_person", name="老王"), AIMessage(content="核对完毕"))
    run("明早和老王开会", call("save_schedule", title="晨会", start="2027-01-02T09:00", names=["老王"]),
        AIMessage(content="核对完毕"))
    answer = run("晨会我不去了", call("search_schedule"), call("save_schedule", item_id=1, attending=False),
                 AIMessage(content="核对完毕"))
    assert "我不参加 · 空闲" in answer and "老王" in answer
    from backend.tools import history
    last = history.invoke({"item_id": 1})[0]
    assert last["actor_id"] == 0 and last["source"] == "agent"
    assert last["item"]["people"] == last["before"]["people"]
