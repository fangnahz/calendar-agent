import json
from datetime import date, timedelta
from threading import Event
from unittest.mock import Mock
from uuid import uuid4

import pytest
from langchain_core.messages import AIMessage

from backend.tools import create_person, save_schedule
from test_web import create, query, running_client

api = pytest.importorskip("playwright.sync_api")
expect = api.expect


@pytest.fixture
def desktop(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    model = Mock()
    errors = []
    with running_client(model) as client, api.sync_playwright() as pw:
        browser = pw.chromium.launch()
        context = browser.new_context(viewport={"width": 1440, "height": 900}, locale="zh-CN")
        context.set_default_timeout(5000)
        page = context.new_page()
        page.on("pageerror", lambda error: errors.append(str(error)))
        yield client, page, model.bind_tools.return_value.invoke
        browser.close()
        assert not errors


def open_people(page, client):
    page.goto(str(client.base_url))
    page.locator("#peopleTab").click()
    expect(page.locator("#peopleInfo")).to_be_empty()


def send(page, text):
    box = page.get_by_label("消息", exact=True)
    box.fill(text)
    expect(page.get_by_role("button", name="发送")).to_be_enabled()
    box.press("Enter")


def test_two_wangs_draft_and_background_update(desktop):
    client, page, invoke = desktop
    open_people(page, client)
    invoke.side_effect = [create("老王"), query(), AIMessage(content="ID 1 王明，ID 2 老王")]
    send(page, "创建老王")
    expect(page.locator("#people button")).to_have_count(1)
    page.locator("#add").click()
    field = page.locator("#person [name=name]")
    field.fill(" 老王 ")
    page.locator("#savePerson").click()
    rows = page.locator("#people button")
    expect(rows).to_have_count(2)
    expect(rows.last).to_have_attribute("aria-pressed", "true")
    rows.first.click()
    field.fill("王明")
    page.locator("#new").click()
    expect(field).to_have_value("王明")
    rows.first.click()
    expect(field).to_have_value("王明")
    rows.last.click()
    page.get_by_role("button", name="继续编辑").click()
    expect(field).to_have_value("王明")
    page.locator("#sessions button").first.click()
    page.locator("#savePerson").click()
    expect(rows.first).to_contain_text("王明")
    send(page, "刚创建的人现在叫什么？")
    expect(page.locator("article > p").last).to_have_text("ID 1 王明，ID 2 老王")
    assert json.loads(invoke.call_args.args[0][-1].text) == [{"id": 1, "name": "王明"}, {"id": 2, "name": "老王"}]
    expect(page.locator("article > p").first).to_have_text("已创建老王（ID 1）")
    assert invoke.call_count == 3
    second = page.context.new_page()
    open_people(second, client)
    second.locator("#people button").first.click()
    second.locator("#person [name=name]").fill("王总")
    second.locator("#savePerson").click()
    expect(second.locator("#people button").first).to_contain_text("王总")
    field.fill("王小明")
    field.press("ArrowLeft")
    page.evaluate("document.querySelector('#refresh').click()")
    expect(rows.first).to_contain_text("王总")
    expect(field).to_be_focused()
    assert field.evaluate("el=>el.selectionStart") == 2
    expect(field).to_have_value("王小明")
    page.locator("#cancel").click()
    expect(field).to_have_value("王总")
    page.reload()
    page.locator("#peopleTab").click()
    expect(rows.first).to_contain_text("王总")
    expect(rows.last).to_contain_text("老王")


def test_continuous_input_graph(desktop):
    client, page, invoke = desktop
    stop = Event()
    page.emulate_media(reduced_motion="reduce")
    page.goto(str(client.base_url))

    def slow(messages):
        if messages[-1].text == "创建一个人物\n叫张三\n不对，叫张小三":
            return create("张小三")
        stop.wait(10)
        return create("张三")

    invoke.side_effect = slow
    try:
        for i, text in enumerate(["创建一个人物", "叫张三", "不对，叫张小三"]):
            send(page, text)
            expect(page.locator("main summary svg")).to_have_count(i+1)
            if not i:
                assert page.locator(".pulse").evaluate("el=>getComputedStyle(el).animationName") == "none"
        expect(page.locator("article > p")).to_have_text("已创建张小三（ID 1）")
        expect(page.locator(".user")).to_have_count(3)
        expect(page.locator("main summary").filter(has_text="已中断")).to_have_count(2)
        expect(page.locator("main summary").last).to_contain_text("模型 1 / 工具 1")
        expect(page.get_by_text("合并 3 条输入")).to_be_visible()
        expect(page.locator(".pulse")).to_have_count(0)
    finally:
        stop.set()
    page.reload()
    expect(page.locator("article > p")).to_have_count(1)
    assert client.get("/people").json() == [{"id": 1, "name": "张小三"}]


def call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "call"}])


def test_week_preview_focus_and_history(desktop):
    client, page, invoke = desktop
    date_key = str(date.today())
    create_person.invoke({"name": "王明"})
    save_schedule.invoke(dict(title="评审", start=date_key+"T15:00", person_ids=[1]))
    save_schedule.invoke(dict(title="面试", start=date_key+"T16:30"))
    save_schedule.invoke(dict(title="培训", start=date_key+"T16:45"))
    invoke.side_effect = [
        call("preview_schedule", item_id=1, start=date_key+"T16:00"), AIMessage(content="重叠半小时"),
        call("preview_schedule", item_id=1, start=date_key+"T15:30"), AIMessage(content="不冲突"),
        call("search_schedule", item_id=1), call("save_schedule", item_id=1, start=date_key+"T15:30"),
    ]
    page.goto(str(client.base_url))
    expect(page.locator("#grid .col")).to_have_count(7)
    expect(page.locator(".tick")).to_have_count(24)
    expect(page.locator(".col .stripe")).to_have_count(1)
    page.locator("#monthTitle").click()
    expect(page.locator("#days")).to_be_hidden()
    send(page, "评审如果改到四点？")
    expect(page.locator(".chart")).to_contain_text("重叠 30 分钟")
    page.locator(".event").filter(has_text="面试").click()
    send(page, "那三点半呢？")
    expect(page.locator(".chart")).to_have_count(2)
    expect(page.locator(".event").filter(has_text="评审")).to_contain_text("15:00")
    before = page.locator(".chart").all_text_contents()
    send(page, "确定推迟半小时")
    expect(page.locator(".event").filter(has_text="评审")).to_contain_text("15:30")
    expect(page.locator("#editor [name=title]")).to_have_value("面试")
    assert not any("面试" in m.text for m in invoke.call_args.args[0] if m.type == "human")
    page.locator("#editor [name=title]").fill("产品面试")
    page.locator("#saveItem").click()
    expect(page.locator("#itemInfo")).to_contain_text("已保存")
    page.reload()
    expect(page.locator(".event").filter(has_text="产品面试")).to_be_visible()
    expect(page.locator(".chart")).to_have_count(2)
    assert page.locator(".chart").all_text_contents() == before
    assert len(client.get("/items", params={"start": date_key, "end": str(date.today()+timedelta(days=1))}).json()) == 3
    page.locator("#theme").click()
    page.locator("#collapse").click()
    assert page.locator("aside").bounding_box()["width"] == 720
    page.reload()
    expect(page.locator("body")).to_have_class("light collapsed")
    page.locator("#reset").click()
    handle = page.locator("#rightSplit").bounding_box()
    page.mouse.move(handle["x"]+4, 40)
    page.mouse.down()
    page.mouse.move(handle["x"]-110, 40)
    page.mouse.up()
    assert page.locator("aside").bounding_box()["width"] > 800
    page.reload()
    assert page.locator("aside").bounding_box()["width"] > 800
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")


def test_lost_form_response_and_reopen(desktop):
    client, page, invoke = desktop
    open_people(page, client)
    writes = []

    def lose_response(route):
        if route.request.method == "POST":
            writes.append(route.request.post_data_json)
            assert route.fetch().ok
            route.abort()
        else:
            route.continue_()

    page.route("**/people", lose_response)
    page.route("**/requests/*", lambda route: route.abort())
    page.locator("#add").click()
    name = page.locator("#person [name=name]")
    name.fill("新人物")
    page.locator("#savePerson").click()
    expect(page.locator("#pending")).to_contain_text("结果未知")
    expect(name).to_have_attribute("readonly", "")
    for selector in ["#add", "#cancel", "#savePerson"]:
        expect(page.locator(selector)).to_be_disabled()
    page.reload()
    page.locator("#peopleTab").click()
    expect(page.locator("#pending")).to_contain_text("新人物")
    expect(page.locator("#add")).to_be_disabled()
    page.unroute("**/requests/*")
    page.get_by_role("button", name="核对结果").click()
    expect(page.locator("#pending")).to_contain_text("已核实保存成功")
    expect(page.locator("#people button")).to_have_count(1)
    page.locator("#people button").first.click()
    name.fill("新姓名")
    page.locator("#savePerson").click()
    expect(page.locator("#personInfo")).to_contain_text("已保存")
    assert len(writes) == 2 and writes[0]["request"] != writes[1]["request"]
    assert client.get("/people").json() == [{"id":1, "name":"新姓名"}]
    assert not invoke.called
    assert not page.evaluate("Object.keys(localStorage).some(k=>k.startsWith('calendar.form.'))")


def test_form_never_registered_can_stop_and_restore(desktop):
    client, page, _ = desktop
    open_people(page, client)
    page.route("**/people", lambda r: r.abort() if r.request.method=="POST" else r.continue_())
    page.locator("#add").click()
    name = page.locator("#person [name=name]")
    name.fill("新人物")
    page.locator("#savePerson").click()
    expect(page.locator("#pending")).to_contain_text("结果未知")
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_text("核对并终止未登记请求").click()
    expect(name).to_be_editable()
    expect(name).to_have_value("新人物")
    assert client.get("/people").json() == []
    page.unroute("**/people")
    page.locator("#savePerson").click()
    expect(page.locator("#people button")).to_have_count(1)


def test_refresh_failure_after_saved(desktop):
    client, page, _ = desktop
    create_person.invoke({"name": "王明"})
    open_people(page, client)
    expect(page.locator("#people button")).to_have_count(1)
    page.locator("#add").click()
    page.locator("#person [name=name]").fill("李华")
    page.route("**/people",lambda r:r.abort() if r.request.method=="GET" else r.continue_())
    page.locator("#savePerson").click()
    expect(page.locator("#peopleInfo")).to_contain_text("名单可能已过期")
    expect(page.locator("#people button")).to_have_count(1)
    expect(page.locator("#personInfo")).to_contain_text("已保存")
    page.unroute("**/people")
    page.get_by_text("重新读取").click()
    expect(page.locator("#people button")).to_have_count(2)
    assert len(client.get("/people").json()) == 2
