// Drives an installed Chrome over the DevTools protocol with only what Node ships (22.4 or later).
// It downloads nothing, always uses a throwaway profile, and listens on loopback only.
import { spawn } from 'node:child_process'
import { existsSync } from 'node:fs'
import { mkdir, mkdtemp, readFile, rm, writeFile } from 'node:fs/promises'
import { tmpdir } from 'node:os'
import { dirname, join } from 'node:path'
import { setTimeout as sleep } from 'node:timers/promises'

const BINARIES = [
  process.env.CHROME_PATH,
  '/opt/google/chrome/chrome',
  '/usr/bin/google-chrome-stable',
  '/usr/bin/google-chrome',
  '/usr/bin/chromium',
]
const COMMON_FLAGS = [
  '--headless',
  '--remote-debugging-port=0',
  '--no-first-run',
  '--no-default-browser-check',
  '--disable-background-networking',
  '--disable-component-update',
  '--disable-default-apps',
  '--disable-extensions',
  '--disable-sync',
  '--metrics-recording-only',
  '--mute-audio',
  '--force-color-profile=srgb',
]
const MODIFIER = { Alt: 1, Control: 2, Meta: 4, Shift: 8 }
const KEYS = {
  Tab: { code: 'Tab', vk: 9 },
  Enter: { code: 'Enter', vk: 13, text: '\r' },
  Escape: { code: 'Escape', vk: 27 },
  Backspace: { code: 'Backspace', vk: 8 },
  Home: { code: 'Home', vk: 36 },
  End: { code: 'End', vk: 35 },
  PageUp: { code: 'PageUp', vk: 33 },
  PageDown: { code: 'PageDown', vk: 34 },
  ArrowLeft: { code: 'ArrowLeft', vk: 37 },
  ArrowUp: { code: 'ArrowUp', vk: 38 },
  ArrowRight: { code: 'ArrowRight', vk: 39 },
  ArrowDown: { code: 'ArrowDown', vk: 40 },
  ' ': { code: 'Space', vk: 32, text: ' ' },
  '+': { code: 'Equal', vk: 187, text: '+' },
  '-': { code: 'Minus', vk: 189, text: '-' },
  0: { code: 'Digit0', vk: 48, text: '0' },
}

export class Connection {
  #socket
  #nextId = 0
  #pending = new Map()
  #handlers = new Map()

  static open(url, timeout = 10_000) {
    return new Promise((resolve, reject) => {
      const socket = new WebSocket(url)
      const timer = setTimeout(() => {
        socket.close()
        reject(new Error(`the DevTools socket did not open within ${timeout} ms`))
      }, timeout)
      socket.addEventListener('open', () => {
        clearTimeout(timer)
        resolve(new Connection(socket))
      }, { once: true })
      socket.addEventListener('error', () => {
        clearTimeout(timer)
        reject(new Error('the DevTools socket failed to open'))
      }, { once: true })
    })
  }

  constructor(socket) {
    this.#socket = socket
    socket.addEventListener('message', event => this.#receive(JSON.parse(event.data)))
    socket.addEventListener('close', () => {
      for (const entry of this.#pending.values()) {
        clearTimeout(entry.timer)
        entry.reject(new Error(`${entry.method}: the browser went away`))
      }
      this.#pending.clear()
    })
  }

  #receive(message) {
    if (message.id === undefined) {
      const handlers = this.#handlers.get(`${message.sessionId ?? ''} ${message.method}`)
      for (const handler of [...(handlers ?? [])]) handler(message.params)
      return
    }
    const entry = this.#pending.get(message.id)
    if (!entry) return
    this.#pending.delete(message.id)
    clearTimeout(entry.timer)
    if (message.error) entry.reject(new Error(`${entry.method}: ${message.error.message}`))
    else entry.resolve(message.result)
  }

  send(method, params = {}, sessionId = undefined, timeout = 30_000) {
    return new Promise((resolve, reject) => {
      const id = ++this.#nextId
      const timer = setTimeout(() => {
        this.#pending.delete(id)
        reject(new Error(`${method}: no answer within ${timeout} ms`))
      }, timeout)
      this.#pending.set(id, { method, resolve, reject, timer })
      this.#socket.send(JSON.stringify({ id, method, params, sessionId }))
    })
  }

  on(method, handler, sessionId = '') {
    const key = `${sessionId} ${method}`
    if (!this.#handlers.has(key)) this.#handlers.set(key, new Set())
    this.#handlers.get(key).add(handler)
    return () => this.#handlers.get(key)?.delete(handler)
  }

  close() {
    this.#socket.close()
  }
}

export async function launch({ flags = [], width = 1280, height = 800 } = {}) {
  const binary = BINARIES.find(path => path && existsSync(path))
  if (!binary) throw new Error('no Chrome found; set CHROME_PATH')
  const profile = await mkdtemp(join(tmpdir(), 'evidence-graph-chrome-'))
  const child = spawn(
    binary,
    [...COMMON_FLAGS, `--window-size=${width},${height}`, `--user-data-dir=${profile}`, ...flags, 'about:blank'],
    { stdio: ['ignore', 'ignore', 'pipe'] },
  )
  const log = []
  child.stderr.setEncoding('utf8').on('data', text => {
    log.push(text)
    if (log.length > 400) log.shift()
  })
  let ended = null
  const exit = new Promise(resolve => {
    child.once('exit', (code, signal) => resolve(ended = { code, signal }))
    child.once('error', error => resolve(ended = { code: null, signal: error.message }))
  })
  const stop = async () => {
    if (!ended) child.kill('SIGKILL')
    await exit
    await rm(profile, { recursive: true, force: true, maxRetries: 5, retryDelay: 200 })
  }
  try {
    const deadline = Date.now() + 30_000
    let port
    while (!port) {
      if (ended) throw new Error(`Chrome ended before it was ready (${JSON.stringify(ended)})\n${log.join('').slice(-4000)}`)
      if (Date.now() > deadline) throw new Error(`Chrome was not ready within 30 s\n${log.join('').slice(-4000)}`)
      const text = await readFile(join(profile, 'DevToolsActivePort'), 'utf8').catch(() => '')
      const lines = text.split('\n')
      if (lines.length >= 2 && lines[1]) port = lines
      else await sleep(50)
    }
    const connection = await Connection.open(`ws://127.0.0.1:${port[0]}${port[1]}`)
    return new Browser(connection, { stop, exit, log, flags })
  } catch (error) {
    await stop()
    throw error
  }
}

export class Browser {
  #process

  constructor(connection, process) {
    this.connection = connection
    this.flags = process.flags
    this.#process = process
  }

  get log() {
    return this.#process.log.join('')
  }

  send(method, params, timeout) {
    return this.connection.send(method, params, undefined, timeout)
  }

  async page(options = {}) {
    const { targetId } = await this.send('Target.createTarget', { url: 'about:blank' })
    const { sessionId } = await this.send('Target.attachToTarget', { targetId, flatten: true })
    const page = new Page(this, targetId, sessionId)
    await page.start(options)
    return page
  }

  async close() {
    await Promise.race([this.send('Browser.close').catch(() => {}), sleep(2_000)])
    await Promise.race([this.#process.exit, sleep(5_000)])
    this.connection.close()
    await this.#process.stop()
  }
}

export class Page {
  problems = []
  requests = []
  patience = 10_000

  constructor(browser, targetId, sessionId) {
    this.browser = browser
    this.targetId = targetId
    this.sessionId = sessionId
  }

  send(method, params, timeout) {
    return this.browser.connection.send(method, params, this.sessionId, timeout)
  }

  on(method, handler) {
    return this.browser.connection.on(method, handler, this.sessionId)
  }

  async start(options) {
    this.on('Runtime.exceptionThrown', ({ exceptionDetails }) => {
      this.problems.push(`exception: ${exceptionDetails.exception?.description ?? exceptionDetails.text}`)
    })
    this.on('Runtime.consoleAPICalled', ({ type, args }) => {
      if (type === 'error' || type === 'assert') {
        this.problems.push(`console: ${args.map(arg => arg.value ?? arg.description ?? arg.type).join(' ')}`)
      }
    })
    this.on('Log.entryAdded', ({ entry }) => {
      if (entry.level === 'error') this.problems.push(`log: ${entry.text} ${entry.url ?? ''}`.trim())
    })
    this.on('Network.requestWillBeSent', ({ request, type }) => {
      this.requests.push({ url: request.url, method: request.method, type })
    })
    await Promise.all(['Page.enable', 'Runtime.enable', 'Network.enable', 'Log.enable'].map(name => this.send(name)))
    await this.emulate(options)
  }

  async emulate({ width, height, dpr = 1, mobile = false, media = {}, offline } = {}) {
    if (width && height) {
      await this.send('Emulation.setDeviceMetricsOverride', { width, height, deviceScaleFactor: dpr, mobile })
      await this.send('Emulation.setTouchEmulationEnabled', { enabled: mobile, maxTouchPoints: mobile ? 5 : 1 })
    }
    const features = Object.entries(media).map(([name, value]) => ({ name, value }))
    if (features.length) await this.send('Emulation.setEmulatedMedia', { features })
    if (offline !== undefined) {
      await this.send('Network.emulateNetworkConditions', { offline, latency: 0, downloadThroughput: -1, uploadThroughput: -1 })
    }
  }

  async goto(url) {
    const loaded = this.once('Page.loadEventFired')
    const { errorText } = await this.send('Page.navigate', { url })
    if (errorText) throw new Error(`could not open ${url}: ${errorText}`)
    await loaded
  }

  once(method, timeout = 20_000) {
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        off()
        reject(new Error(`${method} did not happen within ${timeout} ms`))
      }, timeout)
      const off = this.on(method, params => {
        clearTimeout(timer)
        off()
        resolve(params)
      })
    })
  }

  // Runs `fn` in the page. It must be self-contained; arguments and result travel as JSON.
  async evaluate(fn, ...args) {
    const { result, exceptionDetails } = await this.send('Runtime.evaluate', {
      expression: `(${fn})(...${JSON.stringify(args)})`,
      awaitPromise: true,
      returnByValue: true,
      userGesture: true,
    }, 60_000)
    if (exceptionDetails) throw new Error(`in the page: ${exceptionDetails.exception?.description ?? exceptionDetails.text}`)
    return result.value
  }

  // Repeats `fn` in the page until it returns something truthy.
  async until(what, fn, ...args) {
    const deadline = Date.now() + this.patience
    for (;;) {
      const value = await this.evaluate(fn, ...args)
      if (value) return value
      if (Date.now() > deadline) throw new Error(`gave up waiting for: ${what}`)
      await sleep(40)
    }
  }

  // press('Shift+Tab'), press('Control+Home'), press('+')
  async press(chord) {
    const parts = chord === '+' ? ['+'] : chord.split('+')
    const name = parts.pop()
    const key = KEYS[name]
    if (!key) throw new Error(`no key definition for ${name}`)
    const modifiers = parts.reduce((sum, part) => sum + MODIFIER[part], 0)
    const event = { key: name, code: key.code, windowsVirtualKeyCode: key.vk, modifiers }
    const text = modifiers & ~MODIFIER.Shift ? undefined : key.text
    await this.send('Input.dispatchKeyEvent', { ...event, type: text ? 'keyDown' : 'rawKeyDown', text })
    await this.send('Input.dispatchKeyEvent', { ...event, type: 'keyUp' })
  }

  async type(text) {
    await this.send('Input.insertText', { text })
  }

  mouse(type, x, y, extra = {}) {
    return this.send('Input.dispatchMouseEvent', { type, x, y, ...extra })
  }

  async click(x, y) {
    await this.mouse('mouseMoved', x, y)
    await this.mouse('mousePressed', x, y, { button: 'left', buttons: 1, clickCount: 1 })
    await this.mouse('mouseReleased', x, y, { button: 'left', buttons: 0, clickCount: 1 })
  }

  async drag(from, to, { button = 'left', steps = 6, modifiers = 0 } = {}) {
    const buttons = button === 'left' ? 1 : button === 'right' ? 2 : 4
    await this.mouse('mouseMoved', from[0], from[1], { modifiers })
    await this.mouse('mousePressed', from[0], from[1], { button, buttons, clickCount: 1, modifiers })
    for (let step = 1; step <= steps; step++) {
      const at = axis => from[axis] + (to[axis] - from[axis]) * step / steps
      await this.mouse('mouseMoved', at(0), at(1), { button, buttons, modifiers })
    }
    await this.mouse('mouseReleased', to[0], to[1], { button, buttons: 0, clickCount: 1, modifiers })
  }

  wheel(x, y, deltaY) {
    return this.mouse('mouseWheel', x, y, { deltaX: 0, deltaY })
  }

  touch(type, points) {
    return this.send('Input.dispatchTouchEvent', { type, touchPoints: points.map(([x, y], id) => ({ x, y, id })) })
  }

  async screenshot(path = null, clip = undefined) {
    const { data } = await this.send('Page.captureScreenshot', {
      format: 'png',
      ...(clip ? { clip: { scale: 1, ...clip } } : {}),
    })
    const bytes = Buffer.from(data, 'base64')
    if (path) {
      await mkdir(dirname(path), { recursive: true })
      await writeFile(path, bytes)
    }
    return bytes
  }

  // Bytes of live JavaScript heap after a forced collection.
  async heap() {
    await this.send('HeapProfiler.collectGarbage')
    const { usedSize } = await this.send('Runtime.getHeapUsage')
    return usedSize
  }

  async close() {
    await this.browser.send('Target.closeTarget', { targetId: this.targetId }).catch(() => {})
  }
}
