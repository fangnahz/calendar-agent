import {$, el, button, check, read, post, protect, pendingKeys, recall, remember, ask, popup} from './ui.js'
import {calendar, loadCalendar, setPeople, dirtyItem} from './calendar.js'

const form = $('#person')
const name = form.elements.namedItem('name')
const aliases = form.elements.namedItem('aliases')
const info = $('#personInfo')
const list = $('#people')
const prefix = 'calendar.form.'
const memoryList = $('#memoryList'), memoryInfo = $('#memoryInfo')
let memoryRevision = 0, openSource
let people = [], selected, original, revision = 0, locked = false
const recovering = new Set()
const tags = $('#aliasTags')
let aliasList = []
const aliasesChanged = () => aliasList.length!==original.aliases.length ||
  aliasList.some((a,i)=>a!==original.aliases[i])
const dirty = () => !form.hidden && (name.value!==original.name || !!aliases.value.trim() || aliasesChanged())

function showAliases(values) {
  aliasList = [...new Set(values)]
  tags.replaceChildren()
  for (const value of aliasList) {
    const tag = el('span',value)
    const remove = button('×',()=>{
      showAliases(aliasList.filter(a=>a!==value))
      update()
      aliases.focus()
    })
    remove.setAttribute('aria-label','移除别名「'+value+'」')
    tag.append(remove)
    tags.append(tag)
  }
}
function addAliases(all) {
  const parts = aliases.value.split(/[,，、]/)
  if (!all && parts.length===1) return
  aliases.value = all ? '' : parts.pop()
  showAliases([...aliasList,...parts.map(a=>a.trim()).filter(Boolean)])
  update()
}
aliases.onkeydown = e=>{
  if (e.key==='Enter' && !e.isComposing && e.keyCode!==229 && !locked) {
    e.preventDefault()
    addAliases(true)
  }
}
aliases.onpaste = e=>{
  if (locked) return
  e.preventDefault()
  const text = e.clipboardData.getData('text/plain').replace(/[\r\n]+/g,'，')
  aliases.setRangeText(text,aliases.selectionStart,aliases.selectionEnd,'end')
  addAliases(true)
}
aliases.oninput = e=>{
  if (!e.isComposing) addAliases(false)
}
aliases.oncompositionend = ()=>addAliases(false)

function update() {
  $('#add').disabled = locked
  for (const node of $('#memories').querySelectorAll('button')) node.disabled = locked
  for (const node of [name,aliases]) node.readOnly = locked
  for (const node of tags.querySelectorAll('button')) node.disabled = locked
  $('#cancel').disabled = locked
  $('#savePerson').disabled = locked || !dirty() || (selected!==0 && !name.value.trim())
  info.textContent = locked ? '正在核对保存结果…' : dirty() ? '未保存' : ''
}
function edit(person, adding=false) {
  selected = person?.id
  $('#memories').hidden = selected==null
  memoryInfo.textContent = ''
  loadMemories()
  form.hidden = !person && !adding
  $('#personTitle').textContent = selected===0 ? '本人资料' : selected ? '编辑人物' : '新增人物'
  name.required = selected!==0
  name.placeholder = selected===0 ? '未设置姓名' : ''
  $('#personID').textContent = selected!=null ? 'ID '+selected : ''
  original = {name:person?.name || '', aliases:person?.aliases || []}
  name.value = original.name
  aliases.value = ''
  showAliases(original.aliases)
  update()
  for (const row of list.querySelectorAll('[data-id]')) row.setAttribute('aria-pressed',selected===Number(row.dataset.id))
}
async function loadMemories() {
  const seq = ++memoryRevision
  if (selected==null) return
  memoryList.textContent = '读取中…'
  try {
    const rows = await read('/people/'+selected+'/memories')
    if (seq!==memoryRevision) return
    memoryList.textContent = rows.length ? '' : '暂无长期记忆'
    for (const row of rows) {
      const actions = el('div',null,'row')
      actions.append(el('small',row.created_at.slice(0,16)+' · '+(row.source_request?'对话':'手动')))
      if (row.source_request) actions.append(button('来源',()=>{
        if (!openSource(row.source_request)) memoryInfo.textContent='原会话不可用。'
      }))
      actions.append(button('编辑',()=>changeMemory(row),'push'),button('遗忘',()=>changeMemory(row,true),'danger'))
      memoryList.append(el('p',row.content),actions)
    }
    for (const node of memoryList.querySelectorAll('button')) node.disabled = locked
  } catch {
    if (seq===memoryRevision) memoryList.replaceChildren('记忆读取失败',button('重试',loadMemories))
  }
}

async function changeMemory(row, forget=false) {
  const id = selected
  if (locked || id==null) return
  const body = {person_id:id, memory_id:row?.id, operation:forget?'forget':'remember'}
  if (forget) {
    if (!await ask('遗忘这条记忆？','同时清除其旧版本。原始对话仍会保留。','确认遗忘')) return
  } else {
    body.content = await ask(row?'编辑记忆':'添加记忆','一条事实或偏好，最多 500 字。','保存记忆',row?.content || '',true)
    if (!body.content || body.content===row?.content) return
  }
  if (id!==selected || locked) return
  locked=true
  update()
  const result = await submit(body)
  locked=false
  update()
  await loadMemories()
  if (id===selected) memoryInfo.textContent = result.state==='saved' ? receipt(result.result) : result.reason || '未写入'
}

function select(person) {
  if (locked || (!form.hidden && selected === person?.id)) return
  protect(dirty(), () => {
    edit(person,!person)
    name.focus()
  })
}
async function removePerson(p) {
  if (locked) return
  const warning = selected===p.id && dirty() ? '未保存的修改也会丢失。' : ''
  if (!await ask('删除「'+p.name+'」（ID '+p.id+'）？',
    warning+'将清除其长期记忆，并从所有日程中移除此人，保留日程和其他参与人。删除后无法撤销。','删除')) return
  locked=true
  update()
  const outcome=await submit({operation:'deletePerson',id:p.id})
  if (outcome.state==='saved') {
    if (selected===p.id) edit(null)
    await refresh()
  } else {
    $('#peopleInfo').textContent=outcome.reason || '人物未删除，请刷新后重试。'
  }
  locked=false
  update()
}
function draw() {
  list.replaceChildren()
  $('#count').textContent = (people.length-1)+' 人'
  for (const p of people) {
    const row = button('',()=>select(p),p.is_self?'selfLink':'personLink')
    row.dataset.id = p.id
    row.setAttribute('aria-pressed',p.id===selected)
    row.append(el('span',Array.from(p.name)[0] || '人','avatar'),el('span',p.name || '未设置姓名','ellipsis'))
    if (p.aliases?.length) row.append(el('small',p.aliases.join('、'),'ellipsis'))
    row.append(el('span',p.is_self?'我':'ID '+p.id,'tag'))
    if (p.is_self) { list.append(row); continue }
    const group = el('div',null,'row')
    const more = button('•••',()=>{
      if (locked) return
      const menu = $('#options')
      menu.replaceChildren(button('删除',()=>{
        menu.hidePopover()
        removePerson(p)
      },'danger'))
      popup(menu,more)
    },'more')
    more.setAttribute('aria-label','人物「'+p.name+'」的更多操作')
    group.append(row,more)
    list.append(group)
  }
  if (people.length===1) list.append(el('p','还没有其他联系人。可以直接新增，或在对话中创建。','mut'))
}
export async function loadPeople() {
  const seq = ++revision
  const notice = $('#peopleInfo')
  try {
    const [me,contacts] = await Promise.all([read('/me'),read('/people')])
    const rows = [me,...contacts]
    if (seq!==revision) return
    people = rows
    notice.replaceChildren()
    if (!locked && !dirty() && selected!=null) edit(rows.find(p=>p.id===selected))
    draw()
    setPeople(rows)
  } catch {
    if (seq===revision) notice.replaceChildren('名单可能已过期。',button('重新读取',loadPeople))
  }
}
export function refresh() { return Promise.all([loadPeople(),loadCalendar()]) }

function receipt(result) {
  if (result.memory_id) return result.action==='forget'?'已遗忘记忆':'已保存记忆'
  if (result.deleted_person) return '已删除人物 '+result.deleted_person.name
  if (result.deleted) return '已删除 '+result.deleted.length+' 项日程'
  if (result.restored) return '已恢复 '+result.restored.length+' 项日程'
  return result.person ? (result.person.name || '未设置姓名')+'（ID '+result.person.id+'）' : result.item.title+'（日程 ID '+result.item.id+'）'
}
function pending(record, resolve) {
  const node = el('div')
  $('#pending').append(node)
  const key = prefix+record.request
  const label = record.operation==='deletePerson' ? '删除人物 ID '+record.id :
    record.operation ? ({remember:'保存记忆',forget:'遗忘记忆',create:'新增日程',delete:'删除日程',restore:'恢复日程'})[record.operation] :
    record.item ? '日程 ID '+record.item :
    (record.id===0?'编辑本人资料':record.id?'编辑人物 ID '+record.id:'新增人物')+' · '+(record.name ?? '别名')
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
            if (record.aliases) showAliases(record.aliases)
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
  const pendingRecord = record.operation==='remember' ? {...record,content:undefined} : record
  if (!remember(key,pendingRecord)) return {state:'absent',reason:'浏览器无法保存核对凭据，未发送。请允许本地存储。'}
  try {
    const {item,operation,...payload} = record
    const routes = {remember:'/memories',forget:'/memories/forget',create:'/items',delete:'/items/delete',restore:'/items/restore',deletePerson:'/people/delete'}
    const url = operation ? routes[operation] : item ? '/items/'+item : '/people'
    const result = await read(url,post(payload,item?'PATCH':'POST'))
    if (result.state==='saved' || result.state==='absent') {
      remember(key,null)
      return {...result,request:record.request}
    }
  } catch { /* 请求可能已经提交，改走只读核对。 */ }
  return new Promise(resolve=>pending(record,resolve))
}
export function dataPanel(showSource) {
  openSource = showSource
  $('#addMemory').onclick = ()=>changeMemory()
  calendar(submit)
  function switchTab(person) {
    $('#scheduleTab').setAttribute('aria-pressed',!person)
    $('#peopleTab').setAttribute('aria-pressed',person)
    $('#directory').hidden=!person
    $('#schedule').hidden=person
    if (person) loadPeople()
    else loadCalendar(true)
  }
  $('#scheduleTab').onclick = () => switchTab(false)
  $('#peopleTab').onclick = () => switchTab(true)
  $('#refresh').onclick = () => refresh()
  $('#add').onclick = () => select(null)
  $('#cancel').onclick = () => protect(dirty(),()=>edit(null))
  form.oninput = update
  form.onsubmit = async e => {
    e.preventDefault()
    if (locked || !dirty() || (selected!==0 && !name.value.trim())) return
    addAliases(true)
    if (!dirty()) return
    const body = {id:selected}
    if (name.value!==original.name) body.name=name.value.trim()
    if (selected==null || aliasesChanged()) body.aliases=aliasList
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
  for (const record of records) if (!record.item && (!record.operation || record.operation==='deletePerson')) recovering.add(prefix+record.request)
  locked = !!recovering.size
  update()
  loadPeople().then(()=>records.forEach(record=>pending(record)))
}
