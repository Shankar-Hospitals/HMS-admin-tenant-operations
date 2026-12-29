// @vitest-environment node
import ts from 'typescript'
import { describe, expect, it } from 'vitest'

/**
 * HMS-R033: every field and button has a name, so a screen reader can say what it is and a click on the
 * label reaches the field. The browser check (e2e/accessibility.spec.ts) sees only what is on the screen at
 * the time; this one reads the source, dialogs and forms included.
 */
const FIELDS = new Set(['input', 'select', 'textarea'])
const NAMING = ['aria-label', 'aria-labelledby', 'title']

type Opening = ts.JsxOpeningElement | ts.JsxSelfClosingElement

const attribute = (el: Opening, name: string) =>
  el.attributes.properties.find((p): p is ts.JsxAttribute => ts.isJsxAttribute(p) && p.name.getText() === name)
const written = (a?: ts.JsxAttribute) => a?.initializer?.getText().replace(/^\{|\}$/g, '').replace(/^["'`]|["'`]$/g, '')
/** `{...props}` hands on the caller's name; `{...register('x')}` does not give one. */
const passesProps = (el: Opening) => el.attributes.properties.some(p => ts.isJsxSpreadAttribute(p) && ts.isIdentifier(p.expression))

function hasWords(node: ts.Node): boolean {
  if (ts.isJsxText(node)) return !!node.text.trim() && !/^[×✕✖+‹›<>←→\s]+$/.test(node.text)
  if (ts.isJsxExpression(node)) return !!node.expression && !/^[(\s]*<svg/.test(node.expression.getText())
  if (ts.isJsxElement(node) && node.openingElement.tagName.getText() !== 'svg') return node.children.some(hasWords)
  if (ts.isJsxFragment(node)) return node.children.some(hasWords)
  return false
}

function unnamedControls(source: string, name = 'x.tsx'): string[] {
  const file = ts.createSourceFile(name, source, ts.ScriptTarget.Latest, true, ts.ScriptKind.TSX)
  const found: string[] = []
  const labelled = new Set<string | undefined>()
  const collect = (node: ts.Node) => {
    if (ts.isJsxAttribute(node) && node.name.getText() === 'htmlFor') labelled.add(written(node))
    ts.forEachChild(node, collect)
  }
  collect(file)
  const visit = (node: ts.Node, inLabel: boolean) => {
    const el = ts.isJsxElement(node) ? node.openingElement : ts.isJsxSelfClosingElement(node) ? node : null
    if (el) {
      const tag = el.tagName.getText()
      const report = (what: string) => found.push(`${name}:${file.getLineAndCharacterOfPosition(el.getStart()).line + 1} ${what}`)
      const named = NAMING.some(n => attribute(el, n)) || passesProps(el)
      if (FIELDS.has(tag) && written(attribute(el, 'type')) !== 'hidden') {
        const id = written(attribute(el, 'id'))
        if (!named && !inLabel && !(id && labelled.has(id))) report(`${tag} has no label`)
      }
      if (tag === 'button' && !named && !(ts.isJsxElement(node) && node.children.some(hasWords))) report('button has no name')
      if (tag === 'label' && !attribute(el, 'htmlFor') && !/<(input|select|textarea|[A-Z]\w+)[\s/>]|\{children\}/.test(node.getText())) report('label is not tied to a field')
      // FormField ties its label to a field that is its direct child, not to one deeper inside.
      if (tag === 'FormField' && ts.isJsxElement(node)) {
        for (const child of node.children) visit(child, ts.isJsxSelfClosingElement(child) || (ts.isJsxElement(child) && FIELDS.has(child.openingElement.tagName.getText())))
        return
      }
      if (tag === 'label') inLabel = true
    }
    ts.forEachChild(node, child => visit(child, inLabel))
  }
  visit(file, false)
  return found
}

const sources = import.meta.glob<string>('./**/*.tsx', { query: '?raw', import: 'default', eager: true })

describe('names of fields and buttons', () => {
  it('finds a field or button without a name', () => {
    const lines = unnamedControls(`const a = <><label>Dose</label><input {...register('dose')} /><button><svg /></button><button>×</button></>`)
    expect(lines.map(l => l.replace(/^\S+ /, ''))).toEqual(['label is not tied to a field', 'input has no label', 'button has no name', 'button has no name'])
  })

  it('accepts each way of giving one', () => {
    expect(unnamedControls(`const a = <><label htmlFor="d">Dose</label><input id="d" /><label>Route <select /></label>
      <label htmlFor={\`x-\${i}\`}>X</label><input id={\`x-\${i}\`} /><button aria-label="Close"><svg /></button><button>Save</button></>`)).toEqual([])
  })

  it('every field and button in the app has one', () => {
    const screens = Object.entries(sources).filter(([name]) => !name.endsWith('.test.tsx'))
    expect(screens.length).toBeGreaterThan(80)
    expect(screens.flatMap(([name, source]) => unnamedControls(source, name))).toEqual([])
  })
})
