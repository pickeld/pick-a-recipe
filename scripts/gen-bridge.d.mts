export type Schema =
  | { kind: 'record' | 'unknown' | 'string' | 'number' | 'boolean' }
  | { kind: 'enum'; values: Array<string | number | boolean> }
  | { kind: 'array'; items: Schema }
  | { kind: 'object'; properties: Array<{ name: string; required: boolean; schema: Schema }> }

export type BridgeEvent = { name: string; schema: Schema }

export type BridgeIR = {
  apiLevel: number
  components: Array<{ name: string; since: number; events: BridgeEvent[] }>
  events: BridgeEvent[]
}

export function normalize(contract: unknown): BridgeIR
export function emitTypeScript(ir: BridgeIR): string
