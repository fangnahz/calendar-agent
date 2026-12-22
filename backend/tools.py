"""模型可用的日程工具。所有写入返回已提交的快照。"""
import json
from collections import Counter
from contextvars import ContextVar
from datetime import datetime, timedelta

from langchain_core.tools import tool

from backend import store

request_id: ContextVar[str | store.Operation | None] = ContextVar("request_id", default=None)


@tool
def recall_memory(person_id: int) -> dict:
    """按当前人物 ID 读取有效记忆，0 为本人。新增、更正、遗忘前先读取。"""
    with store.database() as db:
        if not any(p["id"] == person_id for p in store.people(db, include_self=True)):
            raise store.Invalid("请先核实有效人物 ID。")
        rows = store.memories(db, person_id)
        return {"person_id": person_id, "memories": [{"id": r["id"], "content": r["content"]} for r in rows]}


@tool
def remember(person_id: int, content: str, replaces_id: int | None = None) -> dict:
    """记录该人物的一条长期事实或偏好，最多 500 字。明确更正时用 replaces_id 指向旧记忆。"""
    return store.write(request_id.get(), "remember", person_id=person_id, content=content, memory_id=replaces_id)


@tool
def forget(person_id: int, memory_id: int) -> dict:
    """仅在用户明确要求遗忘时删除该人物指定记忆及其旧版本。"""
    return store.write(request_id.get(), "forget", person_id=person_id, memory_id=memory_id)


@tool
def list_people(include_self: bool = False) -> str:
    """读取联系人及 ID、别名。include_self=true 时首项为本人资料。"""
    with store.database() as db:
        return json.dumps(store.people(db, include_self=include_self), ensure_ascii=False)


@tool
def create_person(name: str, aliases: list[str] | None = None) -> dict:
    """仅新建一位人物，允许同名。aliases 填用户明确给出的别名。多人请用 create_people。"""
    return store.write(request_id.get(), "person", name=name, aliases=aliases)["person"]


def group_people(names, aliases, allow_duplicates):
    """按姓名和同名序号对齐别名，重复提议合并到同一个人。"""
    if aliases is None:
        aliases = [[] for _ in names]
    if not isinstance(aliases, list) or len(aliases) != len(names):
        raise store.Invalid("别名列表须与姓名一一对应，无别名请传空数组。")
    counts = Counter()
    grouped = {}
    for name, nicknames in zip(names, aliases):
        if not isinstance(nicknames, list) or any(not isinstance(a, str) for a in nicknames):
            raise store.Invalid("每人的别名须为字符串数组。")
        name = name.strip()
        counts[name] += 1
        key = (name, counts[name] if allow_duplicates else 1)
        grouped.setdefault(key, []).extend(nicknames)
    return grouped


@tool
def create_people(names: list[str], allow_duplicates: bool = False,
                  aliases: list[list[str]] | None = None) -> dict:
    """一次创建多位人物。aliases 与 names 按顺序一一对应，无别名者填 []。仅明确要求创建多位同名者时传 allow_duplicates=true。"""
    grouped = group_people(names, aliases, allow_duplicates)
    return store.write(request_id.get(), "people", names=[name for name, _ in grouped],
                       aliases=list(grouped.values()))


@tool
def update_person(person_id: int, name: str | None = None, add_aliases: list[str] | None = None,
                  remove_aliases: list[str] | None = None) -> dict:
    """先用 list_people 核实 ID，再修改姓名或增删指定别名。仅传需要变更的字段，其他别名保留。"""
    if name is None and not add_aliases and not remove_aliases:
        raise store.Invalid("请提供新姓名或要增删的别名。")
    return store.write(request_id.get(), "update_person", person_id=person_id, name=name,
                       add_aliases=add_aliases or [], remove_aliases=remove_aliases or [])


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
def save_schedule(item_id: int | None = None, title: str | None = None, start: str | None = None,
                  end: str | None = None, location: str | None = None,
                  person_ids: list[int] | None = None, names: list[str] | None = None,
                  attending: bool | None = None, busy: bool | None = None,
                  only_if_free: bool = False) -> dict:
    """实际创建或修改一项。创建给标题和开始时间；修改传日程 ID 和变化字段。其他参与人传完整 ID 列表或姓名，空数组清空其他人。attending 表示本人参与，busy 表示占用本人时间。默认直接保存，返回真实冲突。仅用户明确要求无冲突才执行时传 only_if_free=true。"""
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


def final_conflicts(results):
    """同轮后续改期或删除会使早先的冲突失效。保留原始回执，只修正展示。"""
    changed = set()
    output = []
    for result in reversed(results):
        item = result.get("item") or result.get("before")
        if item:
            if result.get("conflicts"):
                conflicts = [] if item["id"] in changed else [
                    c for c in result["conflicts"] if c["id"] not in changed]
                result = {**result, "conflicts": conflicts}
            changed.add(item["id"])
        output.append(result)
    return output[::-1]


def person_label(p):
    label = f"{p['name']}（ID {p['id']}）"
    return label + ("，别名：" + "、".join(p["aliases"]) if p.get("aliases") else "")


def confirmation(result):
    if result.get("action") == "sequence":
        return "\n".join(confirmation(part) for part in final_conflicts(result["results"]))
    if "memory_id" in result:
        verb = "已遗忘" if result["action"] == "forget" else "已更正" if result.get("replaces") else "已记住"
        return f"{verb}一条长期记忆（人物 ID {result['person_id']}，记忆 ID {result['memory_id']}）"
    if "people" in result:
        people = result["people"]
        return f"已创建 {len(people)} 位人物\n" + "\n".join(
            person_label(p) for p in people
        )
    if "person" in result:
        p = result["person"]
        if "previous_person" in result:
            return "已修改" + person_label(p)
        verb = "已合并，保留" if result["action"] == "merge" else "已创建"
        return verb + person_label(p)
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
