import test from 'node:test'
import assert from 'node:assert/strict'
import { byCause, checkLabel, condition, finding, firstTime, heartbeat } from '../src/describe.ts'

test('checks read as questions', () => {
  assert.equal(checkLabel('service_logs', { service: 'orders' }), 'What is orders logging?')
  assert.equal(checkLabel('some_new_check'), 'Some new check')
})

test('findings say what was found, not what was returned', () => {
  assert.equal(finding('service_health', { orders: 'up', payments: 'not responding' }), 'Payments not responding')
  assert.equal(finding('service_logs', { problems: [{ message: 'request validation failed', missing: ['quantity'], count: 1 }] }), 'Request validation failed (missing quantity), 1 time')
  assert.equal(finding('service_config', { settings: { a: { current: 1, last_known_good: 16, changed: true }, b: { changed: false } } }), 'a is 1, was 16')
  assert.equal(finding('database_check', { indexes_on_movements: [], running_jobs: [], lock_wait_ms: 2 }), 'The stock index is missing')
  assert.equal(finding('database_check', { indexes_on_movements: null, running_jobs: ['stock-recount'], lock_wait_ms: 900 }), 'The database is locked; stock-recount is running; waited 900 ms for a lock')
  assert.equal(finding('bank_check', { primary: { ms: 1905 }, backup: { ms: 173 } }), 'Primary answers in 1905 ms, backup answers in 173 ms')
  assert.equal(finding('anything', { error: 'no such check' }), 'No such check')
})

test('a secret setting is never spelled out', () => {
  const text = finding('service_config', { settings: { bank_key: { current: 'hidden', last_known_good: 'hidden', changed: true } } })
  assert.equal(text, 'bank_key was changed')
})

test('the heartbeat separates good seconds from bad ones', () => {
  const flat = heartbeat([], 900, 100)
  assert.equal(flat.bad, '')
  const mixed = heartbeat([{ t: -5, ok: 4, bad: 0, ms: 200 }, { t: -4, ok: 0, bad: 4, ms: 200 }], 900, 100)
  assert.ok(mixed.good.length > flat.good.length)
  assert.equal(mixed.bad.match(/M/g)?.length, 1)
})

const view = (status: string | null, ok = 1) => ({ current: status && { status }, vitals: { success_rate: ok, p95_ms: 200, checkouts: 4 } }) as never

test('the headline follows the incident first, then the vitals', () => {
  assert.equal(condition(view('awaiting_approval')).text, 'The agent needs your decision')
  assert.equal(condition(view(null)).tone, 'well')
  assert.equal(condition(view('resolved', 0.5)).text, 'Recovering')
})

test('the comparison uses the first time the same cause was solved', () => {
  const past = (id: string, cause: string, at: number) => ({ id, cause, at }) as never
  const cases = [past('c', 'a', 3), past('b', 'a', 2), past('a', 'a', 1), past('x', 'z', 9)]
  const now = (id: string, cause: string) => ({ id, truth: { cause } }) as never
  assert.equal(firstTime(now('c', 'a'), cases)?.id, 'a')
  assert.equal(firstTime(now('x', 'z'), cases), null)
  assert.deepEqual(byCause(cases).map((g) => [g.cause, g.runs.length]), [['z', 1], ['a', 3]])
})
