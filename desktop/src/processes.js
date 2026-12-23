'use strict'
/**
 * Child-process helpers: free ports, readiness probes, logging, and killing whole
 * process trees (Ollama and the backend spawn their own children).
 *
 * Every child's pid is recorded in <data>/run/children.json so that, if the app is
 * ever killed without a chance to clean up, the next launch can reap the leftovers
 * before starting new ones.
 */
const fs = require('node:fs')
const net = require('node:net')
const http = require('node:http')
const path = require('node:path')
const { spawn, spawnSync } = require('node:child_process')
const { IS_WIN, ensureDir } = require('./paths')

function freePort() {
  return new Promise((resolve, reject) => {
    const srv = net.createServer()
    srv.unref()
    srv.on('error', reject)
    srv.listen(0, '127.0.0.1', () => {
      const { port } = srv.address()
      srv.close(() => resolve(port))
    })
  })
}

function httpOk(url, timeoutMs = 2000) {
  return new Promise((resolve) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      res.resume()
      resolve(res.statusCode >= 200 && res.statusCode < 400)
    })
    req.on('timeout', () => { req.destroy(); resolve(false) })
    req.on('error', () => resolve(false))
  })
}

function httpJson(url, timeoutMs = 3000) {
  return new Promise((resolve) => {
    const req = http.get(url, { timeout: timeoutMs }, (res) => {
      let body = ''
      res.setEncoding('utf8')
      res.on('data', (c) => { body += c })
      res.on('end', () => {
        try { resolve(JSON.parse(body)) } catch { resolve(null) }
      })
    })
    req.on('timeout', () => { req.destroy(); resolve(null) })
    req.on('error', () => resolve(null))
  })
}

const sleep = (ms) => new Promise((r) => setTimeout(r, ms))

/** Kill a process and everything it started. Resolves once it is gone (or after timeout). */
async function killTree(pid, { graceMs = 6000 } = {}) {
  if (!pid || !isAlive(pid)) return
  if (IS_WIN) {
    // No signals on Windows: TerminateProcess the whole tree. Neo4j replays its
    // transaction log on the next start, so this is safe for the graph store.
    spawnSync('taskkill', ['/pid', String(pid), '/T', '/F'], { windowsHide: true, stdio: 'ignore' })
  } else {
    try { process.kill(-pid, 'SIGTERM') } catch { try { process.kill(pid, 'SIGTERM') } catch {} }
    const deadline = Date.now() + graceMs
    while (Date.now() < deadline && isAlive(pid)) await sleep(200)
    if (isAlive(pid)) {
      try { process.kill(-pid, 'SIGKILL') } catch { try { process.kill(pid, 'SIGKILL') } catch {} }
    }
  }
  const deadline = Date.now() + 5000
  while (Date.now() < deadline && isAlive(pid)) await sleep(100)
}

function isAlive(pid) {
  try {
    process.kill(pid, 0)
    return true
  } catch (err) {
    return err.code === 'EPERM'
  }
}

/** Executable path of a running pid, or null (used to make sure a stale pid is still ours). */
function executableOf(pid) {
  if (IS_WIN) {
    const res = spawnSync('powershell.exe', ['-NoProfile', '-NonInteractive', '-Command',
      `(Get-CimInstance Win32_Process -Filter "ProcessId=${Number(pid)}").ExecutablePath`],
    { windowsHide: true, encoding: 'utf8' })
    return (res.stdout || '').trim() || null
  }
  const res = spawnSync('ps', ['-p', String(pid), '-o', 'comm='], { encoding: 'utf8' })
  return (res.stdout || '').trim() || null
}

class PidRegistry {
  constructor(dataDir) {
    this.file = path.join(ensureDir(path.join(dataDir, 'run')), 'children.json')
  }

  read() {
    try { return JSON.parse(fs.readFileSync(this.file, 'utf8')) } catch { return {} }
  }

  set(name, pid, exe) {
    const all = this.read()
    if (pid) all[name] = { pid, exe }
    else delete all[name]
    fs.writeFileSync(this.file, JSON.stringify(all, null, 2))
  }

  /** Kill children left behind by a previous run that did not exit cleanly. */
  async reapStale(log) {
    const all = this.read()
    for (const [name, { pid, exe }] of Object.entries(all)) {
      if (!isAlive(pid)) continue
      const actual = executableOf(pid)
      const sameExe = actual && exe && path.resolve(actual).toLowerCase() === path.resolve(exe).toLowerCase()
      const sameName = actual && exe && path.basename(actual).toLowerCase() === path.basename(exe).toLowerCase()
      if (sameExe || (!IS_WIN && sameName)) {
        log(`reaping stale ${name} (pid ${pid})`)
        await killTree(pid)
      }
    }
    fs.writeFileSync(this.file, '{}')
  }
}

/**
 * One supervised child. Output goes straight to <logsDir>/<name>.log; `onExit` fires
 * only for exits we did not ask for.
 */
class Child {
  constructor(name, { logsDir, registry, onExit }) {
    this.name = name
    this.logFile = path.join(ensureDir(logsDir), `${name}.log`)
    this.registry = registry
    this.onExit = onExit
    this.proc = null
    this.stopping = false
  }

  start(command, args, { env, cwd }) {
    rotate(this.logFile)
    const fd = fs.openSync(this.logFile, 'a')
    fs.writeSync(fd, `--- ${new Date().toISOString()} ${command} ${args.join(' ')}\n`)
    this.stopping = false
    this.proc = spawn(command, args, {
      cwd,
      env,
      stdio: ['ignore', fd, fd],
      windowsHide: true,
      // POSIX: own process group so killTree can signal the whole group.
      detached: !IS_WIN,
    })
    fs.closeSync(fd)
    const proc = this.proc
    this.registry.set(this.name, proc.pid, command)
    proc.on('error', (err) => {
      fs.appendFileSync(this.logFile, `spawn error: ${err.message}\n`)
    })
    proc.on('exit', (code, signal) => {
      fs.appendFileSync(this.logFile, `--- exited code=${code} signal=${signal}\n`)
      if (this.proc === proc) {
        this.proc = null
        this.registry.set(this.name, null)
        if (!this.stopping && this.onExit) this.onExit(code, signal)
      }
    })
    return proc
  }

  get running() {
    return Boolean(this.proc && this.proc.exitCode === null && !this.proc.killed)
  }

  async stop() {
    const proc = this.proc
    if (!proc) return
    this.stopping = true
    await killTree(proc.pid)
    this.proc = null
    this.registry.set(this.name, null)
  }

  tail(lines = 40) {
    try {
      const text = fs.readFileSync(this.logFile, 'utf8')
      return text.split(/\r?\n/).slice(-lines).join('\n')
    } catch {
      return ''
    }
  }
}

function rotate(file, maxBytes = 5 * 1024 * 1024) {
  try {
    if (fs.statSync(file).size > maxBytes) fs.renameSync(file, `${file}.1`)
  } catch {}
}

/** Poll `probe` until it returns truthy, the child dies, or the timeout passes. */
async function waitFor(probe, { child, timeoutMs, label }) {
  const deadline = Date.now() + timeoutMs
  while (Date.now() < deadline) {
    if (child && !child.running) throw new Error(`${label} exited during startup`)
    if (await probe()) return
    await sleep(500)
  }
  throw new Error(`${label} did not become ready within ${Math.round(timeoutMs / 1000)} s`)
}

module.exports = { freePort, httpOk, httpJson, killTree, isAlive, PidRegistry, Child, waitFor, sleep }
