import test from 'node:test'
import assert from 'node:assert/strict'
import { placeOf, sceneState } from '../src/scene-state.ts'

const up = { storefront: 'up', orders: 'up', inventory: 'up', payments: 'up' }
const view = (current: unknown, extra = {}) => ({ current, services: up, vitals: { success_rate: 1, p95_ms: 200 }, pulse: [], memory: { incidents: [] }, ...extra }) as never
const check = { n: 2, kind: 'check', tool: 'service_logs', args: { service: 'orders' } }
const diagnosis = { n: 3, kind: 'diagnosis', service: 'payments' }

test('the agent flies to what it is checking', () => {
  assert.equal(placeOf('bank_check', {}), 'bank')
  assert.equal(placeOf('recent_changes', {}), 'all')
  assert.equal(sceneState(view({ id: 'a', status: 'investigating', events: [check] }), 0).focus, 'orders')
  assert.equal(sceneState(view(null), 0).focus, null)
})

test('a service is blamed only while a diagnosis stands, and shown fixed only after recovery', () => {
  const at = (status: string) => sceneState(view({ id: 'a', status, events: [check, diagnosis] }), 0)
  assert.deepEqual([at('awaiting_approval').suspect, at('awaiting_approval').cured], ['payments', null])
  assert.deepEqual([at('investigating').suspect, at('resolved').suspect, at('resolved').cured], [null, null, 'payments'])
})

test('only the last full second of orders is launched', () => {
  const s = sceneState(view(null, { pulse: [{ t: -2, ok: 9, bad: 9 }, { t: -1, ok: 4, bad: 1 }, { t: 0, ok: 2, bad: 0 }] }), 5500)
  assert.deepEqual([s.ok, s.bad, s.second], [4, 1, 5])
})

test('the ground ripples when customers notice and when the shop recovers, and at no other time', () => {
  const at = (...events: unknown[]) => sceneState(view({ id: 'a', status: 'investigating', events }), 0).shock
  assert.equal(at(), '')
  assert.equal(at({ kind: 'detected' }), 'a broke')
  assert.equal(at({ kind: 'detected' }, { kind: 'verified', recovered: false }), 'a broke')
  assert.equal(at({ kind: 'detected' }, { kind: 'verified', recovered: true }), 'a recovered')
})
