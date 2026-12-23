# FuturesReport desktop (Electron)

Offline desktop edition for **Windows x64** (NSIS installer) and **macOS Apple Silicon**
(dmg + zip). The Electron shell starts three local services, all bound to `127.0.0.1`
on random ports, then opens the backend-served frontend:

1. **Neo4j Community** on the bundled Temurin JRE (heap 512 MB, page cache 256 MB,
   per-install password in `<data>/neo4j/password.txt`)
2. **Ollama** `serve` (`OLLAMA_MODELS` = `models_dir` from `desktop_settings.json`, else
   `<data>/models`; flash attention, q8_0 KV cache, 8k context, `ollama_num_parallel`
   setting, default 2). It is restarted when the setup wizard changes the models folder.
3. **Backend** (`backend/run.py` on bundled Python 3.11, `APP_MODE=desktop`), waited for on `/health`.

Quitting (tray → Quit, Cmd+Q, or `FuturesReport --quit`) stops all three. Pids are kept
in `<data>/run/children.json`, so a crashed run's leftovers are reaped on the next start.

| | Windows | macOS |
|---|---|---|
| data dir | `%LOCALAPPDATA%\FuturesReport` | `~/Library/Application Support/FuturesReport` |
| install dir | `%LOCALAPPDATA%\Programs\FuturesReport` (per user) | `/Applications/FuturesReport.app` |
| logs | `<data>/logs/{desktop,neo4j,ollama,backend}.log` | same |

Uninstalling on Windows asks whether to delete the data dir (default: keep). A custom
models folder outside the data dir is never deleted. electron-updater keeps a copy of the
installer (~1.3 GB) in `%LOCALAPPDATA%\futuresreport-desktop-updater` as the base for
differential updates; uninstalling removes it.

## Build

```sh
cd frontend && npm ci && npm run build:desktop          # -> frontend/dist-desktop
cd ../desktop && npm ci
node scripts/bundle-runtime.mjs                          # -> desktop/build/stage (needs uv)
npm run dist:win        # on Windows -> dist/FuturesReport-Setup-<ver>-x64.exe
npm run dist:mac        # on macOS   -> dist/FuturesReport-<ver>-arm64.dmg / .zip
npm start               # run the shell unpackaged against build/stage
```

* Every bundled runtime version + sha256 is pinned in `runtime.config.json`.
* Downloads are cached in `$DESKTOP_BUILD_CACHE` (default `desktop/.cache`), one folder per archive.
* Backend wheels come from `backend/uv.lock` (`uv export` + `uv pip install --require-hashes`);
  PyPI's torch wheels for Windows and macOS are already CPU-only.
* Windows keeps only the Ollama GPU backends listed in `ollama.windows_gpu_libs`
  (`cuda_v13`, `vulkan`); `cuda_v12` is dropped to stay under NSIS's 2 GB limit.
* Put the licence server's Ed25519 public key (base64) in `resources/license-public-key.txt`
  before packaging; CI writes it from the `DESKTOP_LICENSE_PUBLIC_KEY` repo variable.
* Icons in `assets/` are placeholders drawn by `scripts/make-icons.mjs`.

## Release / updates

`.github/workflows/desktop-release.yml` builds both platforms (pytest runs on the Mac
job) and uploads the installers plus `latest.yml` / `latest-mac.yml`. Upload those files
to `https://report.nexorasocial.net/downloads/desktop/`, the electron-updater feed the app
checks 15 s after start and from Help → Check for updates.

Signing is used only when secrets exist (see the workflow header). For macOS notarisation
the app uses the hardened runtime with `assets/entitlements.mac.plist`.

## Licence

FuturesReport is AGPL-3.0. The installer ships `LICENSE-FuturesReport.txt` and
`SOURCE-CODE.txt`, and the app links to the source in Help / the tray menu / About.
Bundled: Python (PSF), Ollama (MIT), Neo4j Community (GPLv3), Temurin (GPLv2+CE), Electron (MIT).
