import {$, el, button, check, read, post, protect, pendingKeys, recall, remember} from './ui.js'
import {calendar, loadCalendar, setPeople, dirtyItem} from './calendar.js'

const form = $('#person')
const name = form.elements.namedItem('name')
const aliases = form.elements.namedItem('aliases')
const info = $('#personInfo')
const list = $('#people')
const prefix = 'calendar.form.'
let people = [], selected, original, revision = 0, locked = false
const recovering = new Set()
const dirty = () => !form.hidden && (!selected || name.value!==original.name || aliases.value!==original.aliases)
function update() {
  $('#add').disabled = locked
  for (const node of [name,aliases]) node.readOnly = locked
  $('#cancel').disabled = locked
  $('#savePerson').disabled = locked || !dirty() || !name.value.trim()
  info.textContent = locked ? '正在核对保存结果…' : dirty() ? '未保存' : ''
}
function edit(person, adding=false) {
  selected = person?.id
  form.hidden = !person && !adding
  $('#personID').textContent = selected ? 'ID '+selected : '新增'
  original = {name:person?.name || '', aliases:person?.aliases?.join('，') || ''}
  name.value = original.name
  aliases.value = original.aliases
  update()
  for (const row of list.children) row.setAttribute('aria-pressed',selected===Number(row.dataset.id))
}
function select(person) {
  if (locked || (!form.hidden && selected === person?.id)) return
  protect(dirty(), () => {
    edit(person,!person)
    name.focus()
  })
}
function draw() {
  list.replaceChildren()
  $('#count').textContent = people.length+' 人'
  if (!people.length) list.append(el('p','还没有人物。可以直接新增，或在对话中创建。','mut'))
  for (const p of people) {
    const row = button('',()=>select(p))
    row.dataset.id = p.id
    row.setAttribute('aria-pressed',p.id===selected)
    row.append(el('span',Array.from(p.name)[0],'avatar'),el('span',p.name,'ellipsis'))
    if (p.aliases) row.append(el('small',p.aliases.join('、'),'ellipsis'))
    row.append(el('span','ID '+p.id,'tag'))
    list.append(row)
  }
}
export async function loadPeople() {
  const seq = ++revision
  const notice = $('#peopleInfo')
  try {
    const rows = await read('/people')
    if (seq!==revision) return
    people = rows
    notice.replaceChildren()
    if (!locked && !dirty() && selected) edit(rows.find(p=>p.id===selected))
    draw()
    setPeople(rows)
  } catch {
    if (seq===revision) notice.replaceChildren('名单可能已过期。',button('重新读取',loadPeople))
  }
}
export function refresh() { return Promise.all([loadPeople(),loadCalendar()]) }

function receipt(result) {
  if (result.deleted) return '已删除 '+result.deleted.length+' 项日程'
  if (result.restored) return '已恢复 '+result.restored.length+' 项日程'
  return result.person ? result.person.name+'（ID '+result.person.id+'）' : result.item.title+'（日程 ID '+result.item.id+'）'
}
function pending(record, resolve) {
  const node = el('div')
  $('#pending').append(node)
  const key = prefix+record.request
  const label = record.operation ? ({create:'新增日程',delete:'删除日程',restore:'恢复日程'})[record.operation] : record.item ? '日程 ID '+record.item :
    (record.id?'编辑人物 ID '+record.id:'新增人物')+' · '+(record.name ?? '别名')
  async function verify(stop=false) {
    const task = check(record.request, stop)
    if (!task) return
    node.textContent = label+' · 正在核对…'
    const outcome = await task
    if (['saved','absent'].includes(outcome.state)) {
      remember(key,null)
      if (recovering.delete(key) && !recovering.size) {
        locked=false
        update()
      }
      if (resolve) {
        node.remove()
        resolve({...outcome,request:record.request})
      } else if (outcome.state==='saved') {
        node.textContent = '已核实保存成功 · '+receipt(outcome.result)
        node.append(button('知道了',()=>node.remove()))
        await refresh()
      } else {
        node.textContent = label+' · '+(outcome.reason || '未写入')
        if (!record.item && !record.operation) {
          const restore = () => {
            if (locked) return
            edit(people.find(p=>p.id===record.id),true)
            if (record.id && !selected) {
              edit(null)
              node.textContent = label+' · 原人物已不存在'
              return
            }
            name.value=record.name ?? original.name
            if (record.aliases) aliases.value=record.aliases.join('，')
            update()
            node.remove()
          }
          if (form.hidden && !locked) restore()
          else node.append(button('恢复输入',()=>protect(dirty(),restore)))
        } else node.append(button('知道了',()=>node.remove()))
      }
      return
    }
    node.replaceChildren(label+(outcome.state==='running'?' · 执行中':' · 结果未知，请勿重复提交'),
      button('核对结果',()=>verify()))
    if (outcome.state!=='running') node.append(button('核对并终止未登记请求',()=>verify(true)))
  }
  verify()
}

async function submit(body) {
  const record = {...body,request:crypto.randomUUID()}
  const key = prefix+record.request
  if (!remember(key,record)) return {state:'absent',reason:'浏览器无法保存核对凭据，未发送。请允许本地存储。'}
  try {
    const {item,operation,...payload} = record
    const result = operation ? await read(operation==='create'?'/items':'/items/'+operation,post(payload)) :
      item ? await read('/items/'+item,post(payload,'PATCH')) : await read('/people',post(payload))
    if (result.state==='saved' || result.state==='absent') {
      remember(key,null)
      return {...result,request:record.request}
    }
  } catch { /* 请求可能已经提交，改走只读核对。 */ }
  return new Promise(resolve=>pending(record,resolve))
}
export function dataPanel() {
  calendar(submit)
  function switchTab(person) {
    $('#scheduleTab').setAttribute('aria-pressed',!person)
    $('#peopleTab').setAttribute('aria-pressed',person)
    $('#directory').hidden=!person
    $('#schedule').hidden=person
    $('#newItem').hidden=person
    if (person) loadPeople()
    else loadCalendar(true)
  }
  $('#scheduleTab').onclick = () => switchTab(false)
  $('#peopleTab').onclick = () => switchTab(true)
  $('#refresh').onclick = () => refresh()
  $('#add').onclick = () => select(null)
  $('#cancel').onclick = () => edit(people.find(p=>p.id===selected))
  form.oninput = update
  form.onsubmit = async e => {
    e.preventDefault()
    if (locked || !dirty() || !name.value.trim()) return
    const body = {id:selected}
    if (!selected || name.value!==original.name) body.name=name.value.trim()
    if (!selected || aliases.value!==original.aliases) {
      body.aliases=aliases.value.split(/[,，、]/).map(s=>s.trim()).filter(Boolean)
    }
    locked=true
    update()
    const result=await submit(body)
    if (result.state==='saved') {
      const p = result.result.person
      await refresh()
      locked=false
      edit(people.find(row=>row.id===p.id) || p)
      info.textContent='已保存 · '+receipt(result.result)
    } else {
      locked=false
      update()
      info.textContent=result.reason || '未写入，请检查姓名。'
    }
  }
  window.addEventListener('beforeunload',e=>{
    if ((!locked && dirty()) || dirtyItem()) {
      e.preventDefault()
      e.returnValue=true
    }
  })
  loadCalendar(true)
  const records = pendingKeys(prefix).map(recall).filter(r=>r?.request)
  for (const record of records) if (!record.item && !record.operation) recovering.add(prefix+record.request)
  locked = !!recovering.size
  update()
  loadPeople().then(()=>records.forEach(record=>pending(record)))
}
