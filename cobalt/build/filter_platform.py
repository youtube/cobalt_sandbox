#!/usr/bin/env python3
# Copyright 2026 The Cobalt Authors. All Rights Reserved.
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Determines via gn analyze whether changed files affect a platform build."""

import argparse
import json
from pathlib import Path
import re
import subprocess
import sys
from typing import Optional

_INFRA_PREFIXES = (
    '.github/',
    '.gn',
    'DEPS',
    'build/',
    'build_overrides/',
    'testing/',
    'docker-compose.yaml',
    'cobalt/build/',
    'cobalt/devinfra/',
    'cobalt/docker/',
    'cobalt/testing/filters/',
    'cobalt/tools/',
    'starboard/build/',
    'starboard/tools/',
)

_HEADER_RE = re.compile(r'\.(h|hh|hpp|inc|inl|def)$')
_SOURCE_GLOBS = (
    '*.c',
    '*.cc',
    '*.cpp',
    '*.cxx',
    '*.m',
    '*.mm',
    '*.h',
    '*.hh',
    '*.hpp',
    '*.inc',
    '*.inl',
    '*.def',
)


def _expand_headers(files: list[str]) -> list[str]:
  """Appends repository source files directly including modified headers."""
  expanded = list(files)
  for header in files:
    if not _HEADER_RE.search(header):
      continue
    proc = subprocess.run(
        ['git', 'grep', '-lF', '-e', f'"{header}"', '--', *_SOURCE_GLOBS],
        capture_output=True,
        text=True,
        check=False,
    )
    if proc.returncode not in (0, 1):
      raise subprocess.CalledProcessError(
          proc.returncode, proc.args, output=proc.stdout, stderr=proc.stderr)
    expanded.extend(
        line.strip() for line in proc.stdout.splitlines() if line.strip())
  return list(dict.fromkeys(expanded))


def _resolve_targets(out_dir: str, targets: list[str]) -> dict[str, list[str]]:
  clean = [target for target in targets if target and target != 'null']
  bare = {
      target for target in clean
      if target != 'all' and not target.startswith('//') and ':' not in target
  }
  by_name: dict[str, list[str]] = {}
  if bare:
    ls_out = subprocess.check_output(
        ['gn', 'ls', out_dir, '--default-toolchain'], text=True)
    for raw in ls_out.splitlines():
      label = raw.strip()
      if not label.startswith('//') or ':' not in label:
        continue
      name = label.rsplit(':', 1)[1]
      if name in bare:
        by_name.setdefault(name, []).append(label)
  resolved: dict[str, list[str]] = {}
  for target in clean:
    if target == 'all' or target.startswith('//'):
      resolved[target] = [target]
    elif ':' in target:
      resolved[target] = [f'//{target}']
    elif target in by_name:
      resolved[target] = by_name[target]
    else:
      raise RuntimeError(f'Target not found in default toolchain: {target}')
  return resolved


def should_skip(out_dir: str,
                files: list[str],
                targets: list[str],
                test_targets: Optional[list[str]] = None) -> bool:
  if not files or any(f.startswith(_INFRA_PREFIXES) for f in files):
    return False
  expanded_files = _expand_headers(files)
  if any(f.startswith(_INFRA_PREFIXES) for f in expanded_files):
    return False
  clean_compile = [t.strip() for t in targets if t and t.strip() and t != 'null']
  clean_tests = [
      t.strip() for t in (test_targets or []) if t and t.strip() and t != 'null'
  ]
  if not clean_compile and not clean_tests:
    raise RuntimeError('At least one compile or test target is required')
  resolved = _resolve_targets(out_dir, [*clean_compile, *clean_tests])
  compile_labels = list(
      dict.fromkeys(lbl for t in clean_compile for lbl in resolved[t]))
  test_labels = list(
      dict.fromkeys(lbl for t in clean_tests for lbl in resolved[t]))
  in_file = Path(out_dir) / 'analyze_in.json'
  out_file = Path(out_dir) / 'analyze_out.json'
  in_file.write_text(
      json.dumps({
          'files': [
              f if f.startswith('//') else f'//{f}' for f in expanded_files
          ],
          'additional_compile_targets': compile_labels,
          'test_targets': test_labels,
      }),
      encoding='utf-8')
  # gn analyze can print WARNING messages to stdout; redirect them so stdout
  # only emits the final boolean consumed by GITHUB_OUTPUT.
  subprocess.check_call(
      ['gn', 'analyze', out_dir, in_file, out_file], stdout=sys.stderr)
  result = json.loads(out_file.read_text(encoding='utf-8'))
  if result.get('error') is not None or result.get('invalid_targets'):
    raise RuntimeError(f'gn analyze error: {json.dumps(result)}')
  status = result.get('status')
  if status == 'No dependency':
    return True
  if status in ('Found dependency', 'Found dependency (all)'):
    return False
  raise RuntimeError(f'Unexpected gn analyze status: {status!r}')


def _load_test_targets(path: str) -> list[str]:
  if not path:
    return []
  data = json.loads(Path(path).read_text(encoding='utf-8'))
  return [
      entry['target'].strip()
      for entry in data
      if isinstance(entry, dict) and isinstance(entry.get('target'), str) and
      entry['target'].strip()
  ]


def main():
  parser = argparse.ArgumentParser(description=__doc__)
  parser.add_argument(
      '--out-dir',
      required=True,
      help='Path to GN output directory for live gn analyze.')
  parser.add_argument('--changed-files', required=True)
  parser.add_argument('--targets', default='[]')
  parser.add_argument('--test-targets-json', default='')
  args = parser.parse_args()

  files = [
      line.strip()
      for line in Path(args.changed_files).read_text(
          encoding='utf-8').splitlines()
      if line.strip()
  ]
  targets = json.loads(args.targets)
  test_targets = _load_test_targets(args.test_targets_json)
  skip = should_skip(args.out_dir, files, targets, test_targets)
  print('true' if skip else 'false')


if __name__ == '__main__':
  main()
