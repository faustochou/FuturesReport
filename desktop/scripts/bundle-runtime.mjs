#!/usr/bin/env node
/**
 * Stage everything the desktop app ships besides Electron itself into
 * desktop/build/stage/ (copied into the app's resources/ by electron-builder):
 *
 *   python/                 python-build-standalone 3.11 + backend deps from backend/uv.lock
 *   backend/                backend source (no tests, no local data)
 *   frontend/dist-desktop/  `npm run build:desktop` output (must already exist)
 *   ollama/                 Ollama binary + its runtime libraries
 *   neo4j/                  Neo4j Community
 *   jre/                    Eclipse Temurin JRE (JAVA_HOME for Neo4j)
 *   runtime-versions.json   what was bundled, read by the app's About dialog
 *
 * Usage: node scripts/bundle-runtime.mjs [--target win-x64|mac-arm64] [--skip-python-deps]
 *
 * Downloads go to $DESKTOP_BUILD_CACHE (default desktop/.cache), one empty directory per
 * archive, and are verified against the sha256 pinned in runtime.config.json.
 * Backend deps are installed with uv, which must be on PATH or given as $UV.
 */
import { createHash } from 'node:crypto'
import { createReadStream, createWriteStream, existsSync } from 'node:fs'
import fs from 'node:fs/promises'
import path from 'node:path'
import { pipeline } from 'node:stream/promises'
import { Readable } from 'node:stream'
import { spawnSync } from 'node:child_process'
import { fileURLToPath } from 'node:url'

const DESKTOP_DIR = path.resolve(path.dirname(fileURLToPath(import.meta.url)), '..')
const REPO_DIR = path.resolve(DESKTOP_DIR, '..')
const CONFIG = JSON.parse(await fs.readFile(path.join(DESKTOP_DIR, 'runtime.config.json'), 'utf8'))

const args = process.argv.slice(2)
const argValue = (name) => {
  const i = args.indexOf(name)
  return i >= 0 ? args[i + 1] : undefined
}
const hostTarget = process.platform === 'win32' ? 'win-x64' : process.platform === 'darwin' ? 'mac-arm64' : null
const TARGET = argValue('--target') || hostTarget
const SKIP_PY_DEPS = args.includes('--skip-python-deps')
if (!['win-x64', 'mac-arm64'].includes(TARGET)) {
  fail(`unsupported target "${TARGET}" (use --target win-x64 or mac-arm64)`)
}
if (TARGET !== hostTarget && !SKIP_PY_DEPS) {
  fail(`backend wheels must be installed on the target OS; build ${TARGET} on its own runner (or pass --skip-python-deps)`)
}
const IS_WIN = TARGET === 'win-x64'
const CACHE_DIR = path.resolve(process.env.DESKTOP_BUILD_CACHE || path.join(DESKTOP_DIR, '.cache'))
const STAGE_DIR = path.join(DESKTOP_DIR, 'build', 'stage')
const UV = process.env.UV || 'uv'

function fail(msg) {
  console.error(`bundle-runtime: ${msg}`)
  process.exit(1)
}

function log(msg) {
  console.log(`[bundle-runtime] ${msg}`)
}

function run(cmd, cmdArgs, opts = {}) {
  log(`$ ${cmd} ${cmdArgs.join(' ')}`)
  const res = spawnSync(cmd, cmdArgs, { stdio: 'inherit', ...opts })
  if (res.error) fail(`${cmd}: ${res.error.message}`)
  if (res.status !== 0) fail(`${cmd} exited with ${res.status}`)
}

async function sha256(file) {
  const hash = createHash('sha256')
  await pipeline(createReadStream(file), hash)
  return hash.digest('hex')
}

/** Download (or reuse) one archive into its own directory under the cache. */
async function fetchArchive(component, version, { url, sha256: expected }) {
  const fileName = decodeURIComponent(new URL(url).pathname.split('/').pop())
  const dir = path.join(CACHE_DIR, `${component}-${version}-${TARGET}`)
  const file = path.join(dir, fileName)
  await fs.mkdir(dir, { recursive: true })
  if (existsSync(file) && (await sha256(file)) === expected) {
    log(`cached ${fileName}`)
    return file
  }
  log(`downloading ${url}`)
  const res = await fetch(url, { redirect: 'follow' })
  if (!res.ok || !res.body) fail(`download failed (${res.status}) for ${url}`)
  const partial = `${file}.part`
  await pipeline(Readable.fromWeb(res.body), createWriteStream(partial))
  const actual = await sha256(partial)
  if (actual !== expected) {
    await fs.rm(partial, { force: true })
    fail(`sha256 mismatch for ${fileName}: expected ${expected}, got ${actual}`)
  }
  await fs.rename(partial, file)
  return file
}

/** Extract an archive into dest; if it holds one top-level folder, unwrap it. */
async function extract(archive, dest) {
  const tmp = `${dest}.extract`
  await fs.rm(tmp, { recursive: true, force: true })
  await fs.rm(dest, { recursive: true, force: true })
  await fs.mkdir(tmp, { recursive: true })
  // Windows 10+ ships bsdtar as System32\tar.exe, which reads zip and tar.gz alike
  // (Git's GNU tar on PATH does not read zip and mangles drive letters).
  const tar = process.platform === 'win32'
    ? path.join(process.env.SystemRoot || 'C:\\Windows', 'System32', 'tar.exe')
    : '/usr/bin/tar'
  run(tar, ['-xf', archive, '-C', tmp])
  const entries = (await fs.readdir(tmp)).filter((e) => e !== '__MACOSX')
  let root = tmp
  if (entries.length === 1 && (await fs.stat(path.join(tmp, entries[0]))).isDirectory()) {
    root = path.join(tmp, entries[0])
  }
  // macOS JRE tarballs are bundles: jdk-x-jre/Contents/Home is the real JAVA_HOME.
  if (existsSync(path.join(root, 'Contents', 'Home'))) root = path.join(root, 'Contents', 'Home')
  await fs.rename(root, dest)
  await fs.rm(tmp, { recursive: true, force: true })
}

async function copyTree(src, dest, skip) {
  await fs.cp(src, dest, {
    recursive: true,
    filter: (p) => {
      const rel = path.relative(src, p).split(path.sep)
      return !rel.some((part) => skip.has(part)) && !/\.(pyc|pyo|db|sqlite3?|log)$/i.test(p)
    },
  })
}

async function stagePython() {
  const archive = await fetchArchive('python', CONFIG.python.version, CONFIG.python.targets[TARGET])
  const dest = path.join(STAGE_DIR, 'python')
  await extract(archive, dest)
  if (SKIP_PY_DEPS) return
  const python = IS_WIN ? path.join(dest, 'python.exe') : path.join(dest, 'bin', 'python3')
  const backend = path.join(REPO_DIR, 'backend')
  const reqs = path.join(STAGE_DIR, 'requirements.lock.txt')
  // Exact, hash-pinned versions from uv.lock (no dev deps, not the project itself).
  // The lock resolves torch to PyPI's Windows/macOS wheels, which are CPU-only builds
  // (the CUDA builds live on PyTorch's own index and are never pulled here).
  run(UV, ['export', '--frozen', '--no-dev', '--no-emit-project', '--format', 'requirements-txt',
    '--output-file', reqs], { cwd: backend })
  run(UV, ['pip', 'install', '--python', python, '--require-hashes', '--no-deps',
    '--link-mode', 'copy', '--compile-bytecode', '-r', reqs])
  await fs.rm(reqs, { force: true })
}

async function stageBackend() {
  const dest = path.join(STAGE_DIR, 'backend')
  await fs.rm(dest, { recursive: true, force: true })
  await copyTree(path.join(REPO_DIR, 'backend'), dest, new Set([
    '.venv', 'venv', 'tests', 'uploads', '__pycache__', '.pytest_cache', '.env', 'logs', 'data',
  ]))
  // Locale files are read by the backend relative to the repo root (../locales).
  await copyTree(path.join(REPO_DIR, 'locales'), path.join(STAGE_DIR, 'locales'), new Set())
}

async function stageFrontend() {
  const src = path.join(REPO_DIR, 'frontend', 'dist-desktop')
  if (!existsSync(path.join(src, 'index.html'))) {
    fail('frontend/dist-desktop is missing: run `npm run build:desktop` in frontend/ first')
  }
  const dest = path.join(STAGE_DIR, 'frontend', 'dist-desktop')
  await fs.rm(dest, { recursive: true, force: true })
  await fs.cp(src, dest, { recursive: true })
}

async function stageOllama() {
  const archive = await fetchArchive('ollama', CONFIG.ollama.version, CONFIG.ollama.targets[TARGET])
  const dest = path.join(STAGE_DIR, 'ollama')
  await extract(archive, dest)
  if (IS_WIN) {
    const libDir = path.join(dest, 'lib', 'ollama')
    const keep = new Set(CONFIG.ollama.windows_gpu_libs)
    for (const entry of await fs.readdir(libDir, { withFileTypes: true })) {
      if (entry.isDirectory() && !keep.has(entry.name)) {
        log(`dropping Ollama GPU backend ${entry.name}`)
        await fs.rm(path.join(libDir, entry.name), { recursive: true, force: true })
      }
    }
  }
}

async function stageNeo4j() {
  const archive = await fetchArchive('neo4j', CONFIG.neo4j.version, CONFIG.neo4j.targets[TARGET])
  const dest = path.join(STAGE_DIR, 'neo4j')
  await extract(archive, dest)
  // The app runs Neo4j with its own conf/data/logs under the user data dir; drop the
  // archive's empty runtime folders and the browser-only bits we never serve.
  for (const sub of ['data', 'logs', 'run', 'import', 'certificates']) {
    await fs.rm(path.join(dest, sub), { recursive: true, force: true })
  }
}

async function stageJre() {
  const archive = await fetchArchive('jre', CONFIG.jre.version, CONFIG.jre.targets[TARGET])
  await extract(archive, path.join(STAGE_DIR, 'jre'))
}

async function main() {
  log(`target ${TARGET}, cache ${CACHE_DIR}`)
  await fs.mkdir(STAGE_DIR, { recursive: true })
  const only = argValue('--only')?.split(',')
  const steps = { python: stagePython, backend: stageBackend, frontend: stageFrontend,
    ollama: stageOllama, neo4j: stageNeo4j, jre: stageJre }
  for (const [name, step] of Object.entries(steps)) {
    if (only && !only.includes(name)) continue
    log(`== ${name}`)
    await step()
  }
  await fs.writeFile(path.join(STAGE_DIR, 'runtime-versions.json'), JSON.stringify({
    target: TARGET,
    python: CONFIG.python.version,
    ollama: CONFIG.ollama.version,
    neo4j: CONFIG.neo4j.version,
    jre: CONFIG.jre.version,
    built_at: new Date().toISOString(),
  }, null, 2))
  log('done')
}

await main()
