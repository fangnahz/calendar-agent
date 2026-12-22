"""模型可用的日程工具。所有写入返回已提交的快照。"""
import json
from contextvars import ContextVar
from datetime import datetime, timedelta

from langchain_core.tools import tool

from backend import store

request_id: ContextVar[str | store.Operation | None] = ContextVar("request_id", default=None)


@tool
def list_people(include_self: bool = False) -> str:
    """读取联系人及 ID、别名。include_self=true 时首项为本人资料。"""
    with store.database() as db:
        return json.dumps(store.people(db, include_self=include_self), ensure_ascii=False)


@tool
def create_person(name: str) -> dict:
    """仅新建一位人物，允许同名。多人请用 create_people。"""
    return store.write(request_id.get(), "person", name=name)["person"]


@tool
def create_people(names: list[str], allow_duplicates: bool = False) -> dict:
    """一次创建多位人物。按用户列出的顺序传入完整姓名数组，每人一个元素。仅当用户明确要求创建多位同名者才传 allow_duplicates=true。"""
    if not allow_duplicates:
        names = list(dict.fromkeys(n.strip() for n in names))
    return store.write(request_id.get(), "people", names=names)


@tool
def merge_people(first: int, second: int) -> dict:
    """用户明确授权合并两个数字 ID 时使用。保留较小 ID，迁移日程和别名。"""
    return store.write(request_id.get(), "merge", first=first, second=second)


@tool
def search_schedule(start: str | None = None, end: str | None = None, item_id: int | None = None,
                    attending: bool | None = None, busy: bool | None = None) -> list:
    """按相交区间或日程 ID 读取候选，按时间排序。起点包含、终点不含，省略则不限。attending 筛本人参与，busy 筛本人时间占用，省略时返回全部状态。"""
    with store.database() as db:
        return [i for i in store.schedule(db, start, end, item_id)
                if (attending is None or i["attending"] == attending) and (busy is None or i["busy"] == busy)]


@tool
def availability(start: str, end: str) -> dict:
    """计算本人的连续空闲时段和实际忙碌分钟数，范围为本地起止时间。只在返回的空闲段内推荐。"""
    start, end = store.minute(start), store.minute(end)
    with store.database() as db:
        items = store.schedule(db, start, end)

    def minutes(a, b):
        return (datetime.fromisoformat(b) - datetime.fromisoformat(a)) // timedelta(minutes=1)

    free = []
    cursor = start
    for item in items:
        if not item["busy"]:
            continue
        if cursor < item["start"]:
            free.append((cursor, item["start"]))
        cursor = max(cursor, item["end"])
    if cursor < end:
        free.append((cursor, end))
    slots = [{"start": a, "end": b, "minutes": minutes(a, b)} for a, b in free]
    return {"free": slots, "busy_minutes": minutes(start, end) - sum(s["minutes"] for s in slots)}


@tool
def compare_schedule(item_ids: list[int]) -> dict:
    """仅比较指定日程的当前时间，返回绘制只读时间图的数据。先查询，再提供所问日程的 ID。"""
    with store.database() as db:
        items = [i for i in store.schedule(db) if i["id"] in item_ids]
    if not items or len(items) != len(set(item_ids)):
        raise store.Invalid("请先核对要比较的日程 ID。")
    return {"comparison": items}


@tool
def preview_schedule(start: str, item_id: int | None = None, end: str | None = None,
                     title: str | None = None, attending: bool | None = None, busy: bool | None = None) -> dict:
    """只读推演新时间并检查重叠。已有日程传 ID 保持时长，新增假设可给标题。"""
    fields = {"start": start}
    if attending is not None:
        fields["attending"] = attending
    if busy is not None:
        fields["busy"] = busy
    if end:
        fields["end"] = end
    if not item_id:
        fields["title"] = title or "假设安排"
    with store.database() as db:
        return store.change(db, fields, item_id, preview=True)


@tool
def save_schedule(item_id: int | None = None, title: str | None = None, start: str | None = None,
                  end: str | None = None, location: str | None = None,
                  person_ids: list[int] | None = None, names: list[str] | None = None,
                  attending: bool | None = None, busy: bool | None = None,
                  only_if_free: bool = False) -> dict:
    """实际创建或修改一项。创建给标题和开始时间；修改传日程 ID 和变化字段。其他参与人传完整 ID 列表或姓名，空数组清空其他人。attending 表示本人参与，busy 表示占用本人时间。用户要求无冲突才执行时传 only_if_free=true。"""
    fields = {k: v for k, v in locals().items() if k not in ("item_id", "only_if_free") and v is not None}
    if not fields:
        raise store.Invalid("请说明要修改什么。")
    return store.write(request_id.get(), "schedule", fields=fields, item_id=item_id, only_if_free=only_if_free)


@tool
def delete_schedule(item_id: int) -> dict:
    """仅当用户明确要求删除一项且已确定唯一目标时使用。"""
    return store.write(request_id.get(), "delete", item_id=item_id, fields={}, delete=True)


@tool
def history(item_id: int | None = None) -> list:
    """按时间倒序查询已提交操作的当时结果及日程修改前状态，可指定日程 ID。"""
    with store.database() as db:
        if db is None or not store.has_table(db, "receipt"):
            return []
        actions = []
        for row in db.execute("SELECT result,saved FROM receipt ORDER BY rowid DESC"):
            result = json.loads(row["result"])
            item = result.get("item") or result.get("before") or {}
            batch = result.get("deleted") or result.get("restored") or []
            if item_id is None or item.get("id") == item_id or any(i["id"] == item_id for i in batch):
                actions.append({"time": row["saved"], **result})
        return actions


def confirmation(result):
    if result.get("action") == "sequence":
        return "\n".join(confirmation(part) for part in result["results"])
    if "people" in result:
        people = result["people"]
        return f"已创建 {len(people)} 位人物\n" + "\n".join(
            f"{p['name']}（ID {p['id']}）" for p in people
        )
    if "person" in result:
        p = result["person"]
        verb = "已合并，保留" if result["action"] == "merge" else "已创建"
        return f"{verb}{p['name']}（ID {p['id']}）"
    item = result["item"] or result["before"]
    verb = "已删除" if not result["item"] else "已修改" if result["before"] else "已创建"
    text = f"{verb}「{item['title']}」（日程 ID {item['id']}）"
    text += f"\n{item['start'].replace('T', ' ')} 至 {item['end'].replace('T', ' ')}"
    if item["location"]:
        text += " · " + item["location"]
    before = result.get("before") or {}
    if "attending" in item and (not item["attending"] or not item["busy"]
                                or before.get("attending") is False or before.get("busy") is False):
        text += "\n" + ("我参加" if item["attending"] else "我不参加") + (" · 忙碌" if item["busy"] else " · 空闲")
    if item["people"]:
        text += ("\n其他参与人：" if item.get("attending", True) else "\n参与人：") + "、".join(p["name"] for p in item["people"])
    for c in result["conflicts"]:
        start = max(c["start"], item["start"]).replace("T", " ")
        end = min(c["end"], item["end"]).replace("T", " ")
        text += f"\n注意：与「{c['title']}」在 {start} 至 {end} 重叠，两项均保留。"
    return text
