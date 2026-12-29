// Reads the PNG files Chrome writes (8-bit RGB or RGBA, not interlaced), so a test can check real pixels.
import { inflateSync } from 'node:zlib'

const SIGNATURE = '89504e470d0a1a0a'

export function decodePng(buffer) {
  if (buffer.toString('hex', 0, 8) !== SIGNATURE) throw new Error('not a PNG file')
  const packed = []
  let width = 0
  let height = 0
  let channels = 0
  for (let offset = 8; offset < buffer.length;) {
    const length = buffer.readUInt32BE(offset)
    const type = buffer.toString('latin1', offset + 4, offset + 8)
    const body = buffer.subarray(offset + 8, offset + 8 + length)
    if (type === 'IHDR') {
      width = body.readUInt32BE(0)
      height = body.readUInt32BE(4)
      channels = { 2: 3, 6: 4 }[body[9]] ?? 0
      if (body[8] !== 8 || !channels || body[12]) throw new Error('unsupported PNG layout')
    } else if (type === 'IDAT') {
      packed.push(body)
    } else if (type === 'IEND') {
      break
    }
    offset += length + 12
  }
  const raw = inflateSync(Buffer.concat(packed))
  const stride = width * channels
  const data = Buffer.alloc(stride * height)
  for (let y = 0; y < height; y++) {
    const line = y * (stride + 1)
    const filter = raw[line]
    if (filter > 4) throw new Error(`unknown PNG filter ${filter}`)
    for (let x = 0; x < stride; x++) {
      const at = y * stride + x
      const left = x >= channels ? data[at - channels] : 0
      const up = y ? data[at - stride] : 0
      const corner = y && x >= channels ? data[at - stride - channels] : 0
      let guess = 0
      if (filter === 1) guess = left
      else if (filter === 2) guess = up
      else if (filter === 3) guess = (left + up) >> 1
      else if (filter === 4) guess = paeth(left, up, corner)
      data[at] = (raw[line + 1 + x] + guess) & 255
    }
  }
  return {
    width,
    height,
    at(x, y) {
      const start = Math.round(y) * stride + Math.round(x) * channels
      return [data[start], data[start + 1], data[start + 2]]
    },
    // Number of different colours in a rectangle, counted in steps of 8 so that noise does not count.
    colours(x0 = 0, y0 = 0, x1 = width, y1 = height) {
      const seen = new Set()
      for (let y = y0; y < y1; y++) {
        for (let x = x0; x < x1; x++) {
          const start = y * stride + x * channels
          seen.add((data[start] >> 3) << 10 | (data[start + 1] >> 3) << 5 | data[start + 2] >> 3)
        }
      }
      return seen.size
    },
  }
}

function paeth(left, up, corner) {
  const estimate = left + up - corner
  const a = Math.abs(estimate - left)
  const b = Math.abs(estimate - up)
  const c = Math.abs(estimate - corner)
  if (a <= b && a <= c) return left
  return b <= c ? up : corner
}

export function near(actual, expected, tolerance = 12) {
  return expected.every((value, index) => Math.abs(value - actual[index]) <= tolerance)
}
