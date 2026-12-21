import {$, el, button, read, protect} from './ui.js'

const pad = n => String(n).padStart(2,'0')
const date = d => d.getFullYear()+'-'+pad(d.getMonth()+1)+'-'+pad(d.getDate())
const day = (d,n) => new Date(d.getFullYear(),d.getMonth(),d.getDate()+n)
const monday = d => day(d, -(d.getDay()+6)%7)
const minutes = t => Number(t.slice(11,13))*60+Number(t.slice(14))
const percent = minutes => (minutes/1440*100)+'%'
const weekdays = '一二三四五六日'
let focus = day(new Date(),0), items = [], revision = 0, selected, baseline
let people = [], saving = false, submit, participantDraft
const editor = $('#editor')
const fields = ['title','location','start','end']

function choose(d) {
  if (saving) return
  protect(dirtyItem(), () => {
    edit(null)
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
    for (const p of active) markOverlap(col,part.start,Math.min(part.end,p.end))
  }
  for (const {item,start,end,lane,group} of parts) {
    const node = button(item.title, () => {
      if (selected === item.id || saving) return
      protect(dirtyItem(), () => edit(item))
    }, 'event')
    node.dataset.id = item.id
    node.classList.toggle('selected', item.id === selected)
    node.title = item.title+' · '+item.start.replace('T',' ')+' 至 '+item.end.replace('T',' ')
    node.setAttribute('aria-label',node.title)
    node.append(el('small',start ? item.start.slice(11) : '00:00'))
    Object.assign(node.style,{top:percent(start),height:'max(5px,'+percent(end-start)+')',
      left:lane*100/group.width+'%',width:100/group.width+'%'})
    node.style.setProperty('--c',item.id%2 ? 'var(--a)' : 'var(--blue)')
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
function week() {
  const start = monday(focus), end = day(start,6)
  const heads = $('#heads'), grid = $('#grid')
  const ticks = el('div')
  for (let h=0;h<24;h++) ticks.append(el('div',pad(h)+':00','tick'))
  grid.replaceChildren(ticks)
  heads.replaceChildren(el('span'))
  const md = d => (d.getMonth()+1)+' 月 '+d.getDate()+' 日'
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
  const names = []
  for (const p of people) {
    const label = el('label'), input = el('input')
    input.type = 'checkbox'
    input.value = p.id
    input.checked = ids.includes(p.id)
    if (input.checked) names.push(p.name)
    label.append(input,p.name+' · '+p.id)
    area.append(label)
  }
  if (!people.length) area.textContent = '请先在人物页添加参与人'
  $('#participants summary').textContent = '参与人 · '+(names.join('、') || '未选择')
}
function checked() {
  return Array.from(editor.querySelectorAll(':checked'), n=>Number(n.value))
}
export function setPeople(rows) {
  people = rows
  if (selected && !saving) participants(participantDraft ?? baseline.person_ids)
}
function changes() {
  const patch = {}
  if (!selected) return patch
  for (const key of fields) {
    const value = editor.elements.namedItem(key).value
    if (value !== baseline[key]) patch[key] = value
  }
  if (participantDraft && String(participantDraft)!==String(baseline.person_ids)) patch.person_ids = participantDraft
  return patch
}
export function dirtyItem() { return Object.keys(changes()).length>0 }
function update() {
  $('#saveItem').disabled = saving || !dirtyItem()
  $('#itemInfo').textContent = dirtyItem() ? '未保存' : ''
}
function edit(item) {
  selected = item?.id
  editor.hidden = !item
  for (const n of document.querySelectorAll('.event')) n.classList.toggle('selected', Number(n.dataset.id)===selected)
  if (!item) return
  participantDraft = null
  baseline = {...item, person_ids:item.people.map(p=>p.id)}
  for (const name of fields) editor.elements.namedItem(name).value = item[name]
  $('#itemID').textContent = 'ID '+selected
  participants(baseline.person_ids)
  $('#participants').open = false
  update()
  const overlap = items.filter(i => i.id!==selected && i.start<item.end && i.end>item.start)
  if (overlap.length) $('#itemInfo').textContent = '与 '+overlap.map(i=>i.title).join('、')+' 时间重叠'
}
export function calendar(save) {
  submit = save
  $('#monthTitle').onclick = () => {
    $('#days').hidden = !$('#days').hidden
    $('#monthTitle').setAttribute('aria-expanded',!$('#days').hidden)
    month()
  }
  $('#today').onclick = () => choose(day(new Date(),0))
  for (const [key,delta] of [['prev',-1],['next',1]]) {
    $('#'+key+'Month').onclick = () => choose(new Date(focus.getFullYear(),focus.getMonth()+delta,1))
    $('#'+key+'Week').onclick = () => choose(day(focus,delta*7))
  }
  $('#hideItem').onclick = () => protect(dirtyItem(),()=>edit(null))
  $('#undo').onclick = () => edit(items.find(i=>i.id===selected))
  editor.oninput = update
  editor.onchange = e => {
    if (e.target.type==='checkbox') {
      participantDraft = checked()
      participants(participantDraft)
    }
    update()
  }
  editor.onsubmit = async e => {
    e.preventDefault()
    if (!dirtyItem() || saving) return
    const patch = changes()
    saving = true
    for (const input of editor.elements) input.disabled = true
    $('#itemInfo').textContent = '正在保存…'
    const outcome = await submit({item:selected, ...patch})
    saving = false
    for (const input of editor.elements) input.disabled = false
    if (outcome.state === 'saved') {
      const item = outcome.result.item
      edit(item)
      focus = new Date(item.start)
      await loadCalendar(true)
      if (selected===item.id && !dirtyItem()) $('#itemInfo').textContent = '已保存'+(outcome.result.conflicts.length?' · 注意时间重叠':'')
    } else {
      $('#itemInfo').textContent = outcome.reason || '结果未确认，请先核对。'
    }
  }
}
