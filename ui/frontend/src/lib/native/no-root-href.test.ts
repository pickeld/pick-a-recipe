import assert from 'node:assert/strict'
import { readdirSync, readFileSync } from 'node:fs'
import { join, sep } from 'node:path'
import { fileURLToPath } from 'node:url'
import { describe, it } from 'node:test'
import ts from 'typescript'

const SRC = fileURLToPath(new URL('../../', import.meta.url))

// A plain <a href="/…"> loads a document; in the app that bypasses the native navigation seam.
// Only server routes that must be a full load belong here.
const ALLOWED = [
  { file: 'components/app-sidebar.tsx', href: '/logout', reason: 'the server clears the session cookie and redirects to /login' },
  { file: 'pages/login-page.tsx', href: '/auth/login', reason: 'the server starts the SSO redirect and sets the session cookie on return' },
]

type Finding = { file: string; line: number; href: string }

const isRoot = (href: string) => href.startsWith('/') && !href.startsWith('//')

/** The static start of an href expression: through parentheses, `as`/`satisfies`/`!`, `+` and both ternary arms. */
function prefixOf(expr: ts.Expression): string | null {
  if (ts.isParenthesizedExpression(expr) || ts.isAsExpression(expr) || ts.isSatisfiesExpression(expr) || ts.isNonNullExpression(expr)) {
    return prefixOf(expr.expression)
  }
  if (ts.isStringLiteral(expr) || ts.isNoSubstitutionTemplateLiteral(expr)) return expr.text
  if (ts.isTemplateExpression(expr)) return expr.head.text
  if (ts.isBinaryExpression(expr) && expr.operatorToken.kind === ts.SyntaxKind.PlusToken) return prefixOf(expr.left)
  if (ts.isConditionalExpression(expr)) {
    const arms = [prefixOf(expr.whenTrue), prefixOf(expr.whenFalse)]
    return arms.find((p) => p !== null && isRoot(p)) ?? arms.find((p) => p !== null) ?? null
  }
  return null
}

function destination(init: ts.JsxAttributeValue | undefined): { href: string; prefix: string } | null {
  if (!init) return null
  if (ts.isStringLiteral(init)) return { href: init.text, prefix: init.text }
  if (!ts.isJsxExpression(init) || !init.expression) return null
  const expr = init.expression
  const prefix = prefixOf(expr)
  if (prefix === null) return null
  const plain = ts.isStringLiteral(expr) || ts.isNoSubstitutionTemplateLiteral(expr)
  return { href: plain ? (expr as ts.StringLiteral).text : expr.getText(), prefix }
}

function rootHrefs(file: string, text: string): Finding[] {
  const source = ts.createSourceFile(file, text, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: Finding[] = []
  const visit = (node: ts.Node) => {
    if ((ts.isJsxOpeningElement(node) || ts.isJsxSelfClosingElement(node)) && ts.isIdentifier(node.tagName) && node.tagName.text === 'a') {
      for (const attr of node.attributes.properties) {
        if (!ts.isJsxAttribute(attr) || !ts.isIdentifier(attr.name) || attr.name.text !== 'href') continue
        const dest = destination(attr.initializer)
        if (dest && isRoot(dest.prefix)) {
          found.push({ file, line: source.getLineAndCharacterOfPosition(attr.getStart()).line + 1, href: dest.href })
        }
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(source)
  return found
}

function scanSrc(): Finding[] {
  return readdirSync(SRC, { recursive: true, encoding: 'utf8' })
    .filter((path) => path.endsWith('.tsx'))
    .map((path) => path.split(sep).join('/'))
    .flatMap((file) => rootHrefs(file, readFileSync(join(SRC, file), 'utf8')))
    .sort((a, b) => a.file.localeCompare(b.file) || a.line - b.line)
}

const isAllowed = (f: Finding) => ALLOWED.some((a) => a.file === f.file && a.href === f.href)
const format = (f: Finding) => `${f.file}:${f.line} ${f.href}`

describe('root-relative href on <a>', () => {
  const findings = scanSrc()

  it('appears only where a server route needs a full document load', () => {
    assert.deepEqual(findings.filter((f) => !isAllowed(f)).map(format), [], 'use AppLink (components/app-link.tsx) for app routes')
  })

  it('has no stale or duplicate allow-list entries', () => {
    const keys = ALLOWED.map((a) => `${a.file} ${a.href}`)
    assert.deepEqual(keys.filter((key, i) => keys.indexOf(key) !== i), [], 'duplicate entries')
    assert.deepEqual(ALLOWED.filter((a) => !findings.some((f) => f.file === a.file && f.href === a.href)).map((a) => `${a.file} ${a.href}`), [], 'stale entries')
  })

  it('flags static root paths and template heads on intrinsic <a> only', () => {
    const text = [
      '<a href="/x">x</a>',
      "<a href={'/y'} />",
      '<a href={`/z`}>z</a>',
      '<a className="c"\n  href={`/library/${id}`}>r</a>',
      '<a href="//cdn.example/x">cdn</a>',
      '<a href="#top">top</a>',
      '<a href="https://example.com/">ext</a>',
      '<a href={url}>dyn</a>',
      '<a href={`${base}/x`}>dyn</a>',
      '<a href>bare</a>',
      '<JobCard href="/jobs/1" />',
      '<Foo.a href="/x" />',
      '<area href="/x" />',
      "<a href={'/library/' + id}>cat</a>",
      "<a href={ok ? '/a' : 'https://x.example/'}>t</a>",
      "<a href={('/p') as string}>p</a>",
      "<a href={ok ? url : other}>dyn2</a>",
    ].join('\n')
    assert.deepEqual(rootHrefs('t.tsx', `const el = <>${text}</>`).map(format), [
      't.tsx:1 /x',
      't.tsx:2 /y',
      't.tsx:3 /z',
      't.tsx:5 `/library/${id}`',
      "t.tsx:15 '/library/' + id",
      "t.tsx:16 ok ? '/a' : 'https://x.example/'",
      "t.tsx:17 ('/p') as string",
    ])
  })
})
