export type Service = 'storefront' | 'orders' | 'inventory' | 'payments'
export type Status = 'breaking' | 'investigating' | 'awaiting_approval' | 'repairing' | 'resolved' | 'unresolved'
export interface Fix { action: string; service: Service; key: string | null; text: string }
export interface Usage { calls: number; tokens_in: number; tokens_out: number; cost_usd: number }
export interface PastCase {
  id: string; cause: string; service: Service; explanation: string; symptom_text: string; fix_text: string
  steps: number; seconds: number; tokens: number; at: number; similarity?: number; checks: { tool: string; args: Record<string, string> }[]
}
export type RunEvent = { n: number; at: number } & (
  | { kind: 'detected'; text: string; success_rate: number; p95_ms: number }
  | { kind: 'recalled'; incidents: PastCase[] }
  | { kind: 'check'; id: string; tool: string; args: Record<string, string>; why: string; result: Record<string, any>; ms: number }
  | { kind: 'diagnosis'; cause: string; service: Service; explanation: string; evidence: string[]; fix: Fix }
  | { kind: 'approved'; by: string }
  | { kind: 'rejected'; by: string; reason: string }
  | { kind: 'repairing'; fix: string }
  | { kind: 'repair_refused'; reason: string }
  | { kind: 'verified'; recovered: boolean; success_rate: number; p95_ms: number }
  | { kind: 'remembered'; cause: string }
  | { kind: 'gave_up'; reason: string })
export interface Incident {
  id: string; at: number; status: Status; symptom: string; events: RunEvent[]
  checks?: number; seconds?: number; usage?: Usage; used_memory?: boolean
  truth?: { fault: string; cause: string; service: Service; fix: Fix; lookalike: string | null }
}
export interface Beat { t: number; ok: number; bad: number; ms: number }
export interface View {
  investigator: { name: string; is_language_model: boolean }
  memory: { kind: string; incidents: PastCase[] }
  services: Record<Service, string>
  vitals: { checkouts: number; success_rate: number | null; p95_ms: number | null }
  pulse: Beat[]
  resetting: boolean
  current: Incident | null
  past: Incident[]
}
export interface Arm { n: number; cause_accuracy: number; fix_accuracy: number; resolved: number; mean_checks: number; mean_tokens: number; mean_cost_usd: number }
export interface Benchmark { investigator: string; is_language_model: boolean; memory: string; date: string; summary: Record<string, Record<string, Arm>> }
export interface SymptomGroup { symptom: string; faults: string[] }
