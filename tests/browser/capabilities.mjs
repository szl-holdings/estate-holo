// Records what this machine's Chrome can really do, so a lane can never claim a backend it did not use.
//   node tests/browser/capabilities.mjs OUTPUT_DIR
// It tries each candidate set of switches, draws the same small mark with WebGPU, WebGL2 and Canvas 2D,
// reads the pixels back, then checks how a hidden tab, a lost GPU, media settings and offline show up.
import { createServer } from 'node:http'
import { mkdir, writeFile } from 'node:fs/promises'
import os from 'node:os'
import { join } from 'node:path'
import { pathToFileURL } from 'node:url'
import { launch } from './chrome.mjs'
import { decodePng, near } from './png.mjs'

const NO_WEBGPU = '--disable-features=WebGPUService'
const SOFTWARE_GL = ['--use-gl=angle', '--use-angle=swiftshader-webgl', '--enable-unsafe-swiftshader']
const SOFTWARE_GPU = ['--enable-unsafe-webgpu', '--use-webgpu-adapter=swiftshader']
export const CANDIDATES = {
  'default': [],
  'webgpu-a': SOFTWARE_GPU,
  'webgpu-b': [...SOFTWARE_GPU, ...SOFTWARE_GL],
  'webgpu-c': [...SOFTWARE_GPU, ...SOFTWARE_GL, '--enable-features=Vulkan'],
  'webgpu-d': [...SOFTWARE_GPU, '--use-vulkan=swiftshader', '--enable-features=Vulkan', '--use-angle=swiftshader', '--ignore-gpu-blocklist'],
  'webgl2-a': [...SOFTWARE_GL, NO_WEBGPU],
  'webgl2-b': ['--use-angle=swiftshader', '--enable-unsafe-swiftshader', NO_WEBGPU],
  'canvas-a': ['--disable-gpu', '--disable-software-rasterizer', NO_WEBGPU],
  'canvas-b': ['--disable-3d-apis'],
}
const MARK = [207, 99, 184]
const GROUND = [8, 11, 18]

// Runs in the page. Draws one instanced, antialiased disc per backend and keeps the handles for later steps.
async function drawEverywhere(mark, ground) {
  const unit = colour => colour.map(value => value / 255)
  const probe = globalThis.probe = { events: [], canvases: {} }
  const surface = name => {
    const canvas = document.createElement('canvas')
    canvas.width = canvas.height = 64
    canvas.style.cssText = 'display:block;width:64px;height:64px'
    document.body.append(canvas)
    probe.canvases[name] = canvas
    return canvas
  }
  const read = canvas => {
    const copy = document.createElement('canvas')
    copy.width = copy.height = 64
    const context = copy.getContext('2d', { willReadFrequently: true })
    context.drawImage(canvas, 0, 0)
    const pixel = (x, y) => [...context.getImageData(x, y, 1, 1).data].slice(0, 3)
    return { centre: pixel(32, 32), corner: pixel(2, 2) }
  }
  const guarded = async run => {
    try {
      return await run()
    } catch (error) {
      return { ok: false, reason: `${error?.name}: ${error?.message}` }
    }
  }
  const instance = new ArrayBuffer(24)
  new Float32Array(instance, 0, 4).set([0, 0, 0.5, 0.6])
  new Uint8Array(instance, 16, 8).set([7, 0, 0, 0, ...mark, 255])

  const webgpu = await guarded(async () => {
    if (!navigator.gpu) return { ok: false, reason: 'navigator.gpu is missing' }
    const adapter = await navigator.gpu.requestAdapter()
    if (!adapter) return { ok: false, reason: 'requestAdapter returned null' }
    const { vendor, architecture, device: name, description, isFallbackAdapter } = adapter.info ?? {}
    const limits = {}
    for (const key of ['maxTextureDimension2D', 'maxVertexBuffers', 'maxVertexAttributes', 'maxVertexBufferArrayStride', 'maxBufferSize', 'maxInterStageShaderVariables']) limits[key] = adapter.limits[key]
    const device = probe.device = await adapter.requestDevice()
    const errors = []
    device.addEventListener('uncapturederror', event => errors.push(event.error.message))
    device.lost.then(info => probe.events.push(`webgpu lost: ${info.reason}`))
    const format = navigator.gpu.getPreferredCanvasFormat()
    const canvas = surface('webgpu')
    const context = canvas.getContext('webgpu')
    context.configure({ device, format, alphaMode: 'opaque' })
    const module = device.createShaderModule({ code: `
      struct Mark { @builtin(position) position: vec4f, @location(0) uv: vec2f, @location(1) @interpolate(flat) kind: u32, @location(2) colour: vec4f }
      @vertex fn vs(@builtin(vertex_index) i: u32, @location(0) centre: vec3f, @location(1) size: f32, @location(2) traits: vec4u, @location(3) colour: vec4f) -> Mark {
        let uv = vec2f(f32(i & 1u), f32(i >> 1u)) * 2.0 - 1.0;
        return Mark(vec4f(centre.xy + uv * size, centre.z, 1.0), uv, traits.x, colour);
      }
      @fragment fn fs(in: Mark) -> @location(0) vec4f {
        let d = length(in.uv) - 0.9;
        let alpha = clamp(0.5 - d / max(fwidth(d), 1e-5), 0.0, 1.0);
        if (alpha <= 0.0 || in.kind != 7u) { discard; }
        return vec4f(in.colour.rgb, alpha);
      }` })
    const pipeline = await device.createRenderPipelineAsync({
      layout: 'auto',
      vertex: { module, entryPoint: 'vs', buffers: [{ arrayStride: 24, stepMode: 'instance', attributes: [
        { shaderLocation: 0, offset: 0, format: 'float32x3' },
        { shaderLocation: 1, offset: 12, format: 'float32' },
        { shaderLocation: 2, offset: 16, format: 'uint8x4' },
        { shaderLocation: 3, offset: 20, format: 'unorm8x4' }] }] },
      fragment: { module, entryPoint: 'fs', targets: [{ format }] },
      primitive: { topology: 'triangle-strip' },
      depthStencil: { format: 'depth24plus', depthWriteEnabled: true, depthCompare: 'less' },
      multisample: { count: 4, alphaToCoverageEnabled: true },
    })
    const buffer = device.createBuffer({ size: 24, usage: GPUBufferUsage.VERTEX | GPUBufferUsage.COPY_DST })
    device.queue.writeBuffer(buffer, 0, instance)
    const attachment = textureFormat => device.createTexture({ size: [64, 64], sampleCount: 4, format: textureFormat, usage: GPUTextureUsage.RENDER_ATTACHMENT }).createView()
    const [r, g, b] = unit(ground)
    const encoder = device.createCommandEncoder()
    const pass = encoder.beginRenderPass({
      colorAttachments: [{ view: attachment(format), resolveTarget: context.getCurrentTexture().createView(), clearValue: { r, g, b, a: 1 }, loadOp: 'clear', storeOp: 'discard' }],
      depthStencilAttachment: { view: attachment('depth24plus'), depthClearValue: 1, depthLoadOp: 'clear', depthStoreOp: 'discard' },
    })
    pass.setPipeline(pipeline)
    pass.setVertexBuffer(0, buffer)
    pass.draw(4, 1)
    pass.end()
    device.queue.submit([encoder.finish()])
    const pixels = read(canvas)
    await device.queue.onSubmittedWorkDone()
    return { ok: true, adapter: { vendor, architecture, device: name, description, isFallbackAdapter: isFallbackAdapter ?? null }, limits, format, errors, pixels }
  })

  const webgl2 = await guarded(async () => {
    const canvas = surface('webgl2')
    canvas.addEventListener('webglcontextcreationerror', event => probe.events.push(`webgl2 creation error: ${event.statusMessage}`))
    canvas.addEventListener('webglcontextlost', event => { event.preventDefault(); probe.events.push('webgl2 lost') })
    canvas.addEventListener('webglcontextrestored', () => probe.events.push('webgl2 restored'))
    const gl = probe.gl = canvas.getContext('webgl2', { alpha: false, antialias: true, depth: true })
    if (!gl) return { ok: false, reason: 'getContext returned null' }
    const names = gl.getExtension('WEBGL_debug_renderer_info')
    const shader = (type, source) => {
      const value = gl.createShader(type)
      gl.shaderSource(value, source)
      gl.compileShader(value)
      if (!gl.getShaderParameter(value, gl.COMPILE_STATUS)) throw new Error(gl.getShaderInfoLog(value))
      return value
    }
    const program = gl.createProgram()
    gl.attachShader(program, shader(gl.VERTEX_SHADER, `#version 300 es
      layout(location=0) in vec3 centre; layout(location=1) in float size; layout(location=2) in uvec4 traits; layout(location=3) in vec4 colour;
      out vec2 uv; flat out uint kind; out vec4 tint;
      void main() {
        uv = vec2(float(gl_VertexID & 1), float(gl_VertexID >> 1)) * 2.0 - 1.0;
        kind = traits.x; tint = colour;
        gl_Position = vec4(centre.xy + uv * size, centre.z * 2.0 - 1.0, 1.0);
      }`))
    gl.attachShader(program, shader(gl.FRAGMENT_SHADER, `#version 300 es
      precision highp float; in vec2 uv; flat in uint kind; in vec4 tint; out vec4 result;
      void main() {
        float d = length(uv) - 0.9;
        float alpha = clamp(0.5 - d / max(fwidth(d), 1e-5), 0.0, 1.0);
        if (alpha <= 0.0 || kind != 7u) discard;
        result = vec4(tint.rgb, alpha);
      }`))
    gl.linkProgram(program)
    if (!gl.getProgramParameter(program, gl.LINK_STATUS)) throw new Error(gl.getProgramInfoLog(program))
    gl.bindBuffer(gl.ARRAY_BUFFER, gl.createBuffer())
    gl.bufferData(gl.ARRAY_BUFFER, instance, gl.STATIC_DRAW)
    gl.vertexAttribPointer(0, 3, gl.FLOAT, false, 24, 0)
    gl.vertexAttribPointer(1, 1, gl.FLOAT, false, 24, 12)
    gl.vertexAttribIPointer(2, 4, gl.UNSIGNED_BYTE, 24, 16)
    gl.vertexAttribPointer(3, 4, gl.UNSIGNED_BYTE, true, 24, 20)
    for (let slot = 0; slot < 4; slot++) {
      gl.enableVertexAttribArray(slot)
      gl.vertexAttribDivisor(slot, 1)
    }
    gl.enable(gl.DEPTH_TEST)
    gl.enable(gl.SAMPLE_ALPHA_TO_COVERAGE)
    gl.clearColor(...unit(ground), 1)
    gl.clear(gl.COLOR_BUFFER_BIT | gl.DEPTH_BUFFER_BIT)
    gl.useProgram(program)
    gl.drawArraysInstanced(gl.TRIANGLE_STRIP, 0, 4, 1)
    const pixels = read(canvas)
    return {
      ok: true,
      vendor: names ? gl.getParameter(names.UNMASKED_VENDOR_WEBGL) : '',
      renderer: names ? gl.getParameter(names.UNMASKED_RENDERER_WEBGL) : gl.getParameter(gl.RENDERER),
      samples: gl.getParameter(gl.SAMPLES),
      maxSamples: gl.getParameter(gl.MAX_SAMPLES),
      attributes: gl.getParameter(gl.MAX_VERTEX_ATTRIBS),
      error: gl.getError(),
      pixels,
    }
  })

  const canvas2d = await guarded(async () => {
    const canvas = surface('canvas2d')
    const context = canvas.getContext('2d', { alpha: false })
    if (!context) return { ok: false, reason: 'getContext returned null' }
    canvas.addEventListener('contextlost', () => probe.events.push('canvas2d lost'))
    canvas.addEventListener('contextrestored', () => probe.events.push('canvas2d restored'))
    context.fillStyle = `rgb(${ground})`
    context.fillRect(0, 0, 64, 64)
    context.fillStyle = `rgb(${mark})`
    context.beginPath()
    context.arc(32, 32, 17, 0, 7)
    context.fill()
    return { ok: true, pixels: read(canvas) }
  })

  document.addEventListener('visibilitychange', () => probe.events.push(`visibility ${document.visibilityState}`))
  const frames = await new Promise(resolve => {
    const start = performance.now()
    let count = 0
    const step = () => (performance.now() - start < 500 ? (count++, requestAnimationFrame(step)) : resolve(count))
    requestAnimationFrame(step)
  })
  return {
    secureContext: isSecureContext, visibility: document.visibilityState, framesInHalfSecond: frames,
    cores: navigator.hardwareConcurrency, webgpu, webgl2, canvas2d,
  }
}

async function inspect(name, flags, url, output) {
  const row = { name, flags }
  const browser = await launch({ flags })
  const note = async (key, run) => {
    try {
      row[key] = await run()
    } catch (error) {
      row[key] = { failed: String(error.message).split('\n')[0] }
    }
  }
  try {
    const { product } = await browser.send('Browser.getVersion')
    row.product = product
    await note('gpu', async () => {
      const { gpu } = await browser.send('SystemInfo.getInfo')
      const { featureStatus = {}, devices = [] } = gpu
      return {
        devices: devices.map(({ vendorString, deviceString, driverVendor, driverVersion }) => [vendorString, deviceString, driverVendor, driverVersion].filter(Boolean).join(' / ')),
        features: Object.fromEntries(['webgl', 'webgl2', 'webgpu', 'vulkan', '2d_canvas', 'gpu_compositing'].map(key => [key, featureStatus[key]])),
      }
    })
    const page = await browser.page({ width: 800, height: 600 })
    await page.goto(url)
    row.page = await page.evaluate(drawEverywhere, MARK, GROUND)
    await note('screenshot', async () => {
      const image = decodePng(await page.screenshot(join(output, `${name}.png`)))
      const boxes = await page.evaluate(() => Object.fromEntries(Object.entries(globalThis.probe.canvases).map(([key, canvas]) => {
        const box = canvas.getBoundingClientRect()
        return [key, [box.x + 32, box.y + 32]]
      })))
      return Object.fromEntries(Object.entries(boxes).map(([key, [x, y]]) => [key, near(image.at(x, y), MARK) ? 'visible' : `shows ${image.at(x, y)}`]))
    })
    await note('media', async () => {
      await page.emulate({ media: { 'forced-colors': 'active', 'prefers-reduced-motion': 'reduce', 'prefers-contrast': 'more' } })
      const seen = await page.evaluate(() => ({
        forced: matchMedia('(forced-colors: active)').matches,
        reduced: matchMedia('(prefers-reduced-motion: reduce)').matches,
        contrast: matchMedia('(prefers-contrast: more)').matches,
      }))
      await page.emulate({ media: { 'forced-colors': 'none', 'prefers-reduced-motion': 'no-preference', 'prefers-contrast': 'no-preference' } })
      return seen
    })
    await note('offline', async () => {
      const attempt = () => page.evaluate(() => fetch('/ping', { cache: 'no-store' }).then(answer => answer.status, error => error.name).then(result => ({ result, online: navigator.onLine })))
      await page.emulate({ offline: true })
      const cut = await attempt()
      await page.emulate({ offline: false })
      return { cut, back: await attempt() }
    })
    const events = () => page.evaluate(() => globalThis.probe.events.splice(0))
    const settle = () => page.evaluate(() => new Promise(resolve => setTimeout(resolve, 400)))
    await note('hiddenByAnotherTab', async () => {
      await events()
      const { targetId } = await browser.send('Target.createTarget', { url: 'about:blank' })
      await browser.send('Target.activateTarget', { targetId })
      await settle()
      const hidden = await events()
      await browser.send('Target.activateTarget', { targetId: page.targetId })
      await settle()
      const shown = await events()
      await browser.send('Target.closeTarget', { targetId })
      return { hidden, shown }
    })
    await note('hiddenByMinimizing', async () => {
      const { windowId } = await browser.send('Browser.getWindowForTarget', { targetId: page.targetId })
      await browser.send('Browser.setWindowBounds', { windowId, bounds: { windowState: 'minimized' } })
      await settle()
      const hidden = await events()
      await browser.send('Browser.setWindowBounds', { windowId, bounds: { windowState: 'normal' } })
      await settle()
      return { hidden, shown: await events() }
    })
    await note('gpuCrash', async () => {
      const rounds = []
      for (let round = 1; round <= 4; round++) {
        await events()
        await browser.send('Browser.crashGpuProcess').catch(error => rounds.push(error.message))
        await page.evaluate(() => new Promise(resolve => setTimeout(resolve, 1500)))
        const seen = await events()
        const again = await page.evaluate(async () => {
          const adapter = await navigator.gpu?.requestAdapter().catch(() => null)
          const device = await adapter?.requestDevice().catch(() => null)
          device?.lost.then(info => globalThis.probe.events.push(`webgpu lost: ${info.reason}`))
          const canvas = document.createElement('canvas')
          const gl = canvas.getContext('webgl2')
          canvas.addEventListener('webglcontextlost', event => { event.preventDefault(); globalThis.probe.events.push('webgl2 lost') })
          globalThis.probe.keep = [device, gl, canvas]
          return { webgpu: Boolean(device), webgl2: Boolean(gl) }
        })
        rounds.push({ round, seen, again })
      }
      return rounds
    })
    await note('heap', () => page.heap())
    row.problems = page.problems
  } catch (error) {
    row.failed = error.message
  } finally {
    row.chromeLog = browser.log.split('\n').filter(line => /gpu|gl|vulkan|dawn|swiftshader/i.test(line)).slice(-12)
    await browser.close()
  }
  return row
}

export function machine() {
  const [cpu] = os.cpus()
  return {
    recordedAt: new Date().toISOString(),
    cpu: cpu?.model ?? 'UNKNOWN',
    cores: os.cpus().length,
    memoryGiB: Math.round(os.totalmem() / 2 ** 30 * 10) / 10,
    system: `${os.type()} ${os.release()} ${os.arch()}`,
    image: process.env.ImageOS ? `${process.env.ImageOS} ${process.env.ImageVersion ?? ''}`.trim() : 'UNKNOWN',
    node: process.version,
  }
}

async function main(output = 'browser-capabilities') {
  await mkdir(output, { recursive: true })
  const server = createServer((request, response) => {
    response.setHeader('Content-Type', 'text/html; charset=utf-8')
    response.end('<!doctype html><html lang="en"><title>probe</title><body style="margin:0;background:#080b12"></body></html>')
  })
  await new Promise(resolve => server.listen(0, '127.0.0.1', resolve))
  const url = `http://127.0.0.1:${server.address().port}/`
  const report = { schema: 'szl.browser-capabilities/v1', machine: machine(), candidates: [] }
  for (const [name, flags] of Object.entries(CANDIDATES)) {
    const row = await inspect(name, flags, url, output).catch(error => ({ name, flags, failed: error.message }))
    report.candidates.push(row)
    const state = backend => (row.page?.[backend]?.ok ? `yes (${row.screenshot?.[backend] ?? '?'})` : `no: ${row.page?.[backend]?.reason ?? row.failed ?? '?'}`)
    console.log(`${name.padEnd(9)} webgpu ${state('webgpu')} | webgl2 ${state('webgl2')} | canvas2d ${state('canvas2d')}`)
  }
  server.close()
  await writeFile(join(output, 'capabilities.json'), `${JSON.stringify(report, null, 2)}\n`)
  console.log(JSON.stringify(report))
}

if (process.argv[1] && import.meta.url === pathToFileURL(process.argv[1]).href) await main(process.argv[2])
