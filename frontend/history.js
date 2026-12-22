import {$, el, button, post, read, ask, popup} from './ui.js'

export const titleOf = s => s.title || s.turns[0]?.message || '新聊天'
const busy = s => s.turns.some(t=>t.running || t.lost || t.phase==='queued')
const latest = s => s.turns.at(-1)?.id ?? Infinity

export function sidebar(sessions, select, create) {
  const list = $('#sessions'), query = $('#query'), picked = new Set()
  let current, managing = false, visible = []
  function mode(on) {
    managing = on
    picked.clear()
    $('#manage').textContent = on ? '取消' : '管理'
    $('#sessionBatch').hidden = !on
    draw()
  }
  async function change(rows, action) {
    const s = rows[0]
    let title
    if (action==='rename') {
      title = await ask('重命名聊天','请输入新的聊天标题。','保存',titleOf(s).slice(0,100))
      if (!title) return
    }
    if (action==='delete') {
      const what = rows.length===1 ? '「'+titleOf(s).slice(0,40)+'」' : rows.length+' 个聊天'
      if (!await ask('删除'+what+'？','将从历史记录中移除，已创建的日程和人物不受影响。','删除')) return
    }
    try {
      await read('/sessions',post({sessions:rows.map(s=>s.id),action,title},'PATCH'))
    } catch {
      alert('操作未确认，请检查会话是否仍在执行，刷新后重试。')
      return
    }
    if (action==='delete') {
      for (const row of rows) sessions.delete(row.id)
      if (!sessions.has(current.id)) select(create())
      mode(false)
    } else {
      if (title) s.title = title
      else s.pinned = action==='pin'
      $('#title').textContent=titleOf(current)
      draw()
    }
  }
  function options(s, anchor) {
    const menu = $('#options')
    const option = (label,action,cls) => button(label,()=>{
      menu.hidePopover()
      change([s],action)
    },cls)
    const remove = option('删除','delete','danger')
    remove.disabled = busy(s)
    if (remove.disabled) remove.title='请先处理未完成的消息'
    menu.replaceChildren(option('重命名','rename'),s.pinned ? option('取消置顶','unpin') : option('置顶','pin'),remove)
    popup(menu,anchor)
  }
  function counts() {
    $('#removeSessions').disabled = !picked.size
    $('#removeSessions').textContent = '删除 ('+picked.size+')'
    const all = visible.filter(s=>!busy(s))
    $('#pickAll').disabled = !all.length
    $('#pickAll').textContent = all.length && picked.size===all.length ? '取消全选' : '全选'
  }
  function draw(s=current) {
    current=s
    const filter=query.value.trim().toLowerCase()
    visible=[...sessions.values()].filter(s=>s.turns.length && (!filter ||
      titleOf(s).toLowerCase().includes(filter) || s.turns.some(t=>(t.message+' '+(t.answer||'')).toLowerCase().includes(filter))))
      .sort((a,b)=>latest(b)-latest(a))
    const hasPins=visible.some(s=>s.pinned)
    $('.historyBar h2').textContent=filter?'搜索结果':hasPins?'聊天':'最近聊天'
    list.replaceChildren()
    for (const pinned of [true,false]) {
      const group=visible.filter(s=>!!s.pinned===pinned)
      if (!group.length) continue
      if (hasPins) list.append(el('h3',pinned?'置顶':'最近聊天'))
      for (const s of group) {
        const row=el('div',null,'conversation')
        row.classList.toggle('active',current===s)
        const title=titleOf(s)
        if (managing) {
          const label=el('label'), box=el('input')
          box.type='checkbox'
          box.disabled=busy(s)
          if (box.disabled) picked.delete(s)
          box.checked=picked.has(s)
          box.onchange=()=>{
            if (box.checked) picked.add(s)
            else picked.delete(s)
            counts()
          }
          label.append(box,el('span',title,'ellipsis'))
          row.append(label)
        } else {
          const link=button('',()=>select(s),'sessionLink')
          link.title=title
          link.setAttribute('aria-current',s===current)
          link.append(el('span',title,'ellipsis'))
          if (busy(s) || s.unread) link.append(el('small',busy(s)?'处理中':'已完成'))
          const more=button('•••',e=>options(s,e.currentTarget),'more')
          more.setAttribute('aria-label','管理「'+title+'」')
          row.append(link,more)
        }
        list.append(row)
      }
    }
    if (!visible.length) list.append(el('p',filter?'没有匹配的聊天':'暂无聊天记录','mut'))
    counts()
  }
  query.oninput=()=>{ picked.clear(); draw() }
  $('#manage').onclick=()=>mode(!managing)
  $('#pickAll').onclick=()=>{
    const all=visible.filter(s=>!busy(s))
    if (picked.size===all.length) picked.clear()
    else all.forEach(s=>picked.add(s))
    draw()
  }
  $('#removeSessions').onclick=()=>change([...picked],'delete')
  $('#new').onclick=()=>{ query.value=''; mode(false); select(create()) }
  return draw
}
