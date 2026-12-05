import assert from 'node:assert/strict';
import { spawnSync } from 'node:child_process';
import {
  existsSync,
  lstatSync,
  mkdirSync,
  mkdtempSync,
  readFileSync,
  realpathSync,
  rmSync,
  symlinkSync,
  writeFileSync,
} from 'node:fs';
import os from 'node:os';
import path from 'node:path';
import test from 'node:test';
import { fileURLToPath } from 'node:url';

const SCRIPT_SOURCE = readFileSync(
  fileURLToPath(new URL('./setup_agent_skills.mjs', import.meta.url)),
  'utf8',
);

function makeRoot(t) {
  const root = mkdtempSync(path.join(os.tmpdir(), 'dc-skill-links-'));
  t.after(() => rmSync(root, { recursive: true, force: true }));
  mkdirSync(path.join(root, 'scripts'), { recursive: true });
  writeFileSync(path.join(root, 'scripts', 'setup_agent_skills.mjs'), SCRIPT_SOURCE, 'utf8');
  for (const name of ['alpha', 'beta']) {
    const dir = path.join(root, 'skills', name);
    mkdirSync(dir, { recursive: true });
    writeFileSync(path.join(dir, 'SKILL.md'), `# ${name}\n`, 'utf8');
  }
  return root;
}

function run(root, args = []) {
  return spawnSync(process.execPath, [path.join(root, 'scripts', 'setup_agent_skills.mjs'), ...args], {
    encoding: 'utf8',
  });
}

function link(root, host, name, target) {
  const linkPath = path.join(root, host, 'skills', name);
  mkdirSync(path.dirname(linkPath), { recursive: true });
  symlinkSync(target, linkPath, 'junction');
  return linkPath;
}

test('creates junctions for both hosts and --check passes', (t) => {
  const root = makeRoot(t);
  const result = run(root);
  assert.equal(result.status, 0, result.stderr);
  for (const host of ['.agents', '.claude']) {
    for (const name of ['alpha', 'beta']) {
      const linkPath = path.join(root, host, 'skills', name);
      assert.equal(lstatSync(linkPath).isSymbolicLink(), true);
      assert.equal(realpathSync(linkPath), realpathSync(path.join(root, 'skills', name)));
    }
  }
  assert.equal(run(root, ['--check']).status, 0);
});

test('repeat run is idempotent', (t) => {
  const root = makeRoot(t);
  assert.equal(run(root).status, 0);
  const second = run(root);
  assert.equal(second.status, 0, second.stderr);
  assert.match(second.stdout, /: ok/);
});

test('--check fails when links are missing', (t) => {
  const root = makeRoot(t);
  const result = run(root, ['--check']);
  assert.equal(result.status, 1);
  assert.match(result.stdout, /missing/);
});

test('refuses to replace a real directory and preserves its files', (t) => {
  const root = makeRoot(t);
  const victim = path.join(root, '.agents', 'skills', 'alpha');
  mkdirSync(victim, { recursive: true });
  const important = path.join(victim, 'important.txt');
  writeFileSync(important, 'keep me', 'utf8');

  const result = run(root);

  assert.equal(result.status, 1);
  assert.equal(readFileSync(important, 'utf8'), 'keep me');
  assert.match(result.stderr, /拒绝替换/);
});

test('repairs a wrong junction without touching its target', (t) => {
  const root = makeRoot(t);
  const wrongTarget = path.join(root, 'wrong-target');
  mkdirSync(wrongTarget, { recursive: true });
  writeFileSync(path.join(wrongTarget, 'keep.txt'), 'keep', 'utf8');
  const linkPath = link(root, '.agents', 'alpha', wrongTarget);

  const result = run(root);

  assert.equal(result.status, 0, result.stderr);
  assert.equal(realpathSync(linkPath), realpathSync(path.join(root, 'skills', 'alpha')));
  assert.equal(readFileSync(path.join(wrongTarget, 'keep.txt'), 'utf8'), 'keep');
});

test('removes stale links but preserves stale real directories', (t) => {
  const root = makeRoot(t);
  const wrongTarget = path.join(root, 'wrong-target');
  mkdirSync(wrongTarget, { recursive: true });
  const stale = link(root, '.agents', 'old-skill', wrongTarget);
  const realDir = path.join(root, '.claude', 'skills', 'real-data');
  mkdirSync(realDir, { recursive: true });
  writeFileSync(path.join(realDir, 'keep.txt'), 'keep', 'utf8');

  const result = run(root);

  assert.equal(result.status, 0, result.stderr);
  assert.equal(existsSync(stale), false);
  assert.equal(readFileSync(path.join(realDir, 'keep.txt'), 'utf8'), 'keep');
});

test('--check detects stale links', (t) => {
  const root = makeRoot(t);
  assert.equal(run(root).status, 0);
  const wrongTarget = path.join(root, 'wrong-target');
  mkdirSync(wrongTarget, { recursive: true });
  link(root, '.agents', 'old-skill', wrongTarget);

  const result = run(root, ['--check']);

  assert.equal(result.status, 1);
  assert.match(result.stdout, /stale/);
});
