import asyncio
import json
import socket
import sqlite3
from contextlib import closing, contextmanager
from threading import Event, Thread
from unittest.mock import Mock
from uuid import uuid4

import httpx
import pytest
import uvicorn
from langchain_core.messages import AIMessage

from web import create_app


@pytest.fixture
def server(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    model = Mock()
    with running_client(model) as client:
        yield client, model.bind_tools.return_value.invoke


@contextmanager
def running_client(model):
    with serve(create_app(model)) as url, httpx.Client(base_url=url) as client:
        yield client


@contextmanager
def serve(app):
    with socket.create_server(("127.0.0.1", 0)) as sock:
        runner = uvicorn.Server(uvicorn.Config(app, log_level="error"))
        thread = Thread(target=runner.run, args=([sock],))
        thread.start()
        try:
            yield f"http://127.0.0.1:{sock.getsockname()[1]}"
        finally:
            runner.should_exit = True
            thread.join()


def test_greeting_streams_before_reply(server):
    client, invoke = server
    release = Event()

    def slow_reply(messages):
        assert release.wait(5)
        return AIMessage(content="你好！", response_metadata={"private": "secret"})

    invoke.side_effect = slow_reply
    with client.stream("POST", "/chat", json={"message": "你好"}) as response:
        assert response.headers["content-type"].startswith("text/event-stream")
        lines = response.iter_lines()
        try:
            assert next(lines) == 'data: {"step": "正在请求模型"}'
            assert next(lines) == ""
        finally:
            release.set()
        assert list(lines) == ['data: {"answer": "你好！"}', ""]


def query():
    return AIMessage(content="内部内容", tool_calls=[
        {"name": "list_people", "args": {}, "id": "private"}
    ])


def events(client, message="有哪些人？", session=None):
    body = {"message": message, "session": session or str(uuid4())}
    response = client.post("/chat", json=body)
    response.raise_for_status()
    return [json.loads(line.removeprefix("data: ")) for line in response.text.splitlines() if line]


@pytest.mark.parametrize("names", [[], ["小林", "小林"]])
def test_list_people(server, names):
    from main import create_person

    client, invoke = server
    for name in names:
        create_person.invoke({"name": name})

    def reply(messages):
        if messages[-1].type == "human":
            return query()
        rows = json.loads(messages[-1].text)
        return AIMessage(content="、".join(row["name"] for row in rows) or "暂无人物")

    invoke.side_effect = reply
    assert events(client) == [
        {"step": "正在请求模型"},
        {"step": "正在调用 list_people"},
        {"step": f"list_people 返回 {len(names)} 人"},
        {"step": "正在请求模型"},
        {"answer": "、".join(names) or "暂无人物"},
    ]


def test_failures_do_not_leak_details(server, tmp_path):
    client, invoke = server
    invoke.side_effect = RuntimeError("secret")
    assert events(client) == [{"step": "正在请求模型"}, {"answer": "模型请求失败，请稍后再试。"}]

    (tmp_path / "data/calendar.sqlite3").mkdir()
    invoke.side_effect = [query()]
    assert events(client) == [
        {"step": "正在请求模型"},
        {"step": "正在调用 list_people"},
        {"answer": "无法读取名单"},
    ]


def test_unknown_tool_is_rejected(server):
    client, invoke = server
    invoke.side_effect = [AIMessage(content="", tool_calls=[
        {"name": "delete_person", "args": {"name": "小林"}, "id": "write"}
    ])]
    assert events(client) == [
        {"step": "正在请求模型"},
        {"answer": "不支持该操作。"},
    ]


def test_empty_model_reply_shows_failure(server):
    client, invoke = server
    invoke.return_value = AIMessage(content="  ", response_metadata={"finish_reason": "length"})
    assert events(client)[-1] == {"answer": "模型未返回有效答复，请稍后再试。"}


def create(*names):
    return AIMessage(content="内部内容", tool_calls=[
        {"name": "create_person", "args": {"name": name}, "id": f"private-{i}"}
        for i, name in enumerate(names)
    ])


def test_clarify_and_create_once(server, tmp_path):
    client, invoke = server
    session = str(uuid4())
    other = str(uuid4())
    question = "请问要创建的人物姓名是什么？"

    def reply(messages):
        if messages[-1].type == "tool" and messages[-1].name == "create_person":
            return AIMessage(content="核对完毕")
        if messages[-1].type == "tool":
            return AIMessage(content=json.loads(messages[-1].text)[0]["name"])
        if messages[-1].text == "名单":
            return query()
        if messages[-1].text == "你好":
            assert len(messages) == 2
            return AIMessage(content="你好！")
        if messages[-1].text == "创建一个人":
            return AIMessage(content=question)
        assert [m.text for m in messages[1:]] == ["创建一个人", question, "小林"]
        return create("小林", "小林")

    invoke.side_effect = reply
    assert events(client, "创建一个人", session)[-1] == {"answer": question}
    assert events(client, "你好", other)[-1] == {"answer": "你好！"}
    database = tmp_path / "data/calendar.sqlite3"
    assert not database.exists()
    assert events(client, "小林", session) == [
        {"step": "正在请求模型"},
        {"step": "正在调用 create_person"},
        {"step": "create_person 已创建小林（ID 1）"},
        {"step": "正在请求模型"},
        {"answer": "已创建小林（ID 1）"},
    ]
    with closing(sqlite3.connect(database)) as db:
        assert db.execute("SELECT id, name FROM person ORDER BY id").fetchall() == [(0, ""), (1, "小林")]
    assert events(client, "名单", other)[-1] == {"answer": "小林"}


def test_invalid_batch_and_write_failure(server, tmp_path):
    client, invoke = server
    invoke.side_effect = [create("甲", "  "), create("小林")]
    assert events(client, "创建甲和乙") == [
        {"step": "正在请求模型"},
        {"answer": "请问要创建的人物姓名是什么？"},
    ]
    assert not (tmp_path / "data/calendar.sqlite3").exists()
    (tmp_path / "data/calendar.sqlite3").mkdir()
    assert events(client, "创建小林") == [
        {"step": "正在请求模型"},
        {"step": "正在调用 create_person"},
        {"answer": "未能创建"},
    ]


@pytest.mark.parametrize("confirmed", [False, True])
def test_disconnect_after_commit(tmp_path, monkeypatch, confirmed):
    browser_api = pytest.importorskip("playwright.sync_api")
    monkeypatch.chdir(tmp_path)
    model = Mock()
    model.bind_tools.return_value.invoke.side_effect = [
        AIMessage(content="你好！"), create("小林"), AIMessage(content="核对完毕"), query(), AIMessage(content="共 1 人，小林")
    ]
    app = create_app(model)

    cut = Event()

    async def interrupt(scope, receive, send):
        async def cut_confirmation(message):
            if scope.get("path") == "/chat" and b'"answer"' in message.get("body", b"") and "已创建".encode() in message["body"]:
                # 在提交后、首个包含创建结果的事件送达前或送达后截断响应。
                if confirmed:
                    await send(message)
                assert await asyncio.to_thread(cut.wait, 10)
                raise ConnectionResetError("private diagnostic")
            await send(message)

        await app(scope, receive, cut_confirmation)

    with serve(interrupt) as url, browser_api.sync_playwright() as playwright:
        browser = playwright.chromium.launch()
        page = browser.new_page()
        requests = []

        def record(request):
            if request.method == "POST":
                requests.append(request.post_data_json["message"])

        page.on("request", record)
        page.goto(url)

        def submit(message):
            page.get_by_label("消息", exact=True).fill(message)
            page.get_by_label("消息", exact=True).press("Enter")
            if message == "创建小林":
                visible = "已创建小林（ID 1）" if confirmed else "正在思考…"
                browser_api.expect(page.get_by_text(visible, exact=True).first).to_be_visible()
                cut.set()
            browser_api.expect(page.get_by_role("button", name="发送")).to_be_enabled()

        submit("你好")
        browser_api.expect(page.locator("article > p")).to_have_text("你好！")
        with page.expect_event("requestfailed", predicate=lambda r: r.url == f"{url}/chat", timeout=5000):
            submit("创建小林")
        notice = "已创建小林（ID 1）"
        browser_api.expect(page.locator("article > p").last).to_have_text(notice)
        if not confirmed:
            browser_api.expect(page.locator("main")).to_contain_text("答复未收全")
        assert page.locator("article > p").all_text_contents() == ["你好！", notice]
        submit("有哪些人？")
        browser_api.expect(page.locator("article > p").last).to_have_text("共 1 人，小林")
        assert requests == ["你好", "创建小林", "有哪些人？"]
        assert page.locator("article > p").all_text_contents() == ["你好！", notice, "共 1 人，小林"]
        details = page.locator("main details").last.text_content()
        assert "list_people 返回 1 人" in details
        assert notice not in details and "create_person" not in details
        assert "private" not in page.locator("main").text_content()
        with closing(sqlite3.connect("data/calendar.sqlite3")) as db:
            assert db.execute("SELECT name FROM person ORDER BY id").fetchall() == [("",), ("小林",)]
        browser.close()


def test_resume_after_restart(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    from main import create_person

    for _ in range(2):
        create_person.invoke({"name": "老王"})
    model = Mock()
    invoke = model.bind_tools.return_value.invoke
    invoke.side_effect = [AIMessage(content="叫什么？"), create("小林"), AIMessage(content="核对完毕"), AIMessage(content="ID 3")]
    session = str(uuid4())
    with running_client(model) as client:
        events(client, "创建一个人", session)
    with running_client(model) as client:
        assert client.get("/sessions").json()[session][0]["answer"] == "叫什么？"
        assert events(client, "小林", session)[-1]["answer"] == "已创建小林（ID 3）"
        assert [m.text for m in invoke.call_args_list[-2].args[0][1:]] == ["创建一个人", "叫什么？", "小林"]
    with running_client(model) as client:
        assert client.get("/people").json() == [
            {"id": 1, "name": "老王"}, {"id": 2, "name": "老王"}, {"id": 3, "name": "小林"}
        ]
        events(client, "刚创建的是谁？", session)
        assert invoke.call_args.args[0][-2].text == "已创建小林（ID 3）"
        assert invoke.call_count == 4


def test_disconnect_during_model_does_not_stop_creation(server):
    client, invoke = server
    session = str(uuid4())
    release = Event()

    def delayed(messages):
        if messages[-1].type == "tool" and messages[-1].name == "create_person":
            return AIMessage(content="核对完毕")
        if messages[-1].text == "你好":
            return AIMessage(content="你好！")
        assert release.wait(8)
        return create("阿林")

    invoke.side_effect = delayed
    try:
        with client.stream("POST", "/chat", json={"session": session, "message": "创建阿林"}) as response:
            assert "正在请求模型" in next(response.iter_lines())
        pending = client.get("/sessions").json()[session][0]
        assert pending["message"] == "创建阿林" and pending["answer"] is None
        assert events(client, "你好")[-1]["answer"] == "你好！"
    finally:
        release.set()
    finished = client.get(f"/turns/{pending['id']}").json()
    assert finished["answer"] == "已创建阿林（ID 1）"
    assert client.get("/people").json() == [{"name": "阿林", "id": 1}]


def test_workspace(server):
    api = pytest.importorskip("playwright.sync_api")
    from main import create_person

    client, invoke = server
    create_person.invoke({"name": "老王"})
    release = Event()

    def reply(messages):
        if messages[-1].type == "tool" and messages[-1].name == "create_person":
            return AIMessage(content="核对完毕")
        texts = [m.text for m in messages[1:]]
        if texts == ["创建一个人"]:
            assert release.wait(15)
            return AIMessage(content="请补姓名")
        if texts == ["小林"]:
            return AIMessage(content="你好，小林")
        assert texts == ["创建一个人", "请补姓名", "小林"]
        return create("小林")

    invoke.side_effect = reply
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.set_default_timeout(4000)
        page.goto(str(client.base_url))
        box = page.get_by_label("消息", exact=True)

        def send(text):
            box.fill(text)
            box.press("Enter")

        try:
            page.locator("#peopleTab").click()
            page.locator(".personLink").filter(has_text="老王").click()
            send("创建一个人")
            api.expect(page.locator("main summary").filter(has_text="正在思考")).to_be_visible()
            box.fill("甲草稿")
            page.get_by_role("button", name="新聊天").click()
            api.expect(box).to_have_value("")
            send("小林")
            api.expect(page.get_by_text("你好，小林")).to_be_visible()
            box.fill("乙草稿")
        finally:
            release.set()
        first = page.locator("nav button").filter(has_text="创建一个人")
        api.expect(first).to_contain_text("已完成")
        api.expect(box).to_have_value("乙草稿")
        api.expect(page.get_by_text("你好，小林")).to_be_visible()
        first.click()
        api.expect(box).to_have_value("甲草稿")
        api.expect(page.locator("#people [aria-pressed=true]")).to_contain_text("老王")
        send("小林")
        api.expect(page.get_by_text("已创建小林（ID 2）", exact=True)).to_be_visible()
        api.expect(page.locator("aside")).to_contain_text("小林")
        page.reload()
        page.locator("nav button").filter(has_text="小林").click()
        api.expect(box).to_have_value("")
        api.expect(page.get_by_text("你好，小林")).to_be_visible()
        browser.close()


def test_query_references_survive_restart(tmp_path, monkeypatch):
    from main import create_person

    monkeypatch.chdir(tmp_path)
    create_person.invoke({"name": "甲"})
    create_person.invoke({"name": "乙"})
    model = Mock()
    invoke = model.bind_tools.return_value.invoke
    invoke.side_effect = [query(), AIMessage(content="甲、乙"), AIMessage(content="ID 2")]
    session = str(uuid4())
    with running_client(model) as client:
        events(client, "名单", session)
    with running_client(model) as client:
        events(client, "刚才第二位的 ID？", session)
        context = [m.text for m in invoke.call_args.args[0][1:-1]]
        assert any('"id": 2' in text and "乙" in text for text in context)
        assert client.get("/sessions").json()[session][0]["answer"] == "甲、乙"


def test_refresh_while_running(server):
    api = pytest.importorskip("playwright.sync_api")
    client, invoke = server
    release = Event()

    def delayed(messages):
        if messages[-1].type == "tool" and messages[-1].name == "create_person":
            return AIMessage(content="核对完毕")
        assert release.wait(12)
        return create("小林")

    invoke.side_effect = delayed
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page()
        page.goto(str(client.base_url))
        try:
            page.get_by_label("消息", exact=True).fill("创建小林")
            page.get_by_role("button", name="发送").click()
            api.expect(page.locator("main summary")).to_contain_text("正在思考")
            page.reload()
            api.expect(page.locator(".user")).to_have_text("创建小林")
            api.expect(page.get_by_role("button", name="发送")).to_be_enabled()
        finally:
            release.set()
        api.expect(page.locator("article > p")).to_have_text("已创建小林（ID 1）")
        page.close()
        page = browser.new_page()
        page.goto(str(client.base_url))
        api.expect(page.locator("article > p")).to_have_text("已创建小林（ID 1）")
        assert invoke.call_count == 2
        browser.close()


def test_second_tab_can_supplement_running_attempt(server):
    api = pytest.importorskip("playwright.sync_api")
    client, invoke = server
    invoke.return_value = AIMessage(content="你好！")
    events(client, "你好")
    release = Event()

    def delayed(messages):
        if messages[-1].text == "请稍等":
            assert release.wait(12)
            return create("迟到")
        assert messages[-1].text == "请稍等\n补充内容"
        return AIMessage(content="收到")

    invoke.side_effect = delayed
    with api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        first, second = browser.new_page(), browser.new_page()
        for page in (first, second):
            page.goto(str(client.base_url))
            api.expect(page.locator("article > p")).to_have_text("你好！")
        try:
            first.get_by_label("消息", exact=True).fill("请稍等")
            first.get_by_role("button", name="发送").click()
            api.expect(first.locator("main summary").last).to_contain_text("正在思考")
            second.get_by_label("消息", exact=True).fill("补充内容")
            second.get_by_role("button", name="发送").click()
            api.expect(second.locator("article > p").last).to_have_text("收到")
            api.expect(first.locator("main summary").last).to_contain_text("已中断")
        finally:
            release.set()
        browser.close()


def test_creation_confirmation_survives_history_write_failure(server, tmp_path):
    client, invoke = server

    def unavailable(messages):
        if messages[-1].type == "tool" and messages[-1].name == "create_person":
            return AIMessage(content="核对完毕")
        history = tmp_path / "data/sessions.sqlite3"
        # 原子替换，避免记录进度的线程在移走文件后抢先创建空库。
        broken = tmp_path / "broken"
        broken.write_bytes(b"not a SQLite database")
        broken.replace(history)
        return create("小林")

    invoke.side_effect = unavailable
    result = events(client, "创建小林")
    assert result[-1]["answer"] == "已创建小林（ID 1）"
    assert "历史保存失败" in result[-1]["warning"]
    assert client.get("/people").json() == [{"id": 1, "name": "小林"}]


@pytest.mark.parametrize("parallel", [True, False])
def test_create_people_in_one_request(server, parallel):
    client, invoke = server
    names = "奥巴马，拜登，特朗普，普京，泽连斯基".split("，")
    invoke.side_effect = [create(*names, names[0]) if parallel else AIMessage(content="", tool_calls=[
        {"name": "create_people", "args": {"names": names}, "id": "batch"}
    ]), AIMessage(content="核对完毕")]
    body = {"session": str(uuid4()), "request": str(uuid4()), "message": "创建" + "，".join(names)}
    response = client.post("/chat", json=body)
    response.raise_for_status()
    answer = json.loads(response.text.splitlines()[-2].removeprefix("data: "))["answer"]
    expected = [{"id": i, "name": n} for i, n in enumerate(names, 1)]
    for person in expected:
        assert f"{person['name']}（ID {person['id']}）" in answer
    client.post("/chat", json=body).raise_for_status()
    assert client.get("/people").json() == expected
    assert invoke.call_count == 2


def test_calendar_batch_atomic_undo(server):
    client, invoke = server

    def save(path, **fields):
        return client.post(path, json={"request": str(uuid4()), **fields}).json()

    save("/people", name="小陈")
    items = [save("/items", title=title, start="2026-12-22T23:30", person_ids=[1])["result"]["item"]
             for title in ["评审", "讨论"]]
    assert save("/items/delete", ids=[1, 99])["state"] == "absent"
    deletion = str(uuid4())
    body = {"request": deletion, "ids": [1, 2]}
    for _ in range(2):
        assert client.post("/items/delete", json=body).json()["result"]["deleted"] == items
    assert client.get("/items?start=2026-12-23&end=2026-12-24").json() == []
    assert save("/items/restore", deletion=deletion)["result"]["restored"] == items
    assert save("/items/delete", ids=[1, 2])["state"] == "saved"
    assert save("/items/restore", deletion=deletion)["state"] == "absent"
    assert not invoke.called


def test_delete_person_preserves_items_and_skips_deleted_members_on_restore(server):
    from backend import store

    client, _ = server
    store.write(None, "people", names=["张三", "小张", "李四"])
    store.write(None, "schedule", fields=dict(title="例会", start="2028-03-01T09:00", person_ids=[2, 3]))
    deletion = str(uuid4())
    store.write(deletion, "delete_items", ids=[1])
    store.write(None, "merge", first=1, second=2)
    store.write(None, "schedule", fields=dict(title="午餐", start="2028-03-01T12:00", person_ids=[1, 3]))

    def delete(key):
        return client.post("/people/delete", json={"request": str(uuid4()), "id": key}).json()

    assert delete(2)["state"] == "absent"
    request = {"request": str(uuid4()), "id": 1}
    saved = client.post("/people/delete", json=request).json()
    assert saved["state"] == "saved"
    assert client.post("/people/delete", json=request).json()["result"] == saved["result"]
    assert delete(1)["state"] == "absent"
    assert client.post("/people", json={**request, "request": str(uuid4()), "name": "张"}).json()["state"] == "absent"
    assert client.get("/people").json() == [{"id": 3, "name": "李四"}]
    store.write(None, "restore_items", deletion=deletion)
    for key in (1, 2):
        assert client.get(f"/items/{key}").json()["people"] == [{"id": 3, "name": "李四"}]
    delete(3)
    assert store.write(None, "person", name="新人")["person"]["id"] == 4


def test_availability_trace(server):
    client, invoke = server
    invoke.side_effect = [AIMessage(content="", tool_calls=[{
        "name": "availability", "id": "free",
        "args": {"start": "2026-09-05T09:00", "end": "2026-09-05T12:00"},
    }]), AIMessage(content="整个上午都有空。")]
    frames = events(client, "明早九点到十二点有空吗？")
    assert {"step": "空闲 1 段 · 忙碌 0 分钟"} in frames
    assert frames[-1]["answer"] == "整个上午都有空。"


def test_memory_form_idempotency_and_stale_edit(server):
    client, _ = server
    body = {"request": str(uuid4()), "person_id": 0, "content": "午间休息"}
    result = client.post("/memories", json=body).json()
    assert result["state"] == "saved"
    assert client.post("/memories", json=body).json() == result
    assert client.post("/memories", json={**body, "content": "变更"}).status_code == 409
    assert client.get("/requests/"+body["request"]).json() == result
    assert client.get("/people/0/memories").json()[0]["content"] == "午间休息"
    change = {**body, "request": str(uuid4()), "content": "午间散步", "memory_id": 1}
    assert client.post("/memories", json=change).json()["state"] == "saved"
    assert client.post("/memories", json={**change, "request": str(uuid4())}).json()["state"] == "absent"
    assert client.post("/memories/forget", json={"request": str(uuid4()), "person_id": 0,
                                                "memory_id": 2}).json()["state"] == "saved"
    assert client.get("/people/0/memories").json() == []
    with closing(sqlite3.connect("data/sessions.sqlite3")) as db:
        assert all("午间" not in r[0] for r in db.execute("SELECT payload FROM submission"))
