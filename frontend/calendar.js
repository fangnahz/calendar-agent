import {$, el, button, read, protect, ask} from './ui.js'

const pad = n => String(n).padStart(2,'0')
const date = d => d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate())
const day = (d,n) => new Date(d.getFullYear(),d.getMonth(),d.getDate()+n)
const monday = d => day(d, -(d.getDay()+6)%7)
const minutes = t => Number(t.slice(11,13))*60+Number(t.slice(14))
const percent = minutes => (minutes/1440*100)+'%'
const weekdays = '一二三四五六日'
let focus = day(new Date(),0), items = [], revision = 0, selected, baseline
let selfName = '我'
let people = [], saving = false, submit, participantDraft
const editor = $('#editor')
const fields = ['title','location','start','end']

let listing = innerWidth<=830, multiple = false, visible = []
const picked = new Set()
const timeString = d => date(d)+'T'+pad(d.getHours())+':'+pad(d.getMinutes())

function createAt(d, minute, copy) {
  if (saving) return
  protect(dirtyItem(),()=>{
    const start = day(d,0)
    start.setMinutes(minute)
    const end = new Date(start)
    end.setHours(start.getHours()+1)
    edit(copy ? {...copy,id:null,title:copy.title+'（副本）'} :
      {title:'',location:'',start:timeString(start),end:timeString(end),people:[]})
    editor.elements.namedItem('title').focus()
  })
}

function statusText(i) {
  if (!i.attending) return i.busy?'我不参加 · 忙碌':'我不参加 · 空闲'
  return i.busy?'':'空闲'
}
function agenda() {
  $('#agenda').hidden = !listing
  $('#heads').hidden = $('#hours').hidden = listing
  $('#weekView').setAttribute('aria-pressed',!listing)
  $('#listView').setAttribute('aria-pressed',listing)
  if (!listing) return
  const list=$('#entries'), first=monday(focus), filter=$('#filter').value.trim().toLowerCase()
  visible=items.filter(i=>i.start<date(day(first,7)) && i.end>date(first)+'T00:00' &&
    [i.title,i.location,statusText(i),...i.people.map(p=>p.name)].some(v=>v.toLowerCase().includes(filter)))
  for (const key of picked) if (!visible.some(i=>i.id===key)) picked.delete(key)
  list.replaceChildren()
  let previous
  for (const item of visible) {
    const start=item.start.slice(0,10)
    if (start!==previous) {
      list.append(el('h3',start+'  周'+weekdays[(new Date(item.start).getDay()+6)%7]))
      previous=start
    }
    const row=multiple ? el('label') : button('',()=>openItem(item))
    if (multiple) {
      const box=el('input')
      box.type='checkbox'
      box.checked=picked.has(item.id)
      box.onchange=()=>{
        if (box.checked) picked.add(item.id)
        else picked.delete(item.id)
        count()
      }
      row.append(box)
    }
    const details=el('div')
    const end=item.end.slice(0,10)===start ? item.end.slice(11) : item.end.slice(5).replace('T',' ')
    details.append(el('b',item.title),el('small',[statusText(item),item.location,...item.people.map(p=>p.name)].filter(Boolean).join(' · ')))
    row.append(el('time',item.start.slice(11)+' – '+end),details)
    if (item.busy && items.some(other=>other.busy && other.id!==item.id && other.start<item.end && other.end>item.start))
      row.append(el('small','重叠','conflict'))
    list.append(row)
  }
  if (!visible.length) list.append(el('p',filter?'本周没有匹配的日程':'本周暂无日程','mut'))
  count()
}
function count() {
  $('#multiple').textContent=multiple?'取消':'多选'
  $('#batch').hidden=!multiple
  $('#quantity').textContent='已选 '+picked.size+' 项'
  $('#selectAll').textContent=picked.size && picked.size===visible.length?'取消全选':'全选'
  $('#quoteItems').disabled=$('#removeItems').disabled=!picked.size || saving
}
function setView(list, select=false) {
  if (saving) return
  protect(dirtyItem(),()=>{
    edit(null)
    listing=list
    multiple=select
    picked.clear()
    agenda()
    if (!listing) loadCalendar(true)
  })
}
function openItem(item) {
  if (saving || selected===item.id) return
  protect(dirtyItem(),()=>edit(item))
}

function notice(message, deletion) {
  const node=$('#notice')
  node.hidden=false
  node.replaceChildren(el('span',message))
  if (deletion) node.append(button('撤销',()=>restore(deletion)))
  node.append(button('×',()=>{node.hidden=true},'push'))
}
export async function restore(deletion) {
  if (saving) return
  lock(true)
  const result=await submit({operation:'restore',deletion})
  lock(false)
  if (result.state!=='saved') return notice(result.reason || '恢复失败',deletion)
  notice('已恢复 '+result.result.restored.length+' 项日程')
  await loadCalendar()
}
function lock(value) {
  saving=value
  for (const input of editor.elements) input.disabled=value
  for (const input of document.querySelectorAll('#batch button,#agenda input,#notice button,#multiple')) input.disabled=value
  count()
  if (!value && !editor.hidden) update()
}
async function remove(rows) {
  if (saving || !rows.length) return
  const preview=rows.slice(0,5).map(i=>i.start.replace('T',' ')+'  '+i.title).join('\n')
  if (!await ask('删除 '+rows.length+' 项日程？',preview+(rows.length>5?'\n等 '+rows.length+' 项':'')+'\n删除后可撤销。','删除')) return
  lock(true)
  const result=await submit({operation:'delete',ids:rows.map(i=>i.id)})
  lock(false)
  if (result.state!=='saved') return notice(result.reason || '删除失败')
  edit(null)
  multiple=false
  picked.clear()
  notice('已删除 '+rows.length+' 项日程',result.request)
  await loadCalendar()
}

function choose(d) {
  if (saving) return
  protect(dirtyItem(), () => {
    edit(null)
    picked.clear()
    focus = d
    loadCalendar(true)
  })
}
function monthDates() {
  const first = new Date(focus.getFullYear(),focus.getMonth(),1)
  const last = new Date(focus.getFullYear(),focus.getMonth()+1,0)
  const dates = []
  for (let d=monday(first); d<=day(monday(last),6); d=day(d,1)) dates.push(d)
  return dates
}
function month() {
  const days = $('#days')
  const start = monday(focus)
  $('#monthTitle').textContent = focus.getFullYear()+' 年 '+(focus.getMonth()+1)+' 月 '+(days.hidden?'›':'⌄')
  days.replaceChildren(...[...weekdays].map(w => el('small',w)))
  for (const d of monthDates()) {
    const btn = button(d.getDate(), () => choose(d))
    btn.setAttribute('aria-label', date(d))
    btn.classList.toggle('outside', d.getMonth() !== focus.getMonth())
    btn.classList.toggle('week', d >= start && d < day(start,7))
    btn.classList.toggle('today', date(d) === date(new Date()))
    btn.classList.toggle('selected', date(d) === date(focus))
    btn.classList.toggle('busy', items.some(i => i.start < date(day(d,1)) && i.end > date(d)+'T00:00'))
    days.append(btn)
  }
}
function markOverlap(col, start, end) {
  const stripe = el('i',null,'stripe')
  stripe.style.top = percent(start)
  stripe.style.height = percent(end-start)
  col.append(stripe)
}
function column(d) {
  const key = date(d)
  const col = el('div',null, key === date(focus) ? 'col selected' : 'col')
  col.onclick = e => {
    if (e.target!==col) return
    const minute=Math.floor((e.clientY-col.getBoundingClientRect().top)/col.offsetHeight*96)*15
    createAt(d, minute)
  }
  const parts = items.filter(i => i.start < date(day(d,1)) && i.end > key+'T00:00')
    .map(i => ({item:i, start:i.start < key ? 0 : minutes(i.start),
      end:i.end.slice(0,10) === key ? minutes(i.end) : 1440}))
  // 只在同一组相交区间内分列，其他时段保持全宽。
  let lanes = [], group
  for (const part of parts) {
    const active = lanes.filter(p => p.end > part.start)
    if (!active.length) { lanes = []; group = {width:0} }
    let lane = lanes.findIndex(p => p.end <= part.start)
    if (lane < 0) lane = lanes.length
    lanes[lane] = part
    group.width = lanes.length
    Object.assign(part,{group,lane})
    for (const p of active) if (part.item.busy && p.item.busy) markOverlap(col,part.start,Math.min(part.end,p.end))
  }
  for (const {item,start,end,lane,group} of parts) {
    const caption = [item.title,statusText(item)].filter(Boolean).join(' · ')
    const node = button(caption, () => openItem(item), 'event')
    node.dataset.id = item.id
    node.classList.toggle('selected', item.id === selected)
    node.classList.toggle('free',!item.busy)
    node.title = caption+' · '+item.start.replace('T',' ')+' 至 '+item.end.replace('T',' ')
    node.setAttribute('aria-label',node.title)
    node.append(el('small',start ? item.start.slice(11) : '00:00'))
    Object.assign(node.style,{top:percent(start),height:'max(5px,'+percent(end-start)+')',
      left:lane*100/group.width+'%',width:100/group.width+'%'})
    node.style.setProperty('--c','var(--a)')
    col.prepend(node)
  }
  if (date(new Date()) === key) {
    const now = new Date()
    const line = el('div',null,'now')
    line.style.top = percent(now.getHours()*60+now.getMinutes())
    col.append(line)
  }
  return col
}
function isoWeek(start) {
  // ISO 周所属年份由周四决定。按 UTC 日期计算，避免夏令时影响天数。
  const thursday = new Date(Date.UTC(start.getFullYear(),start.getMonth(),start.getDate()+3))
  const year = thursday.getUTCFullYear()
  const number = 1 + Math.floor((thursday.getTime()-Date.UTC(year,0,1))/(7*86400000))
  return {year,number}
}
function week() {
  agenda()
  const start = monday(focus), end = day(start,6)
  const heads = $('#heads'), grid = $('#grid')
  const ticks = el('div')
  for (let h=0;h<24;h++) ticks.append(el('div',pad(h)+':00','tick'))
  grid.replaceChildren(ticks)
  heads.replaceChildren(el('span'))
  const md = d => (d.getMonth()+1)+' 月 '+d.getDate()+' 日'
  const {year,number} = isoWeek(start)
  $('#weekNumber').textContent = (year===focus.getFullYear()?'':year+' 年 ')+'第 '+number+' 周'
  $('#range').textContent = md(start)+' — '+md(end)
  for (let n=0;n<7;n++) {
    const d = day(start,n)
    const btn = button(weekdays[n]+' '+d.getDate(), () => choose(d))
    btn.classList.toggle('selected', date(d)===date(focus))
    heads.append(btn)
    grid.append(column(d))
  }
}
export async function loadCalendar(position=false) {
  const seq = ++revision
  const dates = monthDates()
  month()
  week()
  try {
    const latest = await read('/items?start='+date(dates[0])+'&end='+date(day(dates.at(-1),1)))
    if (seq !== revision) return
    items = latest
    $('#calendarInfo').replaceChildren()
    if (selected && !dirtyItem() && !saving) edit(items.find(i=>i.id===selected))
    month()
    week()
    if (position) {
      const start = monday(focus)
      const visible = items.filter(i => i.start < date(day(start,7)) && i.end > date(start)+'T00:00')
      const first = visible.find(i => i.start.startsWith(date(focus))) || visible[0]
      const hour = first ? (first.start < date(start) ? 0 : minutes(first.start)/60) : 9
      $('#hours').scrollTop = Math.max(0,hour-1)*$('#grid').offsetHeight/24
    }
  } catch {
    if (seq === revision) $('#calendarInfo').replaceChildren('日程可能已过期。',button('重新读取',()=>loadCalendar()))
  }
}

function participants(ids) {
  const area = $('#participants div')
  area.replaceChildren()
  const names = $('#attending').checked ? [selfName] : []
  for (const p of people) {
    const label = el('label'), input = el('input')
    input.type = 'checkbox'
    input.value = p.id
    input.checked = ids.includes(p.id)
    if (input.checked) names.push(p.name)
    label.append(input,p.name+' · '+p.id)
    area.append(label)
  }
  if (!people.length) area.textContent = '可在人物页添加其他联系人'
  $('#participants summary').textContent = '参与人（'+names.length+'） · '+(names.join('、') || '未选择')
}
function checked() {
  return Array.from(editor.querySelectorAll('#participants input:checked'), n=>Number(n.value))
}
export function setPeople(rows) {
  const me = rows.find(p=>p.is_self)
  selfName = me?.name ? me.name+'（我）' : '我'
  people = rows.filter(p=>!p.is_self)
  if (!editor.hidden && !saving) participants(participantDraft ?? baseline.person_ids)
}
function changes() {
  const patch = {}
  if (editor.hidden) return patch
  for (const key of fields) {
    const value = editor.elements.namedItem(key).value
    if (!selected || value !== baseline[key]) patch[key] = value
  }
  if (participantDraft && String(participantDraft)!==String(baseline.person_ids)) patch.person_ids = participantDraft
  if (!selected) patch.person_ids=participantDraft ?? baseline.person_ids
  for (const key of ['attending','busy']) {
    const value = $('#'+key).checked
    if (!selected || value!==baseline[key] || (key==='busy' && 'attending' in patch)) patch[key]=value
  }
  return patch
}
export function dirtyItem() { return Object.keys(changes()).length>0 }
function update() {
  const {start,end,title}=editor.elements
  const invalid=!start.value || !end.value || start.value>=end.value
  $('#quoteItem').disabled = saving || dirtyItem()
  $('#saveItem').disabled = saving || !dirtyItem() || !title.value.trim() || invalid
  const busy=$('#busy').checked
  $('#availability').textContent=busy?'忙碌':'空闲'
  const overlap=items.filter(i=>busy && i.busy && i.id!==selected && i.start<end.value && i.end>start.value)
  $('#overlap').textContent=invalid?'结束时间须晚于开始时间':overlap.length ?
    '与 '+overlap.map(i=>i.title).join('、')+' 时间重叠' : ''
  $('#itemInfo').textContent = dirtyItem() ? '未保存' : ''
}
function edit(item) {
  selected = item?.id
  editor.hidden = !item
  for (const n of document.querySelectorAll('.event')) n.classList.toggle('selected', Number(n.dataset.id)===selected)
  if (!item) return
  participantDraft = null
  baseline = {attending:true,busy:true,...item, person_ids:item.people.map(p=>p.id)}
  for (const key of ['attending','busy']) $('#'+key).checked=baseline[key]
  for (const name of fields) editor.elements.namedItem(name).value = item[name]
  $('#editorTitle').textContent=selected?'日程详情':'新建日程'
  $('#saveItem').textContent=selected?'保存修改':'创建日程'
  $('#quoteItem').hidden=$('#deleteItem').hidden=$('#copyItem').hidden=$('#undo').hidden=!selected
  participants(baseline.person_ids)
  $('#participants').open = false
  update()
}
export function calendar(save) {
  submit = save
  window.addEventListener('calendar-visible',()=>loadCalendar(!$('#hours').scrollTop))
  $('#weekView').onclick=()=>setView(false)
  $('#listView').onclick=()=>setView(true)
  $('#filter').oninput=()=>{ picked.clear(); agenda() }
  $('#multiple').onclick=()=>setView(true,!multiple)
  $('#selectAll').onclick=()=>{
    if (picked.size===visible.length) picked.clear()
    else visible.forEach(i=>picked.add(i.id))
    agenda()
  }
  $('#quoteItems').onclick=()=>quote(visible.filter(i=>picked.has(i.id)))
  $('#quoteItem').onclick=()=>quote([baseline])
  $('#removeItems').onclick=()=>remove(visible.filter(i=>picked.has(i.id)))
  $('#deleteItem').onclick=()=>remove([baseline])
  $('#copyItem').onclick=()=>createAt(focus,0,baseline)
  $('#monthTitle').onclick = () => {
    $('#days').hidden = !$('#days').hidden
    $('#monthTitle').setAttribute('aria-expanded',!$('#days').hidden)
    month()
  }
  $('#today').onclick = () => choose(day(new Date(),0))
  for (const [key,delta] of [['prev',-1],['next',1]]) {
    $('#'+key+'Month').onclick = () => {
      const target = new Date(focus.getFullYear(),focus.getMonth()+delta+1,0)
      target.setDate(Math.min(focus.getDate(),target.getDate()))
      choose(target)
    }
    $('#'+key+'Week').onclick = () => choose(day(focus,delta*7))
  }
  $('#hideItem').onclick = () => protect(dirtyItem(),()=>edit(null))
  $('#undo').onclick = () => edit(items.find(i=>i.id===selected))
  editor.oninput = update
  editor.onchange = e => {
    if (e.target.id==='attending') {
      $('#busy').checked=e.target.checked
      participants(participantDraft ?? baseline.person_ids)
    } else if (e.target.closest('#participants')) {
      participantDraft = checked()
      participants(participantDraft)
    }
    update()
  }
  editor.onsubmit = async e => {
    e.preventDefault()
    if (!dirtyItem() || saving) return
    const patch = changes()
    lock(true)
    $('#itemInfo').textContent = '正在保存…'
    const creating=!selected
    const outcome = await submit(creating?{operation:'create',...patch}:{item:selected,...patch})
    lock(false)
    if (outcome.state === 'saved') {
      const item = outcome.result.item
      edit(creating?null:item)
      if (creating) notice('已创建「'+item.title+'」'+(outcome.result.conflicts.length?' · 注意时间重叠':''))
      focus = new Date(item.start)
      await loadCalendar(true)
      if (selected===item.id && !dirtyItem()) $('#itemInfo').textContent = '已保存'+(outcome.result.conflicts.length?' · 注意时间重叠':'')
    } else {
      $('#itemInfo').textContent = outcome.reason || '结果未确认，请先核对。'
    }
  }
}


function quote(rows) {
  const input=$('#chat textarea')
  const refs=rows.map(i=>'「'+i.title+'」（日程 ID '+i.id+'）').join('、')
  if (input.value.length+refs.length+1>input.maxLength) return notice('引用过长，请减少选中的日程。')
  input.value=refs+' '+input.value
  if (innerWidth<=830) $('#closeData').click()
  input.dispatchEvent(new Event('input'))
  input.focus()
  input.setSelectionRange(input.value.length,input.value.length)
}

export function showSchedule() {
  if (!$('aside').offsetWidth) $('#openData').click()
  if ($('#schedule').hidden) $('#scheduleTab').click()
}
export function locate(id) {
  showSchedule()
  if (saving) return notice('请等待保存完成后再定位。')
  protect(dirtyItem(),async ()=>{
    const seq=++revision
    try {
      const item=await read('/items/'+id)
      if (seq!==revision || saving || dirtyItem()) return
      if (!item) return notice('这项日程已删除，聊天中保留的是当时的记录。')
      listing=multiple=false
      picked.clear()
      focus=new Date(item.start)
      edit(item)
      await loadCalendar()
      const slot=document.querySelector('.event[data-id="'+id+'"]')
      if (selected===id && slot) $('#hours').scrollTop=Math.max(0,slot.offsetTop-45)
    } catch {
      notice('暂时无法定位，请稍后重试。')
    }
  })
}
