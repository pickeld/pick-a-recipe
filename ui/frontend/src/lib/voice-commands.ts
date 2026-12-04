/**
 * Hands-free cook mode commands, English and Hebrew. Pure: no DOM, no React, no bridge.
 * Both languages are accepted whatever the recipe's language is.
 */

export type VoiceCommand =
  | { kind: 'next' }
  | { kind: 'back' }
  | { kind: 'repeat' }
  | { kind: 'startTimer' }
  | { kind: 'stopTimer' }
  | { kind: 'stop' }
  | { kind: 'howMuch'; query: string }
  | { kind: 'unknown' }

/**
 * Lower case, no punctuation, no niqqud or cantillation, single spaces.
 * NFKD splits Hebrew presentation forms (U+FB1D–FB4F) and accented Latin letters so their marks drop too.
 */
export function normalizeSpeech(text: string): string {
  return text
    .normalize('NFKD')
    .replace(/\p{M}/gu, '')
    .replace(/[\p{P}\p{S}]/gu, ' ')
    .toLowerCase()
    .replace(/\s+/g, ' ')
    .trim()
}

type Simple = Exclude<VoiceCommand['kind'], 'howMuch' | 'unknown'>

// Checked in this order, so "stop timer" wins over "stop" and "go back" over "back".
const PHRASES: readonly [Simple, readonly string[]][] = [
  ['stopTimer', ['stop timer', 'stop the timer', 'pause timer', 'pause the timer', 'עצור טיימר', 'עצור את הטיימר', 'הפסק טיימר', 'הפסק את הטיימר']],
  ['startTimer', ['start timer', 'start the timer', 'set timer', 'set the timer', 'הפעל טיימר', 'הפעל את הטיימר', 'התחל טיימר', 'טיימר']],
  ['next', ['next', 'next step', 'continue', 'go on', 'הבא', 'הלאה', 'השלב הבא', 'המשך']],
  ['back', ['back', 'previous', 'go back', 'previous step', 'אחורה', 'הקודם', 'השלב הקודם', 'חזור אחורה']],
  ['repeat', ['repeat', 'again', 'say again', 'say that again', 'what', 'חזור', 'שוב', 'עוד פעם', 'מה']],
  ['stop', ['stop', 'quiet', 'silence', 'די', 'שקט', 'עצור']],
]

const POLITE = /^(?:please |בבקשה )?(.*?)(?: please| בבקשה)?$/
const HOW_MUCH = /^(?:how (?:much|many)|כמה)(?: (?:of )?(?:the )?)?(.*?)(?: (?:do i need|do we need|is needed|is there|צריך|צריכים|יש))?$/

/** One transcript as a command. */
export function parseCommand(transcript: string): VoiceCommand {
  const phrase = normalizeSpeech(transcript).replace(POLITE, '$1')
  if (!phrase) return { kind: 'unknown' }
  for (const [kind, phrases] of PHRASES) if (phrases.includes(phrase)) return { kind }
  const howMuch = HOW_MUCH.exec(phrase)
  if (howMuch && howMuch[1]) return { kind: 'howMuch', query: howMuch[1] }
  return { kind: 'unknown' }
}

/** The first transcript the recognizer offered that reads as a command, or unknown. */
export function parseCommands(transcripts: readonly string[]): VoiceCommand {
  for (const transcript of transcripts) {
    const command = parseCommand(transcript)
    if (command.kind !== 'unknown') return command
  }
  return { kind: 'unknown' }
}

// One-letter Hebrew prefixes: the, and, in, to, from, that ("הקמח", "והסוכר", "מהמלח").
const HEBREW_PREFIX = /^[הובלמש]/

/**
 * The forms a spoken word may stand for. A Hebrew word with up to two prefix letters dropped, as long as two letters
 * remain: the food itself may start with one ("מלח", "שמן", "בצל"), so the word as heard stays a candidate too.
 * An English word with its plural "s" or "es" dropped: "apples" may be "apple", "tomatoes" may be "tomato".
 */
function forms(token: string): string[] {
  const out = [token]
  if (/^[א-ת]+$/.test(token)) {
    let rest = token
    for (let i = 0; i < 2 && HEBREW_PREFIX.test(rest) && rest.length >= 3; i++) {
      rest = rest.slice(1)
      out.push(rest)
    }
    return out
  }
  if (token.length > 3 && token.endsWith('s')) {
    out.push(token.slice(0, -1))
    if (token.endsWith('es')) out.push(token.slice(0, -2))
  }
  return out
}

type Word = readonly string[]

const words = (text: string) => normalizeSpeech(text).split(' ').filter(Boolean)
const wordForms = (text: string): Word[] => words(text).map(forms)
/** Two spoken words are the same when they may stand for the same form. */
const same = (a: Word, b: Word) => a.some((form) => b.includes(form))

/** True when [part]'s words appear in a row inside [whole]'s. */
function containsRun(whole: readonly Word[], part: readonly Word[]): boolean {
  if (!part.length || part.length > whole.length) return false
  for (let i = 0; i + part.length <= whole.length; i++) {
    if (part.every((word, j) => same(whole[i + j], word))) return true
  }
  return false
}

/** How well [query] names [name]: 3 exact, 2 one inside the other, 1 half the words shared, 0 none. */
export function ingredientScore(query: string, name: string): number {
  const q = normalizeSpeech(query)
  const n = normalizeSpeech(name)
  if (!q || !n) return 0
  if (q === n) return 3
  const qs = wordForms(query)
  const ns = wordForms(name)
  if (qs.length === ns.length && qs.every((word, i) => same(word, ns[i]))) return 3
  if (containsRun(ns, qs) || containsRun(qs, ns)) return 2
  const distinct = (list: Word[]) => list.filter((word, i) => !list.slice(0, i).some((other) => same(other, word)))
  const dq = distinct(qs)
  const dn = distinct(ns)
  const shared = dq.filter((word) => dn.some((other) => same(word, other))).length
  return shared / Math.max(dq.length, dn.length) >= 0.5 ? 1 : 0
}

/** The best match for [query], the earliest on a tie, or null. Matches the food name, then the whole line. */
export function findIngredient<T extends { food: string; raw: string }>(query: string, ingredients: readonly T[]): T | null {
  let best: T | null = null
  let bestScore = 0
  for (const ingredient of ingredients) {
    const score = Math.max(ingredientScore(query, ingredient.food || ingredient.raw), ingredient.food ? Math.min(2, ingredientScore(query, ingredient.raw)) : 0)
    if (score > bestScore) {
      best = ingredient
      bestScore = score
    }
  }
  return best
}
