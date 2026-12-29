// @vitest-environment node
import { matchPath } from 'react-router-dom'
import { expect, it } from 'vitest'
import app from './App.tsx?raw'
import { homePath } from './lib/home'
import { NAV_TREE, type NavLeafItem } from './components/shared/navConfig'

/** HMS-R040: one route per address, and no menu item, home or link that leads nowhere. */
const routes = [...app.matchAll(/<Route path="([^"]+)"/g)].map(m => m[1])
const real = routes.filter(path => path !== '*')
const exists = (to: string) => real.some(path => matchPath({ path, end: true }, to.split('?')[0]))

const sources = import.meta.glob('./**/*.{ts,tsx}', { query: '?raw', import: 'default', eager: true }) as Record<string, string>

it('has one route per address', () => {
  expect(real.length).toBeGreaterThan(40)
  expect(real.filter((path, i) => real.indexOf(path) !== i)).toEqual([])
  expect(routes.filter(path => path === '*').length).toBeLessThanOrEqual(1)
})

it('has a screen behind every menu item', () => {
  const items = NAV_TREE.flatMap(e => (e.kind === 'link' ? [e] : e.children.flatMap(c => (c.kind === 'link' ? [c] : c.items)))) as NavLeafItem[]
  expect(items.filter(item => !exists(item.to)).map(item => item.to)).toEqual([])
})

it('has a screen behind every role home', () => {
  const roles = ['receptionist', 'nurse', 'doctor', 'pharmacist', 'lab_technician', 'billing_officer', 'store_manager', 'auditor', 'super_admin']
  for (const plan of [() => true, () => false]) {
    expect(roles.map(role => homePath(role, plan)).filter(to => to && !exists(to))).toEqual([])
  }
})

it('has a screen behind every link in the code', () => {
  const links = Object.entries(sources).filter(([file]) => !/\.test\.tsx?$/.test(file)).flatMap(([file, code]) =>
    code.split('\n').filter(line => /\bto[=:]|\bnavigate\(/.test(line)).flatMap(line =>
      [...line.matchAll(/["'`](\/[a-z][^"'`]*)["'`]/g)].map(m => ({ file, to: m[1].replace(/\$\{[^}]*\}/g, 'x') }))))
  expect(links.length).toBeGreaterThan(60)
  const dead = links.filter(({ to }) => !exists(to))
  expect(dead).toEqual([])
})
