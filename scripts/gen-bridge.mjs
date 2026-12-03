// Generates ui/frontend/src/lib/native/bridge-types.ts from contracts/bridge-contract.json.
// Usage: node scripts/gen-bridge.mjs [--out <path>] [--check]
import { existsSync, readFileSync, realpathSync, writeFileSync } from 'node:fs'
import { dirname, resolve } from 'node:path'
import { fileURLToPath } from 'node:url'

const ROOT = resolve(dirname(fileURLToPath(import.meta.url)), '..')
const DEFAULT_CONTRACT = resolve(ROOT, 'contracts/bridge-contract.json')
const DEFAULT_OUT = resolve(ROOT, 'ui/frontend/src/lib/native/bridge-types.ts')
const APP = 'app'
const WIRE_NAME = /^[A-Za-z][A-Za-z0-9._-]*$/
const PRIMITIVES = ['string', 'number', 'boolean']

const compare = (a, b) => (a < b ? -1 : a > b ? 1 : 0)
const byName = (a, b) => compare(a.name, b.name)
const isRecord = (value) => typeof value === 'object' && value !== null && !Array.isArray(value)
const at = (path, ...keys) => [path, ...keys].join('/')
const fail = (path, message) => {
  throw new Error(`${path || '/'}: ${message}`)
}
const quote = (text) => `'${JSON.stringify(text).slice(1, -1).replace(/\\"/g, '"').replace(/'/g, "\\'")}'`
const identifier = (name) => name.split(/[._-]/).map((part, i) => (i ? part.charAt(0).toUpperCase() + part.slice(1) : part)).join('')
const pascal = (name) => identifier(name).charAt(0).toUpperCase() + identifier(name).slice(1)
const payloadName = (component, event) => `${component === APP ? '' : pascal(component)}${pascal(event)}Payload`

function checkKeys(node, allowed, path) {
  for (const key of Object.keys(node)) if (!allowed.includes(key)) fail(at(path, key), `unsupported keyword "${key}"`)
}

function sortedEntries(record, path, named = false) {
  if (!isRecord(record)) fail(path, 'expected an object')
  const entries = Object.entries(record).sort(([a], [b]) => compare(a, b))
  for (const [name] of entries) if (!WIRE_NAME.test(name)) fail(at(path, name), `invalid name "${name}"`)
  const seen = new Map()
  for (const [name] of named ? entries : []) {
    const id = identifier(name)
    if (seen.has(id)) fail(at(path, name), `identifier "${id}" collides with "${seen.get(id)}"`)
    seen.set(id, name)
  }
  return entries
}

function normalizeSchema(node, path, root = false) {
  if (!isRecord(node)) fail(path, 'schema must be an object')
  if (Object.keys(node).length === 0) return { kind: root ? 'record' : 'unknown' }
  if (root && node.type !== 'object') fail(path, 'payload root must be an object')
  if ('enum' in node) {
    checkKeys(node, ['type', 'enum'], path)
    if (node.type !== undefined && !PRIMITIVES.includes(node.type)) fail(at(path, 'type'), 'enum type must be a primitive')
    if (!Array.isArray(node.enum) || node.enum.length === 0) fail(at(path, 'enum'), 'enum must be a non-empty array')
    node.enum.forEach((value, i) => {
      const valid = PRIMITIVES.includes(typeof value) && (typeof value !== 'number' || Number.isFinite(value))
      if (!valid || (node.type !== undefined && typeof value !== node.type)) {
        fail(at(path, 'enum', i), `enum values must be primitive literals${node.type ? ` of type ${node.type}` : ''}`)
      }
    })
    return { kind: 'enum', values: [...node.enum] }
  }
  switch (node.type) {
    case 'string':
    case 'number':
    case 'boolean':
      checkKeys(node, ['type'], path)
      return { kind: node.type }
    case 'array':
      checkKeys(node, ['type', 'items'], path)
      return { kind: 'array', items: normalizeSchema(node.items, at(path, 'items')) }
    case 'object': {
      checkKeys(node, ['type', 'properties', 'required'], path)
      const entries = node.properties === undefined ? [] : sortedEntries(node.properties, at(path, 'properties'))
      const names = entries.map(([name]) => name)
      const required = node.required ?? []
      if (!Array.isArray(required)) fail(at(path, 'required'), 'required must be an array')
      required.forEach((name, i) => {
        if (!names.includes(name) || required.indexOf(name) !== i) {
          fail(at(path, 'required', i), 'required entries must name distinct listed properties')
        }
      })
      if (root && names.includes('metadata')) fail(at(path, 'properties', 'metadata'), '"metadata" is reserved')
      if (entries.length === 0) return { kind: 'record' }
      const properties = entries.map(([name, schema]) => ({
        name,
        required: required.includes(name),
        schema: normalizeSchema(schema, at(path, 'properties', name)),
      }))
      return { kind: 'object', properties }
    }
    default:
      return fail(at(path, 'type'), `unsupported type ${JSON.stringify(node.type)}`)
  }
}

export function normalize(contract) {
  if (!isRecord(contract)) fail('', 'contract must be an object')
  checkKeys(contract, ['api_level', 'components', 'events'], '')
  const apiLevel = contract.api_level
  if (!Number.isSafeInteger(apiLevel) || apiLevel < 1) fail('/api_level', 'must be a positive integer')
  const componentEntries = sortedEntries(contract.components, '/components', true)
  if (componentEntries.some(([name]) => name === APP)) fail(at('/components', APP), '"app" is reserved for root events')
  const sinceAt = (value, path) => {
    // Absent means level 1; a present `since`, null included, must name a level.
    const since = value === undefined ? 1 : value
    if (!Number.isSafeInteger(since) || since < 1 || since > apiLevel) fail(path, `must be an integer from 1 to api_level ${apiLevel}`)
    return since
  }
  const eventsAt = (record, path) =>
    sortedEntries(record, path, true).map(([name, schema]) => ({ name, schema: normalizeSchema(schema, at(path, name), true) }))
  // A root event may carry `since` next to its payload schema; component events share their component's.
  const events = sortedEntries(contract.events, '/events', true).map(([name, node]) => {
    const path = at('/events', name)
    if (!isRecord(node)) fail(path, 'schema must be an object')
    const { since, ...schema } = node
    return { name, since: sinceAt(since, at(path, 'since')), schema: normalizeSchema(schema, path, true) }
  })
  const components = componentEntries.map(([name, schema]) => {
    const path = at('/components', name)
    if (!isRecord(schema)) fail(path, 'component must be an object')
    checkKeys(schema, ['since', 'events'], path)
    const since = sinceAt(schema.since, at(path, 'since'))
    return { name, since, events: schema.events === undefined ? [] : eventsAt(schema.events, at(path, 'events')) }
  })
  components.push({ name: APP, since: 1, events })
  const typeNames = new Map()
  for (const component of components) {
    for (const event of component.events) {
      const path = component.name === APP ? at('/events', event.name) : at('/components', component.name, 'events', event.name)
      const type = payloadName(component.name, event.name)
      if (typeNames.has(type)) fail(path, `type name "${type}" collides with ${typeNames.get(type)}`)
      typeNames.set(type, path)
    }
  }
  return { apiLevel, components: components.sort(byName), events }
}

function renderType(schema) {
  switch (schema.kind) {
    case 'record':
      return 'Record<string, unknown>'
    case 'enum':
      return schema.values.map((value) => (typeof value === 'string' ? quote(value) : String(value))).join(' | ')
    case 'array':
      return `Array<${renderType(schema.items)}>`
    case 'object':
      return `{ ${schema.properties.map((p) => `${quote(p.name)}${p.required ? '' : '?'}: ${renderType(p.schema)}`).join('; ')} }`
    default:
      return schema.kind
  }
}

export function emitTypeScript(ir) {
  const components = [...ir.components].sort(byName).map((c) => ({ name: c.name, since: c.since, events: [...c.events].sort(byName) }))
  const eventNames = [...new Set(components.flatMap((c) => c.events.map((e) => e.name)))].sort(compare)
  const list = (names) => `[${names.map(quote).join(', ')}]`
  const lines = [
    '// Generated by scripts/gen-bridge.mjs — do not edit.',
    '// Root contract events travel on the wire under the reserved "app" component.',
    '',
    `export const BRIDGE_API_LEVEL = ${ir.apiLevel}`,
    '',
    `export const COMPONENTS = ${list(components.map((c) => c.name))} as const`,
    '',
    `export const EVENTS = ${list(eventNames)} as const`,
    '',
    'export type ComponentName = (typeof COMPONENTS)[number]',
    'export type EventName = (typeof EVENTS)[number]',
    '',
    'export const COMPONENT_EVENTS = {',
    ...components.map((c) => `  ${quote(c.name)}: ${list(c.events.map((e) => e.name))},`),
    '} as const satisfies Record<ComponentName, readonly EventName[]>',
    '',
    '// The lowest bridge level whose apps can handle each component.',
    'export const COMPONENT_SINCE = {',
    ...components.map((c) => `  ${quote(c.name)}: ${c.since},`),
    '} as const satisfies Record<ComponentName, number>',
    '',
    '// The lowest bridge level whose apps can handle each root event.',
    'export const APP_EVENT_SINCE = {',
    ...[...ir.events].sort(byName).map((e) => `  ${quote(e.name)}: ${e.since},`),
    "} as const satisfies Record<(typeof COMPONENT_EVENTS)['app'][number], number>",
    '',
    ...components.flatMap((c) => c.events.map((e) => `export type ${payloadName(c.name, e.name)} = ${renderType(e.schema)}`)),
    '',
    'export type BridgePayloadMap = {',
  ]
  for (const { name, events } of components) {
    if (events.length === 0) lines.push(`  ${quote(name)}: Record<never, never>`)
    else lines.push(`  ${quote(name)}: {`, ...events.map((e) => `    ${quote(e.name)}: ${payloadName(name, e.name)}`), '  }')
  }
  return `${[...lines, '}'].join('\n')}\n`
}

function main(argv) {
  let out = DEFAULT_OUT
  let check = false
  for (let i = 0; i < argv.length; i++) {
    if (argv[i] === '--check') check = true
    else if (argv[i] === '--out' && argv[i + 1] !== undefined && !argv[i + 1].startsWith('--')) out = resolve(process.cwd(), argv[++i])
    else throw new Error(argv[i] === '--out' ? '--out needs a path' : `unknown argument "${argv[i]}"`)
  }
  const output = emitTypeScript(normalize(JSON.parse(readFileSync(DEFAULT_CONTRACT, 'utf8'))))
  if (!check) return writeFileSync(out, output)
  const problem = !existsSync(out) ? 'is missing' : readFileSync(out, 'utf8') !== output ? 'is stale' : null
  if (problem) throw new Error(`${out} ${problem}; run node scripts/gen-bridge.mjs`)
}

const isScript = () => {
  try {
    return realpathSync(process.argv[1]) === realpathSync(fileURLToPath(import.meta.url))
  } catch {
    return false
  }
}

if (process.argv[1] && isScript()) {
  try {
    main(process.argv.slice(2))
  } catch (error) {
    console.error(`gen-bridge: ${error.message}`)
    process.exitCode = 1
  }
}
