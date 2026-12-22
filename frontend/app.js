import {locate, restore, showSchedule} from './calendar.js'
import {sidebar, titleOf} from './history.js'
import {$, el, button, icon, layout, check, read, post, remember, recall, pendingKeys} from './ui.js'
import {dataPanel, refresh} from './data.js'

const sessions = new Map()
const input = $('#chat textarea'), send = $('#chat button'), log = $('main')
const prefix = 'calendar.chat.'
let current
const createSession = (id=crypto.randomUUID()) => {
  if (!sessions.has(id)) sessions.set(id,{id,turns:[],draft:'',unread:false})
  return sessions.get(id)
}

const history = sidebar(sessions,select,createSession)
function select(s) {
  if (current) current.draft = input.value
  current = s
  s.unread = false
  input.value = s.draft
  $('#chatInfo').textContent=''
  show()
  input.focus()
  for (const turn of s.turns) {
    if (turn.lost && !turn.checking) verify(turn)
  }
}

const tools = {
  recall_memory:'读取记忆', remember:'记录记忆', forget:'遗忘记忆', query_database:'分析日历数据', availability:'查询空闲时段', search_schedule:'查询日程', compare_schedule:'比较日程',
  save_schedule:'保存日程', delete_schedule:'删除日程', history:'查询变更记录',
  list_people:'查询人物', create_person:'添加人物', create_people:'批量添加人物', update_person:'修改人物', merge_people:'合并人物'
}
function execution(t) {
  const trace=t.trace || []
  const d=el('details',null,'track')
  d.open=!!t.open
  d.ontoggle=()=>{ if (d.isConnected) t.open=d.open }
  const summary=el('summary')
  let label='查看执行过程'
  if (t.running) {
    const [kind,name]=trace.at(-1) || []
    label=kind==='tool'?'正在'+(tools[name] || '调用工具')+'…':
      kind==='result'?'正在整理结果…':'正在思考…'
    summary.className='working'
  }
  if (t.phase==='stopped') label='执行未完成'
  if (t.phase==='interrupted') label='已中断'
  if (t.lost) label=t.checkState==='running'?'执行中 · 连接已断开':'状态待核对'
  summary.append(el('span',label))
  const list=el('ol')
  const titles={program:'程序答复',error:'执行失败',result:'工具结果',note:'说明'}
  for (const [kind,text] of trace) {
    const desc=kind==='model'?'调用大模型':kind==='tool'?(tools[text]||'调用工具')+' · '+text:
      (titles[kind]||kind)+' · '+text
    list.append(el('li',desc))
  }
  if (!trace.length) for (const step of t.steps || []) list.append(el('li',step))
  if (t.merged>1) list.prepend(el('li','合并 '+t.merged+' 条输入'))
  d.append(summary,list)
  return d
}

function chart(plan) {
  const node=el('div',null,'chart')
  node.append(el('b',plan.comparison?'时间比较 · 当前快照':'已保存 · 时间冲突'))
  const rows=plan.comparison || [plan.item,...plan.conflicts]
  const time = value=>new Date(value).getTime()
  const start=Math.min(...rows.map(i=>time(i.start)))
  const end=Math.max(...rows.map(i=>time(i.end)))
  const pct=v=>100*v/(end-start)+'%'
  const format=s=>s.slice(5).replace('T',' ')
  const range=(a,b)=>format(a)+' – '+(b.slice(0,10)===a.slice(0,10)?b.slice(11):format(b))
  for (const item of rows) {
    const cls=plan.comparison || item===plan.item ? '' : 'other'
    const label=plan.comparison?'日程':item===plan.item?'已保存':'冲突'

    const bar=el('div',null,'bar'), segment=el('i',null,cls)
    const x=time(item.start), y=time(item.end)
    node.append(el('p',label+' · '+item.title+(item.attending===false?' · 我不参加':'')+(item.busy===false?' · 空闲':'')+'  '+range(item.start,item.end)),bar)
    Object.assign(segment.style,{left:pct(x-start),width:pct(y-x)})
    bar.append(segment)
    const others = plan.comparison || (item===plan.item ? plan.conflicts : [plan.item])
    for (const other of others) {
      if (item===other || item.busy===false || other.busy===false) continue
      const a=Math.max(x,time(other.start)), b=Math.min(y,time(other.end))
      if (b<=a) continue
      const stripe=el('i',null,'stripe')
      Object.assign(stripe.style,{left:pct(a-start),width:pct(b-a)})
      bar.append(stripe)
      if (item!==plan.item && (!plan.comparison || item.id<other.id)) {
        const from=x>=time(other.start)?item.start:other.start
        const to=y<=time(other.end)?item.end:other.end
        node.append(el('small','重叠 '+(b-a)/60000+' 分钟 · '+range(from,to)))
      }
    }
  }
  return node
}

function content(t) {
  const article=el('article')
  if (['queued','cancelled','merged'].includes(t.phase)) {
    const text={queued:'等待上一轮结果',cancelled:'已取消执行',merged:'已合并到下一轮'}
    article.append(el('small',text[t.phase]))
    return article
  }
  article.append(execution(t))
  if (t.answer) {
    const p=el('p')
    t.answer.split('**').forEach((s,i)=>p.append(i%2?el('strong',s):s))
    article.append(p)
  }
  // 旧消息可能把保存前的预览也放进了 charts。
  const charts=(t.charts || []).filter(c=>c.comparison || (c.action==='schedule' && c.conflicts?.length))
  if (!t.running) for (const data of charts) article.append(chart(data))
  if (t.phase==='done' && t.answer && !t.running && !t.lost && !t.warning) {
    const failed=['执行失败','模型未返回答复','未执行'].includes(t.status) || t.status?.includes('未收全')
    if (failed) article.append(el('small',t.status,'incomplete'))
    else if (t.deleted && t.request) {
      article.append(button('撤销删除',()=>{ showSchedule(); restore(t.request) },'chip'))
    } else {
      const refs=charts.length ? charts.flatMap(c=>c.comparison || [c.item,...c.conflicts]) : t.references
      if (refs?.length) {
        const links=el('div',null,'references')
        const unique=new Map(refs.map(i=>[i.id,i]))
        for (const item of unique.values()) {
          const link=button('查看日程 · '+item.title,()=>locate(item.id),'chip')
          link.prepend(icon('calIcon'))
          links.append(link)
        }
        article.append(links)
      }
    }
  }
  if (t.disconnected && !t.lost && !t.warning) article.append(el('small','连接曾中断 · '+(t.answer?'已取得答复':'未收到答复')))
  if (t.warning) article.append(el('div',t.warning,'warn'))
  if (t.lost) {
    const msg=el('div', t.checkState==='running'?'等待原请求完成，请勿重复提交。':'结果待核对，请勿重复提交。','warn')
    msg.append(button('核对结果',()=>verify(t)))
    if (t.checkState!=='running') msg.append(button('核对并终止未登记请求',()=>verify(t,true)))
    article.append(msg)
  }
  return article
}

function show() {
  if (!current) return
  const turns=current.turns
  $('#center').classList.toggle('empty',!turns.length)
  history(current)
  $('#title').textContent=titleOf(current)
  log.replaceChildren()
  if (!turns.length) {
    const welcome=el('div')
    welcome.id='welcome'
    welcome.append(el('h2','今天，想怎么安排？'))
    log.append(welcome)
  }
  for (const t of turns) log.append(el('p',t.message,'user'),content(t))
  const paused=turns.some(t=>t.phase==='queued') && !turns.some(t=>t.running)
  if (paused) {
    const row=el('div','暂存消息尚未执行。','warn')
    row.append(button('继续执行',()=>resume(false)),button('取消执行',()=>resume(true)))
    log.append(row)
  }
  send.disabled=paused || turns.some(t=>t.lost || t.sending)
  input.placeholder=turns.some(t=>t.running)?'可以继续补充或更正…':'询问日程，或告诉我想做什么…'
  $('#chips').replaceChildren(...(turns.length ? [] :
    ['今天的安排','本周哪天最忙？','找个空闲时间']).map(text=>button(text,()=>{
      input.setRangeText(text,input.selectionStart,input.selectionEnd,'end')
      input.oninput()
      input.focus()
    },'chip')))
  log.scrollTop=log.scrollHeight
}
function render(s,finished=false) {
  if (s===current) show()
  else {
    if (finished) s.unread=true
    history()
  }
}

function upsert(s,row) {
  let t=s.turns.find(t=>row.request ? t.request===row.request : t.id===row.id)
  if (!t) { t={}; s.turns.push(t) }
  if (!t.streaming) Object.assign(t,row)
  return t
}

function waitFor(s,t) {
  if (!t.streaming) receive(s,t,'/turns/'+t.id+'/events',{cache:'no-store'})
}
async function sync(s) {
  const rows=(await read('/sessions'))[s.id]||[]
  for (const row of rows) {
    const t=upsert(s,row)
    if (t.running) waitFor(s,t)
  }
  render(s)
}
async function verify(t,stop=false) {
  if (t.checking) return
  const task=check(t.request,stop)
  if (!task) return
  t.checking=true
  const s=sessions.get(t.session)
  try {
    const outcome=await task
    t.checkState=outcome.state
    if (outcome.state==='unknown') return
    if (outcome.state==='saved') {
      t.saved=true
      refresh()
    }
    await sync(s)
    if (t.running) { t.lost=false; return }
    if (outcome.state==='saved') {
      const results=outcome.result.results || [outcome.result]
      if (!t.answer) t.answer=results.map(r=>{
        if (r.people) return '已创建 '+r.people.length+' 位人物\n'+r.people.map(p=>p.name+'（ID '+p.id+'）').join('\n')
        const target=r.person || r.item || r.before
        const text=r.action==='delete'?'已删除':r.action==='merge'?'已合并':r.before?'已修改':'已创建'
        return text+(target.name||target.title)+'（ID '+target.id+'）'
      }).join('\n')
      if (!t.received) t.warning='已保存 · 答复未收全，已核实原结果。请核对剩余任务。'
    } else if (!t.answer && outcome.state==='absent') {
      t.warning=outcome.reason || '已确认未写入'
      if (!t.phase) t.phase='stopped'
    }
    t.lost=false
    remember(prefix+t.request,null)
  } catch {
    t.lost=true
  } finally {
    t.checking=false
    render(s)
  }
}

async function receive(s,t,url,options) {
  t.streaming=true
  t.sending=options.method==='POST'
  render(s)
  try {
    const response=await fetch(url,options)
    if (!response.ok) {
      if (response.status===409 || response.status===422) {
        t.answer='未发送，请先核对会话和输入。'
        t.running=false
        remember(prefix+t.request,null)
        return
      }
      throw Error()
    }
    t.sending=false
    render(s)
    let buffer=''
    for await (const chunk of response.body.pipeThrough(new TextDecoderStream())) {
      const frames=(buffer+chunk).split('\n\n')
      buffer=frames.pop()
      for (const frame of frames) {
        const data=JSON.parse(frame.slice(6))
        if (data.turn) {
          Object.assign(t,data.turn)
          if (t.saved) refresh()
        }
        if (data.meta) {
          if (t.trace && t.trace.length >= data.meta.trace.length && !data.answer) continue
          Object.assign(t,data.meta)
        }
        if (data.step) t.steps.push(data.step)
        if (data.warning) t.warning=data.warning
        if (data.interrupted) Object.assign(t,{phase:'interrupted',running:false})
        if (data.answer) {
          Object.assign(t,{answer:data.answer,received:true,phase:'done',running:false})
          if (t.saved) refresh()
        }
        render(s)
      }
    }
    if (t.running) throw Error()
    remember(prefix+t.request,null)
  } catch {
    t.disconnected=true
    t.running=false
    if (!t.received && t.phase!=='interrupted') t.lost=true
    else remember(prefix+t.request,null)
  } finally {
    t.streaming=t.sending=false
    render(s,!!t.answer)
  }
  if (t.lost && options.method==='POST') await verify(t)
  if (s.turns.some(r=>r.phase==='queued') && !s.turns.some(r=>r.running)) {
    try { await sync(s) } catch { $('#chatInfo').textContent='暂存消息状态待核对。' }
  }
}

async function resume(cancel) {
  const s=current
  const url='/sessions/'+s.id+'/pending?cancel='+cancel
  const t=s.turns.filter(t=>t.phase==='queued').at(-1)
  try {
    if (cancel) await read(url,post({}))
    else {
      t.running=true
      t.phase='running'
      await receive(s,t,url,post({}))
    }
    await sync(s)
  } catch { $('#chatInfo').textContent='请核对上一轮结果后再继续。' }
}

$('#chat').onsubmit=e=>{
  e.preventDefault()
  const message=input.value.trim()
  if (!message || send.disabled) return
  const payload={session:current.id,request:crypto.randomUUID(),message}
  if (!remember(prefix+payload.request,payload)) {
    $('#chatInfo').textContent='无法保存核对凭据，请允许浏览器本地存储。'
    return
  }
  const t={...payload,running:true,steps:[]}
  current.turns.push(t)
  input.value=current.draft=''
  input.style.height=''
  input.focus()
  receive(current,t,'/chat',post(payload))
}
input.onkeydown=e=>{
  if (e.key==='Enter' && !e.isComposing && !e.shiftKey) {
    e.preventDefault()
    $('#chat').requestSubmit()
  }
}
input.oninput=()=>{
  input.style.height='auto'
  input.style.height=input.scrollHeight+'px'
}


async function boot() {
  layout()
  dataPanel(request=>{
    for (const session of sessions.values()) {
      const index = session.turns.findIndex(t=>t.request===request)
      if (index<0) continue
      select(session)
      log.querySelectorAll('.user')[index]?.scrollIntoView({block:'center'})
      return true
    }
    return false
  })
  try {
    const rows=await read('/sessions')
    for (const [id,turns] of Object.entries(rows)) {
      const s=createSession(id)
      s.title=turns[0]?.title
      s.pinned=turns[0]?.pinned
      for (const row of turns) {
        const t=upsert(s,row)
        if (t.running) waitFor(s,t)
        if (t.phase==='stopped' && t.request) t.lost=true
      }
    }
    for (const key of pendingKeys(prefix)) {
      const record=recall(key)
      if (!record?.session) continue
      const s=createSession(record.session)
      let t=s.turns.find(t=>t.request===record.request)
      if (!t) t=upsert(s,{...record,steps:[]})
      t.lost=!t.running
      t.disconnected=true
    }
    input.disabled=$('#new').disabled=false
    select([...sessions.values()].at(-1)||createSession())
    for (const s of sessions.values()) if (s!==current) {
      for (const t of s.turns) if (t.lost) verify(t)
    }
  } catch {
    $('#chatInfo').replaceChildren('会话加载失败。',button('重新读取',()=>location.reload()))
  }
}
boot()
