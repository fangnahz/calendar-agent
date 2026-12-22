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
    invoke.side_effect = [create("老王"), AIMessage(content="核对完毕"), query(), AIMessage(content="ID 1 王明，ID 2 老王")]
    send(page, "创建老王")
    expect(page.locator("#people .personLink")).to_have_count(1)
    page.locator("#add").click()
    field = page.locator("#person [name=name]")
    field.fill(" 老王 ")
    page.locator("#savePerson").click()
    rows = page.locator("#people .personLink")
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
    assert invoke.call_count == 4
    second = page.context.new_page()
    open_people(second, client)
    second.locator("#people .personLink").first.click()
    second.locator("#person [name=name]").fill("王总")
    second.locator("#savePerson").click()
    expect(second.locator("#people .personLink").first).to_contain_text("王总")
    field.fill("王小明")
    field.press("ArrowLeft")
    page.evaluate("document.querySelector('#refresh').click()")
    expect(rows.first).to_contain_text("王总")
    expect(field).to_be_focused()
    assert field.evaluate("el=>el.selectionStart") == 2
    expect(field).to_have_value("王小明")
    page.locator("#cancel").click()
    page.get_by_text("放弃并切换").click()
    expect(field).to_be_hidden()
    rows.first.click()
    expect(field).to_have_value("王总")
    page.reload()
    page.locator("#peopleTab").click()
    expect(rows.first).to_contain_text("王总")
    expect(rows.last).to_contain_text("老王")


def test_continuous_input_trace(desktop):
    client, page, invoke = desktop
    stop = Event()
    page.emulate_media(reduced_motion="reduce")
    page.goto(str(client.base_url))

    def slow(messages):
        if messages[-1].type == "tool":
            return AIMessage(content="核对完毕")
        if messages[-1].text == "创建一个人物\n叫张三\n不对，叫张小三":
            return create("张小三")
        stop.wait(10)
        return create("张三")

    invoke.side_effect = slow
    try:
        for i, text in enumerate(["创建一个人物", "叫张三", "不对，叫张小三"]):
            send(page, text)
            expect(page.locator("main summary")).to_have_count(i+1)
            expect(page.locator(".track ol").last).to_contain_text("调用大模型")
            if not i:
                assert page.locator(".working span").evaluate("el=>getComputedStyle(el).animationName") == "none"
        expect(page.locator("article > p")).to_have_text("已创建张小三（ID 1）")
        expect(page.locator(".user")).to_have_count(3)
        expect(page.locator("main summary").filter(has_text="已中断")).to_have_count(2)
        page.locator("main summary").last.click()
        expect(page.locator(".track ol").last).to_contain_text("添加人物 · create_person")
        expect(page.get_by_text("合并 3 条输入")).to_be_visible()
        expect(page.locator(".working")).to_have_count(0)
    finally:
        stop.set()
    page.reload()
    expect(page.locator("article > p")).to_have_count(1)
    assert client.get("/people").json() == [{"id": 1, "name": "张小三"}]


def call(name, **args):
    return AIMessage(content="", tool_calls=[{"name": name, "args": args, "id": "call"}])


def test_week_saved_conflict_focus_and_history(desktop):
    client, page, invoke = desktop
    date_key = str(date.today())
    create_person.invoke({"name": "王明"})
    save_schedule.invoke(dict(title="评审", start=date_key+"T15:00", person_ids=[1]))
    save_schedule.invoke(dict(title="面试", start=date_key+"T16:30"))
    save_schedule.invoke(dict(title="培训", start=date_key+"T16:45"))
    invoke.side_effect = [
        call("search_schedule"), AIMessage(content="会与面试重叠半小时。"),
        call("search_schedule", item_id=1), call("save_schedule", item_id=1, start=date_key+"T16:00"),
        AIMessage(content="核对完毕"),
        call("search_schedule", item_id=1), call("save_schedule", item_id=1, start=date_key+"T15:30"),
        AIMessage(content="核对完毕"),
    ]
    page.goto(str(client.base_url))
    expect(page.locator("#grid .col")).to_have_count(7)
    expect(page.locator(".tick")).to_have_count(24)
    expect(page.locator(".col .stripe")).to_have_count(1)
    expect(page.locator("#days")).to_be_hidden()
    page.locator("#monthTitle").click()
    expect(page.locator("#days")).to_be_visible()
    page.locator("#monthTitle").click()
    send(page, "评审如果改到四点？")
    expect(page.locator("article > p")).to_contain_text("会与面试重叠半小时")
    expect(page.locator(".chart")).to_have_count(0)
    expect(page.locator(".event").filter(has_text="评审")).to_contain_text("15:00")
    page.locator(".event").filter(has_text="面试").click()
    send(page, "把评审改到四点")
    chart = page.locator(".chart")
    expect(chart).to_contain_text("已保存 · 时间冲突")
    expect(chart.locator(".bar")).to_have_count(3)
    expect(chart.locator(".stripe")).to_have_count(4)
    expect(chart).to_contain_text("重叠 30 分钟 · "+date_key[5:]+" 16:30 – 17:00")
    expect(chart).to_contain_text("重叠 15 分钟")
    expect(chart).not_to_contain_text("原安排")
    assert client.get("/items/1").json()["start"] == date_key+"T16:00"
    before = chart.all_text_contents()
    send(page, "把评审改到三点半")
    expect(page.locator(".event").filter(has_text="评审")).to_contain_text("15:30")
    expect(page.locator("#editor [name=title]")).to_have_value("面试")
    assert not any("面试" in m.text for m in invoke.call_args.args[0] if m.type == "human")
    page.locator("#editor [name=title]").fill("产品面试")
    page.locator("#saveItem").click()
    expect(page.locator("#itemInfo")).to_contain_text("已保存")
    page.reload()
    expect(page.locator(".event").filter(has_text="产品面试")).to_be_visible()
    expect(page.locator(".chart")).to_have_count(1)
    assert page.locator(".chart").all_text_contents() == before
    assert len(client.get("/items", params={"start": date_key, "end": str(date.today()+timedelta(days=1))}).json()) == 3
    theme = page.locator("#theme")
    expect(theme.locator("use")).to_have_attribute("href", "#sun")
    page.get_by_role("button", name="切换到浅色模式").click()
    page.locator("#fold").click()
    assert page.locator("aside").bounding_box()["width"] == 720
    page.reload()
    expect(page.locator("body")).to_have_class("light collapsed")
    page.locator("#collapse").click()
    expect(theme.locator("use")).to_have_attribute("href", "#moon")
    page.get_by_role("button", name="切换到深色模式").click()
    expect(theme.locator("use")).to_have_attribute("href", "#sun")
    expect(page.locator("body")).not_to_have_class("light")
    expect(page.locator("#reset")).to_have_count(0)
    handle = page.locator("#rightSplit").bounding_box()
    page.mouse.move(handle["x"]+4, 40)
    page.mouse.down()
    page.mouse.move(handle["x"]-110, 40)
    page.mouse.up()
    assert page.locator("aside").bounding_box()["width"] > 800
    page.reload()
    assert page.locator("aside").bounding_box()["width"] > 800
    assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
    page.locator("#closeData").click()
    expect(page.locator("aside")).to_be_hidden()
    page.locator("#openData").click()
    assert page.locator("aside").bounding_box()["width"] == 720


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
    expect(page.locator("#people .personLink")).to_have_count(1)
    page.locator("#people .personLink").first.click()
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
    expect(page.locator("#people .personLink")).to_have_count(1)


def test_refresh_failure_after_saved(desktop):
    client, page, _ = desktop
    create_person.invoke({"name": "王明"})
    open_people(page, client)
    expect(page.locator("#people .personLink")).to_have_count(1)
    page.locator("#add").click()
    page.locator("#person [name=name]").fill("李华")
    page.route("**/people",lambda r:r.abort() if r.request.method=="GET" else r.continue_())
    page.locator("#savePerson").click()
    expect(page.locator("#peopleInfo")).to_contain_text("名单可能已过期")
    expect(page.locator("#people .personLink")).to_have_count(1)
    expect(page.locator("#personInfo")).to_contain_text("已保存")
    page.unroute("**/people")
    page.get_by_text("重新读取").click()
    expect(page.locator("#people .personLink")).to_have_count(2)
    assert len(client.get("/people").json()) == 2


def test_newest_list_and_alias_only_save(desktop):
    client, page, _ = desktop
    create_person.invoke({"name": "王明"})
    open_people(page, client)
    row = page.locator("#people .personLink")
    row.click()
    page.locator("#person [name=aliases]").fill("老王")
    delayed = []
    page.route("**/people", lambda r: delayed.append(r))
    for _ in range(2):
        with page.expect_request("**/people"):
            page.locator("#refresh").click()
    delayed[1].fulfill(json=[{"id": 1, "name": "王总"}])
    expect(row).to_contain_text("王总")
    delayed[0].fulfill(json=[{"id": 1, "name": "过期姓名"}])
    page.unroute("**/people")
    client.post("/people", json={"request": str(uuid4()), "id": 1, "name": "王总"})
    expect(row).to_contain_text("王总")
    page.locator("#savePerson").click()
    expect(page.locator("#personInfo")).to_contain_text("已保存")
    expect(page.locator("#person [name=name]")).to_have_value("王总")
    assert client.get("/people").json() == [{"id": 1, "name": "王总", "aliases": ["老王"]}]


def test_no_participant_loss_when_directory_fails(desktop):
    client, page, _ = desktop
    create_person.invoke({"name": "王明"})
    today = str(date.today())
    save_schedule.invoke(dict(title="评审", start=today+"T12:00", person_ids=[1]))
    page.route("**/people", lambda r: r.abort())
    page.goto(str(client.base_url))
    page.locator(".event").click()
    expect(page.locator("#saveItem")).to_be_disabled()
    page.locator("#editor [name=title]").fill("项目评审")
    page.locator("#saveItem").click()
    expect(page.locator("#itemInfo")).to_contain_text("已保存")
    result = client.get("/items", params={"start": today, "end": today+"T23:59"}).json()[0]
    assert result["people"] == [{"id": 1, "name": "王明"}]


def test_two_unresolved_form_submissions(desktop):
    client, page, invoke = desktop
    second = page.context.new_page()
    for tab in [page, second]:
        open_people(tab, client)
        tab.route("**/people", lambda r: r.abort() if r.request.method == "POST" else r.continue_())
    for tab, value in [(page, "甲"), (second, "乙")]:
        tab.locator("#add").click()
        tab.locator("#person [name=name]").fill(value)
        tab.locator("#savePerson").click()
        expect(tab.locator("#pending")).to_contain_text("结果未知")
    page.reload()
    page.locator("#peopleTab").click()
    stop = page.get_by_text("核对并终止未登记请求")
    expect(stop).to_have_count(2)
    page.on("dialog", lambda dialog: dialog.accept())
    stop.first.click()
    expect(stop).to_have_count(1)
    expect(page.locator("#add")).to_be_disabled()
    stop.click()
    expect(page.locator("#person [name=name]")).to_be_editable()
    expect(page.get_by_text("恢复输入")).to_have_count(1)
    assert client.get("/people").json() == [] and not invoke.called


def test_queued_inputs_after_write_and_reload(desktop, monkeypatch):
    from backend import store

    client, page, invoke = desktop
    entered, release = Event(), Event()
    save = store.write

    def delay(*args, **kwargs):
        entered.set()
        assert release.wait(10)
        return save(*args, **kwargs)

    monkeypatch.setattr(store, "write", delay)
    invoke.side_effect = [create("小林"), AIMessage(content="核对完毕"), AIMessage(content="刚才创建的是小林，ID 1")]
    page.goto(str(client.base_url))
    try:
        send(page, "创建小林")
        assert entered.wait(5)
        send(page, "刚才是谁？")
        send(page, "给我 ID")
        expect(page.get_by_text("等待上一轮结果")).to_have_count(2)
        page.reload()
        expect(page.get_by_text("等待上一轮结果")).to_have_count(2)
        expect(page.locator("main summary")).to_have_count(1)
    finally:
        release.set()
    expect(page.locator("article > p")).to_have_text(["已创建小林（ID 1）", "刚才创建的是小林，ID 1"])
    page.locator("main summary").last.click()
    expect(page.locator(".track ol").last).to_contain_text("合并 2 条输入")
    assert invoke.call_count == 3


def test_chat_lost_before_registration(desktop):
    client, page, invoke = desktop
    page.goto(str(client.base_url))
    page.route("**/chat", lambda route: route.abort())
    send(page, "创建小林")
    expect(page.locator("main")).to_contain_text("结果待核对")
    page.reload()
    page.once("dialog", lambda dialog: dialog.accept())
    page.get_by_text("核对并终止未登记请求").click()
    expect(page.locator("main")).to_contain_text("已终止，未写入")
    expect(page.locator("#chat button")).to_be_enabled()
    assert client.get("/people").json() == [] and not invoke.called


def test_reply_progress_and_completion(desktop):
    client, page, invoke = desktop
    release = Event()

    def slow(messages):
        release.wait(10)
        return AIMessage(content="你好！")

    invoke.side_effect = slow
    page.goto(str(client.base_url))
    send(page, "你好")
    try:
        expect(page.locator(".track ol")).to_be_hidden()
        expect(page.locator(".track summary")).to_contain_text("正在思考")
        page.locator(".track summary").click()
        expect(page.locator(".track ol")).to_be_visible()
        expect(page.locator(".track ol")).to_contain_text("调用大模型")
        expect(page.locator(".complete")).to_have_count(0)
        page.locator(".track summary").click()
        expect(page.locator(".track ol")).to_be_hidden()
    finally:
        release.set()
    expect(page.locator(".track summary")).to_have_text("查看执行过程")
    expect(page.locator(".track ol")).to_be_hidden()
    invoke.side_effect = [create("小李", "小王", "小林"), AIMessage(content="核对完毕")]
    send(page, "创建小李，小王，小林")
    expect(page.locator("article > p")).to_have_count(2)
    expect(page.locator(".track ol").last).to_be_hidden()
    expect(page.locator("article .logo")).to_have_count(0)
    expect(page.locator("article > p").last).to_contain_text("小林（ID 3）")
    page.reload()
    expect(page.locator(".track[open]")).to_have_count(0)
    expect(page.locator("article > p")).to_have_count(2)
    page.set_viewport_size({"width": 375, "height": 730})
    assert page.locator("main").evaluate("el=>el.scrollWidth <= el.clientWidth")
    invoke.side_effect = RuntimeError()
    send(page, "你好")
    expect(page.locator(".incomplete")).to_have_text("执行失败")
    expect(page.locator(".complete")).to_have_count(0)


def test_manage_history(desktop):
    client, page, invoke = desktop
    invoke.return_value = AIMessage(content="已查看")
    page.goto(str(client.base_url))
    for msg in ["周三会议", "周四面试"]:
        page.locator("#new").click()
        send(page, msg)
        expect(page.locator("article > p")).to_have_text("已查看")
    page.locator(".more").first.click()
    page.get_by_text("重命名", exact=True).click()
    page.locator("#question input").fill("招聘")
    page.locator("#question [type=submit]").click()
    expect(page.locator("#title")).to_have_text("招聘")
    page.locator(".more").first.click()
    page.locator("#options").get_by_text("置顶").click()
    expect(page.locator("#sessions h3").first).to_have_text("置顶")
    page.reload()
    page.locator("#query").fill("周四")
    expect(page.locator(".sessionLink")).to_have_text("招聘")
    page.locator("#query").fill("")
    expect(page.locator("#sessions input")).to_have_count(0)
    page.locator(".historyBar #new").click()
    expect(page.locator("article")).to_have_count(0)
    page.locator(".conversation").first.hover()
    page.locator(".more").first.click()
    page.locator("#options .danger").click()
    page.locator("#question [type=submit]").click()
    expect(page.locator(".sessionLink")).to_have_text(["周三会议"])
    assert len(client.get("/sessions").json()) == 1


def test_schedule_create_conflict_and_bulk_undo(desktop):
    client, page, invoke = desktop
    page.goto(str(client.base_url))
    page.locator("#grid .col.selected").click()
    title = page.locator("#editor [name=title]")
    title.fill("午餐")
    today = str(date.today())
    page.locator("#editor [name=start]").fill(today+"T12:00")
    page.locator("#editor [name=end]").fill(today+"T13:00")
    page.locator("#saveItem").click()
    expect(page.locator(".event")).to_have_count(1)
    page.locator(".event").click()
    page.locator("#copyItem").click()
    title.fill("午间讨论")
    expect(page.locator("#overlap")).to_contain_text("午餐")
    page.locator("#saveItem").click()
    expect(page.locator(".event")).to_have_count(2)
    page.locator("#listView").click()
    page.locator("#multiple").click()
    page.locator("#selectAll").click()
    expect(page.locator("#quantity")).to_have_text("已选 2 项")
    page.locator("#removeItems").click()
    page.locator("#question [type=submit]").click()
    expect(page.locator("#entries")).to_contain_text("本周暂无日程")
    page.locator("#notice").get_by_text("撤销").click()
    expect(page.locator("#entries button")).to_have_count(2)
    page.locator("#entries button").first.click()
    page.locator("#deleteItem").click()
    page.locator("#question [type=submit]").click()
    expect(page.locator("#entries button")).to_have_count(1)
    assert not invoke.called


def test_panels_reopen_at_default_width(desktop):
    client, page, _ = desktop
    page.goto(str(client.base_url))
    expect(page.locator("#new")).to_be_enabled()

    def widths():
        return tuple(page.locator(selector).bounding_box()["width"] for selector in ("nav", "aside"))

    left, right = widths()
    page.locator("#leftSplit").press("ArrowRight")
    page.locator("#rightSplit").press("ArrowLeft")
    assert widths() == (left+20, right+20)
    page.locator("#fold").click()
    page.locator("#collapse").click()
    assert widths() == (left, right+20)
    page.locator("#closeData").click()
    page.locator("#fold").click()
    expect(page.locator("aside")).to_be_hidden()
    page.locator("#openData").click()
    page.locator("#collapse").click()
    assert widths() == (left, right)


def test_chat_creation_and_legacy_preview(desktop):
    client, page, invoke = desktop
    start = str(date.today())+"T09:00"
    invoke.side_effect = [
        call("save_schedule", title="评审", start=start), AIMessage(content="核对完毕"),
        call("save_schedule", title="晨会", start=start), AIMessage(content="核对完毕"),
    ]
    page.goto(str(client.base_url))
    send(page, "今天九点评审")
    expect(page.locator(".references button")).to_contain_text("评审")
    sessions = client.get("/sessions").json()
    turn = next(iter(sessions.values()))[0]
    assert not turn.get("charts")
    turn["charts"] = [{"item": {"title": "评审", "start": start}, "before": None, "conflicts": []}]
    page.route("**/sessions", lambda route: route.fulfill(json=sessions), times=1)
    page.reload()
    expect(page.locator(".references button")).to_contain_text("评审")
    expect(page.locator(".chart")).to_have_count(0)
    send(page, "今天九点再安排晨会")
    expect(page.locator(".chart")).to_contain_text("重叠 60 分钟")
    expect(page.locator(".chart .bar")).to_have_count(2)
    assert client.get("/items/2").json()["start"] == start


def test_chat_links_and_calendar_references(desktop):
    client, page, invoke = desktop
    start = str(date.today()+timedelta(days=42))+"T14:30"
    save_schedule.invoke(dict(title="异地评审", start=start))
    invoke.side_effect = [call("search_schedule", item_id=1), AIMessage(content="六周后进行评审。"),
                          call("search_schedule", item_id=1), call("delete_schedule", item_id=1),
                          AIMessage(content="核对完毕")]
    page.goto(str(client.base_url))
    page.locator("#closeData").click()
    send(page, "评审在哪天？")
    page.locator(".references button").click()
    expect(page.locator(".event.selected")).to_contain_text("异地评审")
    page.locator("#chat textarea").fill("有哪些冲突？")
    page.locator("#quoteItem").click()
    expect(page.locator("#chat textarea")).to_have_value("「异地评审」（日程 ID 1） 有哪些冲突？")
    send(page, "删除日程 ID 1")
    expect(page.locator(".event")).to_have_count(0)
    page.get_by_text("撤销删除").click()
    expect(page.locator(".event")).to_have_count(1)
    assert client.get("/items/1").json()["start"] == start


@pytest.mark.parametrize("width", [1440, 375, 320])
def test_calendar_navigation(desktop, width):
    client, page, _ = desktop
    page.set_viewport_size({"width": width, "height": 800})
    page.clock.set_fixed_time("2028-01-31T12:00:00")
    page.goto(str(client.base_url))
    if width < 830:
        page.locator("#openData").click()

    def check_navigation():
        for direction in ("prev", "next"):
            month = page.locator("#"+direction+"Month").bounding_box()
            week = page.locator("#"+direction+"Week").bounding_box()
            assert month["x"] == week["x"]
            assert month["x"] + month["width"] <= width
            assert 0 <= week["y"] - month["y"] - month["height"] <= 12
        label = page.locator("#weekNumber").bounding_box()
        dates = page.locator("#range").bounding_box()
        assert label["x"] == dates["x"] and dates["y"] >= label["y"] + label["height"]
        assert week["y"] <= label["y"] < week["y"] + week["height"]
        assert page.locator("#month").evaluate("el => el.scrollWidth <= el.clientWidth")

    expect(page.locator("#weekNumber")).to_have_text("第 5 周")
    expect(page.locator("#range")).to_have_text("1 月 31 日 — 2 月 6 日")
    check_navigation()
    page.locator("#monthTitle").click()
    for button, expected in [
        ("nextMonth", "2028-02-29"), ("prevWeek", "2028-02-22"),
        ("nextWeek", "2028-02-29"), ("prevMonth", "2028-01-29"),
        ("prevMonth", "2027-12-29"),
    ]:
        page.locator("#"+button).click()
        expect(page.locator("#days .selected")).to_have_attribute("aria-label", expected)
        check_navigation()
    expect(page.locator("#weekNumber")).to_have_text("第 52 周")
    expect(page.locator("#range")).to_have_text("12 月 27 日 — 1 月 2 日")
    page.locator('#days [aria-label="2028-01-01"]').click()
    expect(page.locator("#weekNumber")).to_have_text("2027 年 第 52 周")
    check_navigation()
    page.locator("#nextWeek").click()
    expect(page.locator("#weekNumber")).to_have_text("第 1 周")


def test_person_menu_and_editor(desktop):
    client, page, _ = desktop
    create_person.invoke({"name": "李明"})
    open_people(page, client)
    page.locator(".personLink").click()
    page.locator("#person [name=aliases]").fill("小李，老李, 李工、李老师，小李")
    page.locator("#savePerson").click()
    expect(page.locator(".personLink")).to_contain_text("小李、老李、李工、李老师")
    assert client.get("/people").json()[0]["aliases"] == ["小李", "老李", "李工", "李老师"]
    for choice in ("button", "submit"):
        page.locator("#people .more").click()
        page.locator("#options .danger").click()
        page.locator(f"#question [type={choice}]").click()
    expect(page.locator("#person")).to_be_hidden()
    expect(page.locator("#count")).to_have_text("0 人")
    assert client.get("/people").json() == []


def test_recover_person_deletion_after_reload(desktop):
    client, page, _ = desktop
    create_person.invoke({"name": "刘洋"})
    open_people(page, client)

    def lose_response(route):
        assert route.fetch().ok
        route.abort()

    page.route("**/people/delete", lose_response)
    page.route("**/requests/*", lambda route: route.abort())
    page.locator("#people .more").click()
    page.locator("#options .danger").click()
    page.locator("#question [type=submit]").click()
    expect(page.locator("#pending")).to_contain_text("删除人物 ID 1")
    page.unroute("**/requests/*")
    page.reload()
    expect(page.locator("#pending")).to_contain_text("已删除人物 刘洋")
    page.locator("#peopleTab").click()
    expect(page.locator("#count")).to_have_text("0 人")
    expect(page.locator("#add")).to_be_enabled()


def test_self_and_busy_controls(desktop):
    client, page, _ = desktop
    create_person.invoke({"name": "老王"})
    today = str(date.today())
    for title in ["晨会", "例会"]:
        save_schedule.invoke(dict(title=title, start=today+"T09:00", names=["老王"]))
    open_people(page, client)
    expect(page.locator(".selfLink .tag")).to_have_text("我")
    page.locator(".selfLink").click()
    expect(page.locator("#person [name=name]")).to_have_value("")
    page.locator("#person [name=name]").fill("小陈")
    page.locator("#savePerson").click()
    expect(page.locator(".selfLink")).to_contain_text("小陈")
    page.locator("#scheduleTab").click()
    page.locator(".event[data-id='1']").click()
    expect(page.locator("#participants summary")).to_contain_text("小陈（我）、老王")
    page.locator("#attending").uncheck()
    expect(page.locator("#busy")).not_to_be_checked()
    expect(page.locator("#overlap")).to_be_empty()
    page.locator("#busy").check()
    expect(page.locator("#overlap")).to_contain_text("例会")
    page.locator("#busy").uncheck()
    page.locator("#saveItem").click()
    expect(page.locator(".event.free")).to_contain_text("我不参加")
    expect(page.locator(".col .stripe")).to_have_count(0)
    page.locator("#listView").click()
    expect(page.locator("#entries")).to_contain_text("我不参加 · 空闲")
    expect(page.locator("#entries .conflict")).to_have_count(0)
    assert client.get("/items/1").json()["people"] == [{"id": 1, "name": "老王"}]


def test_alias_tags_keep_drafts_and_remove_individually(desktop):
    client, page, _ = desktop
    create_person.invoke({"name": "王知远", "aliases": ["老王", "王工"]})
    open_people(page, client)
    page.locator(".personLink").click()
    field = page.get_by_label("别名", exact=True)
    field.fill(" 阿远 ")
    field.press("Enter")
    expect(field).to_have_value("")
    expect(page.locator("#aliasTags button")).to_have_count(3)
    page.get_by_role("button", name="移除别名「老王」").click()
    expect(field).to_be_focused()
    field.fill("王工、小王，")
    expect(page.locator("#aliasTags button")).to_have_count(3)
    field.evaluate(r"""input => {
        const clipboardData = new DataTransfer()
        clipboardData.setData('text/plain', '王老师,阿远、王工\n小王')
        input.dispatchEvent(new ClipboardEvent('paste', {clipboardData, cancelable:true}))
    }""")
    expect(page.locator("#aliasTags button")).to_have_count(4)
    assert client.get("/people").json()[0]["aliases"] == ["老王", "王工"]
    field.fill("王总")
    field.dispatch_event("keydown", {"key": "Enter", "isComposing": True})
    expect(field).to_have_value("王总")
    page.locator("#savePerson").click()
    expect(page.locator("#personInfo")).to_contain_text("已保存")
    assert client.get("/people").json()[0]["aliases"] == ["王工", "阿远", "小王", "王老师", "王总"]
    expect(page.locator("#aliasTags button")).to_have_count(5)


def test_manage_memories(desktop):
    client, page, _ = desktop
    create_person.invoke({"name": "甲"})
    open_people(page, client)
    page.locator(".selfLink").click()
    page.locator("#addMemory").click()
    page.get_by_label("记忆内容").fill("上午专注工作")
    page.get_by_text("保存记忆", exact=True).click()
    rows = page.locator("#memoryList")
    expect(rows).to_contain_text("上午专注工作")
    rows.get_by_text("编辑").click()
    page.get_by_label("记忆内容").fill("下午专注工作")
    page.get_by_text("保存记忆", exact=True).click()
    expect(rows).to_contain_text("下午专注工作")
    page.locator(".personLink").click()
    expect(rows).to_contain_text("暂无长期记忆")
    page.reload()
    page.locator("#peopleTab").click()
    page.locator(".selfLink").click()
    expect(rows).to_contain_text("下午专注工作")
    rows.get_by_text("遗忘").click()
    page.get_by_text("确认遗忘", exact=True).click()
    expect(rows).to_contain_text("暂无长期记忆")
    assert client.get("/people/0/memories").json() == []


def test_memory_source_opens_original_chat(desktop):
    from test_loop import call
    client, page, invoke = desktop
    open_people(page, client)
    invoke.side_effect = [call("recall_memory", person_id=0), call("remember", person_id=0, content="喜欢下午开会"),
                          AIMessage(content="核对完毕")]
    send(page, "记住我喜欢下午开会")
    expect(page.locator("main")).to_contain_text("已记住")
    page.locator(".historyBar #new").click()
    expect(page.locator("main .user")).to_have_count(0)
    page.locator(".selfLink").click()
    page.locator("#memoryList").get_by_text("来源").click()
    expect(page.locator("main .user")).to_have_text("记住我喜欢下午开会")
