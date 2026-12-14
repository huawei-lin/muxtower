// The TypeScript half of check-runtime-names.py: app/src and glasses/src, parsed with the app's TypeScript.
import { readFileSync, readdirSync } from "node:fs";
import { createRequire } from "node:module";
import { relative } from "node:path";
import { fileURLToPath } from "node:url";

const require = createRequire(new URL("../app/package.json", import.meta.url));
const ts = require("typescript");
// `labels` key an object literal too (a map by label, as the app's agent icons once were); brand text in
// other strings is not checked yet (its backlog).
const { names, labels, fixture } = JSON.parse(readFileSync(0, "utf8"));
const keys = new Set([...names, ...labels]);
// Test data says the runtimes' names and labels as a daemon sends them (fixtures, the demo, tests): an object
// keyed by one there stands for that data, not for behaviour.
const TEST_DATA =
  /(\.test\.[cm]?[jt]sx?$|\/src\/(test|fixtures|demo)\/|\/test\/)/;
const comparisons = new Set([
  ts.SyntaxKind.EqualsEqualsToken,
  ts.SyntaxKind.EqualsEqualsEqualsToken,
  ts.SyntaxKind.ExclamationEqualsToken,
  ts.SyntaxKind.ExclamationEqualsEqualsToken,
]);

function unwrap(node) {
  while (
    ts.isParenthesizedExpression(node) ||
    ts.isAsExpression(node) ||
    ts.isSatisfiesExpression(node)
  ) {
    node = node.expression;
  }
  return node;
}

/** The text of a property's name when it is written out: `codex`, `'claude-code'`, `['codex']`. */
function keyText(name) {
  if (ts.isIdentifier(name) || ts.isStringLiteral(name)) return name.text;
  if (ts.isComputedPropertyName(name)) {
    const inner = unwrap(name.expression);
    if (ts.isStringLiteral(inner) || ts.isNoSubstitutionTemplateLiteral(inner))
      return inner.text;
  }
  return null;
}

function findings(path, source) {
  const file = ts.createSourceFile(path, source, ts.ScriptTarget.Latest, true);
  const lines = new Set();
  const testData = TEST_DATA.test(path);
  function check(expression) {
    const node = unwrap(expression);
    if (
      (ts.isStringLiteral(node) || ts.isNoSubstitutionTemplateLiteral(node)) &&
      names.includes(node.text)
    ) {
      lines.add(
        file.getLineAndCharacterOfPosition(node.getStart(file)).line + 1,
      );
    }
  }
  // A name held in a module's or class's own constant: every comparison through it is the constant's.
  for (const statement of file.statements) {
    if (ts.isVariableStatement(statement))
      statement.declarationList.declarations.forEach(
        (d) => d.initializer && check(d.initializer),
      );
  }
  function visit(node) {
    if (ts.isPropertyDeclaration(node) && node.initializer)
      check(node.initializer);
    // A map keyed by a runtime's name or label (`{ codex: Hexagon }`): its behaviour belongs in the TOML.
    if (
      !testData &&
      ts.isPropertyAssignment(node) &&
      ts.isObjectLiteralExpression(node.parent) &&
      keys.has(keyText(node.name))
    ) {
      lines.add(
        file.getLineAndCharacterOfPosition(node.name.getStart(file)).line + 1,
      );
    }
    if (
      ts.isBinaryExpression(node) &&
      comparisons.has(node.operatorToken.kind)
    ) {
      check(node.left);
      check(node.right);
    } else if (ts.isCaseClause(node)) {
      check(node.expression);
    } else if (ts.isCallExpression(node)) {
      const callee = unwrap(node.expression);
      const includes =
        (ts.isPropertyAccessExpression(callee) &&
          callee.name.text === "includes") ||
        (ts.isElementAccessExpression(callee) &&
          ts.isStringLiteral(callee.argumentExpression) &&
          callee.argumentExpression.text === "includes");
      if (includes) {
        const array = unwrap(callee.expression);
        if (ts.isArrayLiteralExpression(array)) array.elements.forEach(check);
        if (node.arguments.length) check(node.arguments[0]);
      }
    }
    ts.forEachChild(node, visit);
  }
  visit(file);
  return [...lines].sort((a, b) => a - b);
}

const root = fileURLToPath(new URL("../", import.meta.url));
const findingsByPath = {};
if (fixture !== null) {
  findingsByPath["fixture.ts"] = findings("fixture.ts", fixture);
} else {
  for (const folder of ["../app/src/", "../glasses/src/"]) {
    const top = fileURLToPath(new URL(folder, import.meta.url));
    for (const entry of readdirSync(top, {
      recursive: true,
      withFileTypes: true,
    })) {
      if (
        !entry.isFile() ||
        !/\.[cm]?[jt]sx?$/.test(entry.name) ||
        entry.name.endsWith(".d.ts")
      )
        continue;
      const path = `${entry.parentPath ?? entry.path}/${entry.name}`;
      const lines = findings(path, readFileSync(path, "utf8"));
      if (lines.length) findingsByPath[relative(root, path)] = lines;
    }
  }
}
console.log(JSON.stringify(findingsByPath));
