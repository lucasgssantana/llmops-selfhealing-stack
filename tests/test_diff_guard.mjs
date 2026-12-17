import test from 'node:test';
import assert from 'node:assert/strict';
import fs from 'node:fs';

const wf = JSON.parse(fs.readFileSync('workflows/07_quality_gate_diff_guard.json', 'utf8'));
const node = wf.nodes.find((n) => n.id === 'qg-diff-guard-js');
const runGuard = (p) => new Function('$input', node.parameters.jsCode)({ first: () => ({ json: p }) })[0].json;

test('exact match passes', () => {
  assert.equal(runGuard({ original_text: 'A=91 B=147', candidate_text: 'A=91 B=147' }).status, 'PASS');
});
test('variable swap fails even with strict_order=false', () => {
  const r = runGuard({ original_text: 'A=91 B=147', candidate_text: 'A=147 B=91', strict_order: false });
  assert.equal(r.status, 'FAILED');
  assert.ok(r.violations.some((v) => v.code === 'variable_binding_mismatch'));
});
test('omission fails', () => {
  const r = runGuard({ original_text: 'A=91 B=147', candidate_text: 'A=91' });
  assert.equal(r.status, 'FAILED');
  assert.ok(r.violations.some((v) => v.code === 'numeric_omission'));
});
test('drift fails', () => {
  const r = runGuard({ original_text: 'A=91 B=147', candidate_text: 'A=92 B=147' });
  assert.equal(r.status, 'FAILED');
  assert.ok(r.violations.some((v) => v.code === 'numeric_drift'));
});
test('duplication fails', () => {
  const r = runGuard({ original_text: '91 and 147', candidate_text: '91 and 91' });
  assert.equal(r.status, 'FAILED');
  assert.ok(r.violations.some((v) => v.code === 'numeric_omission'));
});
test('legitimate reorder preserving bindings passes when strict_order=false', () => {
  const r = runGuard({ original_text: 'CFI=0.962, RMSEA=0.041', candidate_text: 'RMSEA=0.041, CFI=0.962', strict_order: false });
  assert.equal(r.status, 'PASS');
});
test('scientific notation and PT-BR decimal comma normalize cleanly', () => {
  const r = runGuard({ original_text: 'p = 1.2e-4, CFI = 0.962', candidate_text: 'p = 1,2e-4, CFI = 0,962' });
  assert.equal(r.status, 'PASS');
});
