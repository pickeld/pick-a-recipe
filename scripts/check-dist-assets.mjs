// Fails when a built file under dist/assets does not match _HASHED_ASSET in
// ui/app.py, which Flask serves as immutable. Without this, a change to Vite's
// output names would silently drop every bundle back to revalidation.
// Usage: node scripts/check-dist-assets.mjs [<dist dir>]
import { existsSync, readFileSync, readdirSync, statSync } from 'node:fs'
import { dirname, relative, resolve, sep } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const APP_PY = resolve(ROOT, 'ui/app.py')
const DEFAULT_DIST = resolve(ROOT, 'ui/frontend/dist')
const LITERAL = /^_HASHED_ASSET\s*=\s*re\.compile\(\s*r(['"])(.+?)\1\s*\)/m

function fail(message) {
  console.error(`check-dist-assets: ${message}`)
  process.exit(1)
}

function hashedAssetPattern() {
  const match = LITERAL.exec(readFileSync(APP_PY, 'utf8'))
  if (!match) fail(`no _HASHED_ASSET = re.compile(r'...') literal in ${APP_PY}`)
  try {
    return { source: match[2], regex: new RegExp(`^(?:${match[2]})$`) }
  } catch (error) {
    return fail(`_HASHED_ASSET is not a usable regular expression: ${error.message}`)
  }
}

function* files(dir) {
  for (const entry of readdirSync(dir, { withFileTypes: true })) {
    const path = resolve(dir, entry.name)
    if (entry.isDirectory()) yield* files(path)
    else yield path
  }
}

const dist = process.argv[2] ? resolve(process.argv[2]) : DEFAULT_DIST
const assets = resolve(dist, 'assets')
if (!existsSync(assets) || !statSync(assets).isDirectory()) fail(`${assets} is missing; build first`)

const { source, regex } = hashedAssetPattern()
const names = [...files(assets)].map((path) => relative(dist, path).split(sep).join('/')).sort()
if (names.length === 0) fail(`${assets} is empty`)

const offenders = names.filter((name) => !regex.test(name))
if (offenders.length) {
  console.error(`check-dist-assets: ${offenders.length} of ${names.length} files do not match _HASHED_ASSET (${source}):`)
  for (const name of offenders) console.error(`  ${name}`)
  process.exit(1)
}
console.log(`check-dist-assets: all ${names.length} files under assets/ match _HASHED_ASSET`)
