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

function history() {
  const nav = $('#sessions')
  nav.replaceChildren()
  for (const s of [...sessions.values()].reverse()) {
    if (!s.turns.length) continue
    const row = button('',()=>select(s))
    row.setAttribute('aria-pressed',s===current)
    row.append(icon('bubble'),el('span',s.turns[0].message,'ellipsis'))
    if (s.turns.some(t=>t.running)) row.append(el('small','执行中'))
    else if (s.unread) row.append(el('small','已完成'))
    nav.append(row)
  }
}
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

function plot(trace,active) {
  const nodes = trace.filter(([k])=>['model','tool','program'].includes(k))
  const svg = document.createElementNS('http://www.w3.org/2000/svg','svg')
  svg.setAttribute('aria-hidden','true')
  const positions = nodes.map(([k],i)=>[5+i*18,k==='tool'?5:k==='program'?11:15])
  svg.setAttribute('viewBox','0 0 '+(positions.length*18-8)+' 22')
  function draw(tag,attrs) {
    const node = document.createElementNS(svg.namespaceURI,tag)
    for (const [k,v] of Object.entries(attrs)) node.setAttribute(k,v)
    svg.append(node)
  }
  draw('polyline',{points:positions.map(p=>p.join(',')).join(' ')})
  positions.forEach(([cx,cy],i)=>{
    const last = i===positions.length-1
    draw('circle',{cx,cy,r:last?3.5:2.4,fill:'currentColor'})
    if (active && last) draw('circle',{cx,cy,r:3,class:'pulse'})
  })
  return svg
}
function execution(t) {
  const trace=t.trace||[]
  const n = kind=>trace.filter(([k])=>k===kind).length
  const d=el('details',null,'track')
  d.open=t.open ?? true
  d.ontoggle=()=>{if (d.isConnected) t.open=d.open}
  const summary=el('summary')
  let label = t.status || (t.answer?'已答复':'正在处理')
  if (t.phase==='stopped') label='执行未完成'
  if (t.phase==='interrupted') label='已中断'
  if (t.running) label=t.steps?.at(-1) || '正在处理'
  if (t.lost) label=t.checkState==='running'?'执行中 · 连接已断开':'状态待核对'
  summary.append(el('b','SSE'))
  if (trace.length) summary.append(plot(trace,t.running && !t.lost && trace.at(-1)[0]!=='result'))
  summary.append(el('span',label))
  const counts = (t.lost || t.disconnected?'已记录 · ':'')+'模型 '+n('model')+' / 工具 '+n('tool')
  if (trace.length) summary.append(el('small',counts))
  const list=el('ol')
  const titles={model:'模型',program:'程序答复',tool:'开始工具',error:'失败',result:'工具结果',note:'说明'}
  for (const [kind,text] of trace) list.append(el('li',titles[kind]+' · '+text))
  if (!trace.length) for (const step of t.steps || []) list.append(el('li',step))
  d.append(summary)
  if (t.merged>1) summary.append(el('small','合并 '+t.merged+' 条输入'))
  d.append(list)
  return d
}

function chart(plan,saved) {
  const node=el('div',null,'chart')
  node.append(el('b',plan.comparison?'时间比较 · 当前快照':saved?'已保存 · 时间重叠':'假设预览 · 未提交'))
  const rows=[]
  if (plan.comparison) {
    for (const item of plan.comparison) rows.push(['日程',item,''])
  } else {
    if (plan.before) rows.push(['原安排',plan.before,''])
    rows.push([saved?'已安排':'假设',plan.item,saved?'':'proposal'])
    for (const item of plan.conflicts) rows.push(['重叠',item,'other'])
  }
  const time = value=>new Date(value).getTime()
  const start=Math.min(...rows.map(([,i])=>time(i.start)))
  const end=Math.max(...rows.map(([,i])=>time(i.end)))
  const pct=v=>100*v/(end-start)+'%'
  for (const [label,item,cls] of rows) {
    const bar=el('div',null,'bar'), segment=el('i',null,cls)
    const x=time(item.start), y=time(item.end)
    const format=s=>s.slice(5).replace('T',' ')
    const range=format(item.start)+' – '+(item.end.slice(0,10)===item.start.slice(0,10)?item.end.slice(11):format(item.end))
    node.append(el('p',label+' · '+item.title+'  '+range),bar)
    Object.assign(segment.style,{left:pct(x-start),width:pct(y-x)})
    bar.append(segment)
    const others = plan.comparison || (item===plan.item ? plan.conflicts : [plan.item])
    if (item!==plan.before) for (const other of others) {
      if (item===other) continue
      const a=Math.max(x,time(other.start)), b=Math.min(y,time(other.end))
      if (b<=a) continue
      const stripe=el('i',null,'stripe')
      Object.assign(stripe.style,{left:pct(a-start),width:pct(b-a)})
      bar.append(stripe)
      if (item!==plan.item && (!plan.comparison || item.id<other.id)) node.append(el('small','重叠 '+(b-a)/60000+' 分钟'))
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
  if (t.charts && !t.running) for (const data of t.charts) article.append(chart(data,t.saved))
  if (t.phase==='done' && t.answer && !t.running && !t.lost && !t.warning) {
    const failed=['执行失败','模型未返回答复','未执行'].includes(t.status) || t.status?.includes('未收全')
    article.append(el('small',failed ? t.status : '✓ 回复完成',failed ? 'incomplete' : 'complete'))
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
  history()
  $('#title').textContent=turns[0]?.message || '新会话'
  log.replaceChildren()
  if (!turns.length) {
    const welcome=el('div')
    welcome.id='welcome'
    welcome.append(icon('star','logo'),el('h2','今天，想怎么安排？'),el('p','告诉我时间和要做的事，也可以先比较几种安排，再决定是否改期。'))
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
  $('#chips').replaceChildren(...(turns.length ? ['明天有什么安排？','查看人物名单'] :
    ['今天的安排','本周哪天最忙？','创建一个人']).map(text=>button(text,()=>{
      input.value=text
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
      const r=outcome.result
      const target=r.person || r.item || r.before
      const text=r.action==='delete'?'已删除':r.action==='merge'?'已合并':r.before?'已修改':'已创建'
      if (!t.answer && r.people) {
        t.answer='已创建 '+r.people.length+' 位人物\n'+r.people.map(p=>p.name+'（ID '+p.id+'）').join('\n')
      }
      if (!t.answer) t.answer=text+(target.name||target.title)+'（ID '+target.id+'）'
      if (!t.received) t.warning=text+' · 答复未收全，已核实原结果。'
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
$('#new').onclick=()=>select(createSession())

async function boot() {
  layout()
  dataPanel()
  try {
    const rows=await read('/sessions')
    for (const [id,turns] of Object.entries(rows)) {
      const s=createSession(id)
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
