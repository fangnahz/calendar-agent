export const $ = selector => document.querySelector(selector)
export function el(tag, text, cls) {
  const node = document.createElement(tag)
  if (text != null) node.textContent = text
  if (cls) node.className = cls
  return node
}
export function button(text, fn, cls) {
  const node = el('button', text, cls)
  node.type = 'button'
  node.onclick = fn
  return node
}
export function icon(id) {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg')
  svg.setAttribute('aria-hidden','true')
  const use = document.createElementNS(svg.namespaceURI,'use')
  use.setAttribute('href','#'+id)
  svg.append(use)
  return svg
}

export function post(body, method = 'POST') {
  return {method, headers: {'Content-Type': 'application/json'}, body: JSON.stringify(body)}
}
export async function read(url, options) {
  const response = await fetch(url, {cache:'no-store', signal:AbortSignal.timeout(15000), ...options})
  if (!response.ok) throw Error()
  return response.json()
}
const checking = new Map()
export function check(key, stop = false) {
  if (checking.has(key)) return checking.get(key)
  if (stop && !confirm('如果服务尚未登记此请求，将永久终止它，迟到的提交也不会执行。已登记的操作只核对结果。继续吗？')) return
  const url = '/requests/' + encodeURIComponent(key)
  const job = (stop ? read(url + '/stop', post({})) : read(url))
    .catch(() => ({state:'unknown'})).finally(() => checking.delete(key))
  checking.set(key, job)
  return job
}
export function protect(dirty, action) {
  if (!dirty) return action()
  const dialog = $('#discard')
  dialog.returnValue = 'keep'
  dialog.onclose = () => { if (dialog.returnValue === 'drop') action() }
  dialog.showModal()
}
export function remember(key, value) {
  try {
    if (value === null) localStorage.removeItem(key)
    else localStorage.setItem(key, JSON.stringify(value))
    return true
  } catch { return false }
}
export function recall(key) {
  try { return JSON.parse(localStorage.getItem(key)) } catch { return null }
}
export function pendingKeys(prefix) {
  try { return Object.keys(localStorage).filter(k => k.startsWith(prefix)) } catch { return [] }
}

export function layout() {
  const body = document.body
  const defaults = {left:.18, right:.50, collapsed:false}
  let layout = recall('calendar.layout') || {...defaults}
  const clamp = (n, low, high) => Math.min(Math.max(n, low), high)
  function apply() {
    const w = Math.max(1081, innerWidth)
    const l = layout.collapsed ? 0 : clamp(layout.left*w, 192, Math.min(w*.3, w-820))
    const r = clamp(layout.right*w, 470, Math.min(w*.6, w-l-350))
    body.classList.toggle('collapsed', layout.collapsed)
    body.classList.toggle('dataClosed', !!layout.dataClosed)
    body.style.setProperty('--left', l+'px')
    body.style.setProperty('--right', r+'px')
    for (const [target,value] of [['leftSplit',l],['rightSplit',r]]) {
      $('#'+target).setAttribute('aria-valuenow',Math.round(value/w*100))
    }
    $('#collapse').setAttribute('aria-expanded', !layout.collapsed)
  }
  function persist() { remember('calendar.layout', layout) }
  for (const side of ['left','right']) {
    const handle = $('#'+side+'Split')
    function move(x) {
      const w = innerWidth
      if (side === 'left') layout.left = clamp(x,192,Math.min(w*.3,w-820,w-350-$('aside').offsetWidth))/w
      else layout.right = clamp(w-x,470,Math.min(w*.6,w-350-$('nav').offsetWidth))/w
      apply()
    }
    handle.onpointerdown = e => {
      e.preventDefault()
      handle.setPointerCapture(e.pointerId)
      handle.onpointermove = e => move(e.clientX)
    }
    handle.onlostpointercapture = () => { handle.onpointermove = null; persist() }
    handle.onkeydown = e => {
      if (!['ArrowLeft','ArrowRight'].includes(e.key)) return
      e.preventDefault()
      move(handle.getBoundingClientRect().left + 4 + (e.key === 'ArrowLeft' ? -20 : 20))
      persist()
    }
  }
  const themeButton = $('#theme')
  function theme(light) {
    body.classList.toggle('light', light)
    themeButton.replaceChildren(icon(light ? 'moon' : 'sun'))
    themeButton.title = light ? '切换到深色模式' : '切换到浅色模式'
    themeButton.setAttribute('aria-label', themeButton.title)
  }
  theme(!!recall('calendar.light'))
  themeButton.onclick = () => {
    theme(!body.classList.contains('light'))
    remember('calendar.light', body.classList.contains('light'))
  }
  function drawer(which) {
    $('nav').classList.toggle('drawer', which === 'nav')
    $('aside').classList.toggle('drawer', which === 'aside')
    $('#shade').hidden = !which
  }
  $('#collapse').onclick = () => {
    if (innerWidth <= 1080) return drawer('nav')
    layout.collapsed = !layout.collapsed
    if (!layout.collapsed) layout.left=defaults.left
    apply()
    persist()
  }
  function data(open) {
    if (innerWidth<=830) drawer(open?'aside':null)
    else {
      layout.dataClosed=!open
      if (open) layout.right=defaults.right
      apply()
      persist()
    }
    if (open) window.dispatchEvent(new Event('calendar-visible'))
  }
  $('#openData').onclick = () => data(true)
  $('#closeData').onclick = () => data(false)
  $('#shade').onclick = () => drawer()
  $('#fold').onclick = () => innerWidth<=1080 ? drawer() : $('#collapse').click()
  $('nav').addEventListener('click', e => { if (e.target.closest('#new,.sessionLink')) drawer() })
  document.addEventListener('keydown', e => { if (e.key === 'Escape') drawer() })
  window.addEventListener('resize', () => { apply(); drawer() })
  apply()
}

export function popup(menu, anchor) {
  const rect = anchor.getBoundingClientRect()
  menu.showPopover()
  menu.style.left = Math.max(8, Math.min(rect.right-20,innerWidth-menu.offsetWidth-8))+'px'
  menu.style.top = Math.max(8, Math.min(rect.bottom,innerHeight-menu.offsetHeight-8))+'px'
  menu.querySelector('button')?.focus()
}

export function ask(title, description, action, initial=null, multiline=false) {
  const field = multiline ? $('#question textarea') : $('#question input')
  $('#question input').hidden = multiline
  $('#question textarea').hidden = !multiline
  const dialog = $('#question'), submit = $('#question [type=submit]')
  $('#question h2').textContent = title
  $('#question p').textContent = description
  field.hidden = initial===null
  field.value = initial ?? ''
  submit.textContent = action
  submit.className = field.hidden ? 'destructive' : 'primary'
  dialog.returnValue = ''
  $('#question [type=button]').onclick = () => dialog.close()
  $('#question form').onsubmit = e => {
    e.preventDefault()
    if (field.hidden || field.value.trim()) dialog.close('ok')
  }
  dialog.showModal()
  if (!field.hidden) { field.focus(); field.select() }
  return new Promise(resolve => {
    dialog.onclose = () => {
      resolve(dialog.returnValue==='ok' && (field.hidden || field.value.trim()))
      field.value = ''
    }
  })
}
