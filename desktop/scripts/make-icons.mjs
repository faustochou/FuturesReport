#!/usr/bin/env node
/**
 * Draw the placeholder app/tray icons (three rising bars on a navy rounded square)
 * into desktop/assets/ without any image tooling. Replace the PNGs with designed
 * artwork whenever it exists; electron-builder converts icon.png to .ico / .icns.
 */
import fs from 'node:fs'
import path from 'node:path'
import zlib from 'node:zlib'
import { fileURLToPath } from 'node:url'

const OUT = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..', 'assets')
fs.mkdirSync(OUT, { recursive: true })

const CRC = new Uint32Array(256).map((_, n) => {
  let c = n
  for (let k = 0; k < 8; k++) c = c & 1 ? 0xedb88320 ^ (c >>> 1) : c >>> 1
  return c >>> 0
})
const crc32 = (buf) => {
  let c = 0xffffffff
  for (const b of buf) c = CRC[(c ^ b) & 0xff] ^ (c >>> 8)
  return (c ^ 0xffffffff) >>> 0
}
function chunk(type, data) {
  const len = Buffer.alloc(4)
  len.writeUInt32BE(data.length)
  const td = Buffer.concat([Buffer.from(type), data])
  const crc = Buffer.alloc(4)
  crc.writeUInt32BE(crc32(td))
  return Buffer.concat([len, td, crc])
}
function png(size, pixel) {
  const raw = Buffer.alloc(size * (size * 4 + 1))
  for (let y = 0; y < size; y++) {
    raw[y * (size * 4 + 1)] = 0
    for (let x = 0; x < size; x++) {
      const [r, g, b, a] = pixel(x, y, size)
      raw.set([r, g, b, a], y * (size * 4 + 1) + 1 + x * 4)
    }
  }
  const ihdr = Buffer.alloc(13)
  ihdr.writeUInt32BE(size, 0)
  ihdr.writeUInt32BE(size, 4)
  ihdr.set([8, 6, 0, 0, 0], 8)
  return Buffer.concat([Buffer.from([137, 80, 78, 71, 13, 10, 26, 10]), chunk('IHDR', ihdr),
    chunk('IDAT', zlib.deflateSync(raw, { level: 9 })), chunk('IEND', Buffer.alloc(0))])
}

// Coverage of a pixel by a shape, 4x4 supersampled for smooth edges.
function cover(x, y, inside) {
  let n = 0
  for (let i = 0; i < 4; i++) for (let j = 0; j < 4; j++) if (inside(x + (i + 0.5) / 4, y + (j + 0.5) / 4)) n++
  return n / 16
}
const roundRect = (x0, y0, x1, y1, r) => (x, y) => {
  if (x < x0 || x > x1 || y < y0 || y > y1) return false
  const cx = Math.min(Math.max(x, x0 + r), x1 - r)
  const cy = Math.min(Math.max(y, y0 + r), y1 - r)
  return (x - cx) ** 2 + (y - cy) ** 2 <= r * r
}
function bars(s) {
  const w = s * 0.13
  const gap = s * 0.06
  const left = (s - (3 * w + 2 * gap)) / 2
  const bottom = s * 0.76
  return [0.22, 0.36, 0.52].map((h, i) => roundRect(left + i * (w + gap), bottom - s * h, left + i * (w + gap) + w, bottom, w * 0.25))
}

function appIcon(size) {
  const bg = roundRect(size * 0.06, size * 0.06, size * 0.94, size * 0.94, size * 0.2)
  const fg = bars(size)
  return png(size, (x, y) => {
    const b = cover(x, y, bg)
    const f = cover(x, y, (px, py) => fg.some((s) => s(px, py)))
    if (!b) return [0, 0, 0, 0]
    const mix = (c1, c2) => Math.round(c1 * (1 - f) + c2 * f)
    return [mix(30, 248), mix(58, 250), mix(138, 252), Math.round(255 * b)]
  })
}

function trayIcon(size, color) {
  const fg = bars(size * 1.25).map((s) => (x, y) => s(x + size * 0.125, y + size * 0.05))
  return png(size, (x, y) => {
    const f = cover(x, y, (px, py) => fg.some((s) => s(px, py)))
    return [...color, Math.round(255 * f)]
  })
}

fs.writeFileSync(path.join(OUT, 'icon.png'), appIcon(1024))
fs.writeFileSync(path.join(OUT, 'tray.png'), appIcon(32))
fs.writeFileSync(path.join(OUT, 'trayTemplate.png'), trayIcon(22, [0, 0, 0]))
fs.writeFileSync(path.join(OUT, 'trayTemplate@2x.png'), trayIcon(44, [0, 0, 0]))
console.log(`icons written to ${OUT}`)
