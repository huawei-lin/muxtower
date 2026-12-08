// Parse TypeScript and JSX with the app's TypeScript dependency.
import { readFileSync, readdirSync } from 'node:fs'
import { createRequire } from 'node:module'
import { relative } from 'node:path'
import { fileURLToPath } from 'node:url'

const require = createRequire(new URL('../app/package.json', import.meta.url))
const ts = require('typescript')
const { names, fixture } = JSON.parse(readFileSync(0, 'utf8'))
const comparisons = new Set([
  ts.SyntaxKind.EqualsEqualsToken,
  ts.SyntaxKind.EqualsEqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsToken,
  ts.SyntaxKind.ExclamationEqualsEqualsToken,
])

function unwrap(node) {
  while (ts.isParenthesizedExpression(node) || ts.isAsExpression(node) || ts.isSatisfiesExpression(node)) {
    node = node.expression
  }
  return node
}

function findings(path, source) {
  const file = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true)
  const lines = new Set()
  function check(expression) {
    const node = unwrap(expression)
    if ((ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) && names.includes(node.text)) {
      lines.add(file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1)
    }
  }
  function visit(node) {
    if (ts.isBinaryExpression(node) && comparisons.has(node.operatorToken.kind)) {
      check(node.left)
      check(node.right)
    } else if (ts.isCaseClause(node)) {
      check(node.expression)
    } else if (ts.isCallExpression(node)) {
      const callee = unwrap(node.expression)
      const includes =
        (ts.isPropertyAccessExpression(callee) && callee.name.text === 'includes') ||
        (ts.isElementAccessExpression(callee) &&
          ts.isStringLiteral(callee.argumentExpression) &&
          callee.argumentExpression.text === 'includes')
      if (includes) {
        const array = unwrap(callee.expression)
        if (ts.isArrayLiteralExpression(array)) array.elements.forEach(check)
        if (node.arguments.length) check(node.arguments[0])
      }
    }
    ts.forEachChild(node, visit)
  }
  visit(file)
  return [...lines].sort((a, b) => a - b)
}

const root = fileURLToPath(new URL('../', import.meta.url))
const findingsByPath = {}
if (fixture !== null) {
  findingsByPath['fixture.ts'] = findings('fixture.ts', fixture)
} else {
  const app = fileURLToPath(new URL('../app/src/', import.meta.url))
  for (const entry of readdirSync(app, { recursive: true, withFileTypes: true })) {
    if (!entry.isFile() || !/\.[cm]?[jt]sx?$/.test(entry.name) || entry.name.endsWith('.d.ts')) continue
    const path = `${entry.parentPath ?? entry.path}/${entry.name}`
    const lines = findings(path, readFileSync(path, 'utf8'))
    if (lines.length) findingsByPath[relative(root, path)] = lines
  }
}
console.log(JSON.stringify(findingsByPath))
