import { relative, sep } from 'node:path'
import ts from 'typescript'

const allowed = new Map([
  ['src/features/sessions/model/facets.ts', null],
  [
    'src/features/sessions/components/resume-dialog.tsx',
    new Set(["const [folder, setFolder] = useState(gone ? '' : (session.cwd ?? ''))"]),
  ],
  [
    'src/features/sessions/api/use-placement.test.tsx',
    new Set(["queryClient.getQueryData<Session[]>(daemonKey(daemon.id, 'sessions'))?.[0].cwd"]),
  ],
  ['src/demo/demo.test.ts', new Set(['made.cwd', 'there.cwd'])],
])

const config = ts.readConfigFile('tsconfig.app.json', ts.sys.readFile)
const { fileNames, options } = ts.parseJsonConfigFileContent(config.config, ts.sys, '.')
const program = ts.createProgram([...fileNames, 'src/sw.ts'], options)
const checker = program.getTypeChecker()

function readsSessionCwd(node) {
  let receiver
  if (ts.isPropertyAccessExpression(node) && node.name.text === 'cwd') receiver = node.expression
  if (ts.isElementAccessExpression(node) && ts.isStringLiteralLike(node.argumentExpression) && node.argumentExpression.text === 'cwd')
    receiver = node.expression
  if (ts.isBindingElement(node) && ts.isObjectBindingPattern(node.parent)) {
    const name = node.propertyName ?? node.name
    if ((ts.isIdentifier(name) || ts.isStringLiteralLike(name)) && name.text === 'cwd') receiver = node.parent
  }
  if (!receiver) return false
  const type = checker.getNonNullableType(checker.getTypeAtLocation(receiver))
  return checker
    .getPropertyOfType(type, 'cwd')
    ?.declarations?.some(
      (declaration) =>
        declaration.getSourceFile().fileName.endsWith('/lib/api/schema.d.ts') && declaration.parent.parent.name?.getText() === 'Session',
    )
}

for (const file of program.getSourceFiles()) {
  const path = relative(process.cwd(), file.fileName).split(sep).join('/')
  if (file.isDeclarationFile || !path.startsWith('src/') || allowed.get(path) === null) continue
  const visit = (node) => {
    if (readsSessionCwd(node)) {
      const exceptions = allowed.get(path)
      const statement = ts.findAncestor(node.parent, ts.isStatement)
      if (exceptions?.has(node.getText()) || (statement && exceptions?.has(statement.getText()))) return
      const { line } = file.getLineAndCharacterOfPosition(node.getStart())
      console.error(`${path}:${line + 1}: use folderPath or folderOf to read a session's display folder`)
      process.exitCode = 1
    }
    ts.forEachChild(node, visit)
  }
  visit(file)
}
