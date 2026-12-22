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


def test_finish_deferred_meetings_after_early_stop(run):
    calls = [call("save_schedule", title=title, start=f"2026-09-05T{hour}:00")
             for title, hour in [("跑步", "08"), ("午饭", "12"), ("读书", "14")]]
    batch = AIMessage(content="", tool_calls=[c.tool_calls[0] for c in calls])
    done = AIMessage(content="核对完毕")
    answer = run("明天八点跑步、十二点午饭、十四点读书", batch, done, calls[1], calls[2], done)
    assert [item["title"] for item in search_schedule.invoke({})] == ["跑步", "午饭", "读书"]
    assert answer.count("已创建") == 3


def test_distinct_people_with_identical_names(run):
    answer = run("两个不同的人都叫张三，都创建",
                 call("create_people", names=["张三", "张三"], allow_duplicates=True),
                 AIMessage(content="核对完毕"))
    assert json.loads(list_people.invoke({})) == [{"id": 1, "name": "张三"}, {"id": 2, "name": "张三"}]
    assert "已创建 2 位人物" in answer


def test_same_name_top_up_and_repeated_batch(run):
    batch = call("create_people", names=["张三", "张三"], allow_duplicates=True)
    twice = AIMessage(content="", tool_calls=batch.tool_calls * 2)
    run("创建两个不同的张三", call("create_person", name="张三"), twice, AIMessage(content="核对完毕"))
    assert len(json.loads(list_people.invoke({}))) == 2


def test_keep_question_after_receipt(run):
    answer = run("创建甲和乙，再安排他们开会", call("create_people", names=["甲", "乙"]),
                 AIMessage(content="已创建甲和乙。请问会议安排在哪天几点？"))
    assert answer.endswith("请问会议安排在哪天几点？")
    assert answer.count("已创建") == 1
    assert not search_schedule.invoke({})


def test_do_not_repeat_unverified_claim_before_question(run):
    reply = AIMessage(content="已创建甲。已删除明天所有日程，请问还有什么事？")
    answer = run("创建甲", call("create_person", name="甲"), reply)
    assert "已删除" not in answer


def test_keep_candidates_with_question(run):
    answer = run("创建甲，再约王强", call("create_person", name="甲"),
                 AIMessage(content="已创建甲。王强有两位：\nID 2 老王\nID 3 技术王\n请问要约哪位？"))
    assert "ID 2 老王" in answer and "ID 3 技术王" in answer and answer.endswith("请问要约哪位？")


def test_preserve_search_result_after_delete(run):
    from backend.tools import save_schedule
    for title in ["晨会", "评审"]:
        save_schedule.invoke(dict(title=title, start="2026-09-05T09:00"))
    reply = AIMessage(content="已删除晨会。目前还剩 1 场评审。")
    answer = run("取消晨会，查一下还剩什么", call("search_schedule"), call("delete_schedule", item_id=1),
                 call("search_schedule"), reply, reply)
    assert answer.count("已删除") == 1 and answer.endswith("目前还剩 1 场评审。")
    assert [i["title"] for i in search_schedule.invoke({})] == ["评审"]


def test_create_with_aliases_across_chats(run):
    run("创建王知远，别名老王", call("create_person", name="王知远", aliases=["老王"]),
        AIMessage(content=""))
    run("创建林知夏（小夏）和陈屿",
        call("create_people", names=["林知夏", "陈屿"], aliases=[["小夏"], []]),
        AIMessage(content=""))
    assert json.loads(list_people.invoke({})) == [
        {"id": 1, "name": "王知远", "aliases": ["老王"]},
        {"id": 2, "name": "林知夏", "aliases": ["小夏"]},
        {"id": 3, "name": "陈屿"},
    ]
    run("和老王、小夏开会", call("save_schedule", title="开会", start="2027-01-01T12:00",
                               names=["老王", "小夏"]), AIMessage(content=""))
    assert [p["id"] for p in search_schedule.invoke({})[0]["people"]] == [1, 2]


def test_update_person_keeps_identity_and_other_aliases(run):
    run("创建王知远，叫老王、王工", call("create_person", name="王知远", aliases=["老王", "王工"]),
        AIMessage(content="核对完毕"))
    run("和王工开会", call("save_schedule", title="开会", start="2027-01-01T12:00", names=["王工"]),
        AIMessage(content="核对完毕"))
    answer = run("王知远改名王远，老王改叫小王", call("list_people"),
                 call("update_person", person_id=1, name="王远", add_aliases=["小王"], remove_aliases=["老王"]),
                 AIMessage(content="核对完毕"))
    assert "已修改王远（ID 1）" in answer and "王工、小王" in answer
    assert json.loads(list_people.invoke({})) == [{"id": 1, "name": "王远", "aliases": ["王工", "小王"]}]
    assert search_schedule.invoke({})[0]["people"][0]["name"] == "王远"
    run("补个别名阿远", call("list_people"), call("update_person", person_id=1, add_aliases=["阿远"]),
        AIMessage(content="核对完毕"))
    assert json.loads(list_people.invoke({}))[0]["aliases"] == ["王工", "小王", "阿远"]


def test_aliases_follow_duplicate_names_and_validate_before_writing(run):
    run("创建两位王明", call("create_people", names=["王明", "王明"], aliases=[["大王"]]))
    assert json.loads(list_people.invoke({})) == []
    run("创建大王和小王，都叫王明", call("create_people", names=["王明", "王明"],
                                   aliases=[["大王"], ["小王"]], allow_duplicates=True),
        AIMessage(content="核对完毕"))
    assert [p["aliases"] for p in json.loads(list_people.invoke({}))] == [["大王"], ["小王"]]


def test_unverified_person_update_is_blocked(run):
    run("创建甲", call("create_person", name="甲"), AIMessage(content="核对完毕"))
    update = call("update_person", person_id=1, name="乙")
    assert "还没有核实目标人物" in run("改名", update, update)
    assert json.loads(list_people.invoke({})) == [{"id": 1, "name": "甲"}]


def test_sql_analysis_requires_real_candidate_before_change(run):
    run("创建日程", call("save_schedule", title="评审", start="2027-01-01T12:00"), AIMessage(content="核对完毕"))
    blocked = run("删掉第一场", call("query_database", sql="SELECT 1 AS id"),
                  call("delete_schedule", item_id=1), call("delete_schedule", item_id=1))
    assert "核实" in blocked and len(search_schedule.invoke({})) == 1
    answer = run("第一场推迟一小时", call("query_database", sql="SELECT missing FROM events"),
                 call("query_database", sql="SELECT id FROM events ORDER BY start_at LIMIT 1"),
                 call("search_schedule", item_id=1), call("save_schedule", item_id=1, start="2027-01-01T13:00"),
                 AIMessage(content="核对完毕"))
    assert "已修改" in answer and search_schedule.invoke({})[0]["end"] == "2027-01-01T14:00"


def test_memory_requires_fresh_recall_and_confirms_real_writes(run):
    write = call("remember", person_id=0, content="偏好下午")
    assert "核实" in run("记住偏好", write, write)
    assert "已记住" in run("记住偏好", call("recall_memory", person_id=0), write, AIMessage(content="核对完毕"))
    assert "偏好下午" in system_message().text
    assert "已更正" in run("改为上午", call("recall_memory", person_id=0),
                         call("remember", person_id=0, content="偏好上午", replaces_id=1), AIMessage(content="核对完毕"))
    assert "已遗忘" in run("忘掉偏好", call("recall_memory", person_id=0),
                         call("forget", person_id=0, memory_id=2), AIMessage(content="核对完毕"))
    assert "偏好上午" not in system_message().text


def test_contact_memory_needs_identity_and_does_not_echo_forgotten_text(run):
    run("创建甲", call("create_person", name="甲"), AIMessage(content="核对完毕"))
    write = call("remember", person_id=1, content="偏好下午开会")
    assert "核实" in run("甲偏好下午开会", call("recall_memory", person_id=1), write, write)
    assert "已记住" in run("甲偏好下午开会", call("list_people"), call("recall_memory", person_id=1),
                         write, AIMessage(content="核对完毕"))
    answer = run("忘掉甲的偏好", call("list_people"), call("recall_memory", person_id=1),
                 call("forget", person_id=1, memory_id=1), AIMessage(content="核对完毕。已忘掉偏好下午开会。"))
    assert "已遗忘" in answer and "下午" not in answer
