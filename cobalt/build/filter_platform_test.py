#!/usr/bin/env python3
# Copyright 2026 The Cobalt Authors. All Rights Reserved.
# Use of this source code is governed by a BSD-style license that can be
# found in the LICENSE file.
"""Unit tests for filter_platform.py."""

import io
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

from cobalt.build import filter_platform


class FilterPlatformTest(unittest.TestCase):

  def test_infra_prefixes_never_skipped(self):
    infra_files = [
        '.github/workflows/main.yaml',
        'build/config/BUILD.gn',
        'build_overrides/build.gni',
        'DEPS',
        'cobalt/build/gn.py',
        'cobalt/devinfra/github/test.py',
        'cobalt/testing/filters/linux.filter',
        'starboard/tools/build.py',
    ]
    for infra_file in infra_files:
      with self.subTest(infra_file=infra_file):
        self.assertFalse(
            filter_platform.should_skip('out/dummy', [infra_file], ['cobalt']))

  def test_empty_files_never_skipped(self):
    self.assertFalse(filter_platform.should_skip('out/dummy', [], ['cobalt']))

  @mock.patch('subprocess.check_output')
  @mock.patch('subprocess.check_call')
  def test_should_skip_gn_analyze_no_dependency(self, mock_call, mock_output):
    mock_output.return_value = '//cobalt:cobalt\n'
    with tempfile.TemporaryDirectory() as tmp_dir:
      out_dir = Path(tmp_dir)

      # simulate gn analyze writing analyze_out.json
      def fake_analyze(cmd, stdout=None):
        self.assertIs(stdout, sys.stderr)
        out_json = Path(cmd[4])
        out_json.write_text(
            json.dumps({'status': 'No dependency'}), encoding='utf-8')

      mock_call.side_effect = fake_analyze
      self.assertTrue(
          filter_platform.should_skip(
              str(out_dir), ['starboard/android/audio.cc'], ['cobalt']))

  @mock.patch('subprocess.check_output')
  @mock.patch('subprocess.check_call')
  def test_should_skip_gn_analyze_found_dependency(self, mock_call,
                                                   mock_output):
    with tempfile.TemporaryDirectory() as tmp_dir:
      out_dir = Path(tmp_dir)

      for status in ('Found dependency', 'Found dependency (all)'):
        with self.subTest(status=status):

          def fake_analyze(cmd, stdout=None, status=status):
            self.assertIs(stdout, sys.stderr)
            out_json = Path(cmd[4])
            out_json.write_text(json.dumps({'status': status}), encoding='utf-8')

          mock_call.side_effect = fake_analyze
          self.assertFalse(
              filter_platform.should_skip(
                  str(out_dir), ['cobalt/browser/main.cc'],
                  ['//cobalt:cobalt']))
          mock_output.assert_not_called()

  @mock.patch('subprocess.run')
  @mock.patch('subprocess.check_call')
  def test_header_expansion(self, mock_call, mock_run):
    mock_run.return_value = subprocess.CompletedProcess(
        args=['git', 'grep'],
        returncode=0,
        stdout='cobalt/browser/foo.cc\n\ncobalt/browser/foo.cc\n',
        stderr='',
    )
    with tempfile.TemporaryDirectory() as tmp_dir:
      out_dir = Path(tmp_dir)

      def fake_analyze(cmd, stdout=None):
        self.assertIs(stdout, sys.stderr)
        Path(cmd[4]).write_text(
            json.dumps({'status': 'Found dependency'}), encoding='utf-8')

      mock_call.side_effect = fake_analyze
      self.assertFalse(
          filter_platform.should_skip(
              str(out_dir), ['cobalt/browser/foo.h'], ['//cobalt:cobalt']))
      mock_run.assert_called_once()
      in_json = json.loads(
          (out_dir / 'analyze_in.json').read_text(encoding='utf-8'))
      self.assertEqual(in_json['files'], [
          '//cobalt/browser/foo.h',
          '//cobalt/browser/foo.cc',
      ])

  @mock.patch('subprocess.run')
  @mock.patch('subprocess.check_call')
  def test_header_expansion_into_infra_prefix_never_skipped(
      self, mock_call, mock_run):
    mock_run.return_value = subprocess.CompletedProcess(
        args=['git', 'grep'],
        returncode=0,
        stdout='cobalt/tools/helper.cc\n',
        stderr='',
    )
    self.assertFalse(
        filter_platform.should_skip('out/dummy', ['some/header.h'],
                                    ['//cobalt:cobalt']))
    mock_call.assert_not_called()

  @mock.patch('subprocess.run')
  @mock.patch('subprocess.check_call')
  def test_header_expansion_git_grep_error_raises(self, mock_call, mock_run):
    mock_run.return_value = subprocess.CompletedProcess(
        args=['git', 'grep'], returncode=2, stdout='', stderr='fatal')
    with self.assertRaises(subprocess.CalledProcessError):
      filter_platform.should_skip('out/dummy', ['some/header.h'],
                                  ['//cobalt:cobalt'])
    mock_call.assert_not_called()

  @mock.patch('subprocess.check_output')
  @mock.patch('subprocess.check_call')
  def test_target_formatting_and_test_targets(self, mock_call, mock_output):
    mock_output.return_value = (
        'WARNING something non-label\n'
        '//third_party/breakpad:dump_syms\n'
        '//cobalt:cobalt_loaded_content\n'
        '//cobalt/updater:crash_sandbox_loaded_content\n'
        '//chrome/test/chromedriver:chromedriver\n'
        '//build/fuchsia/cipd:chromedriver\n'
        '//cobalt:other\n')
    with tempfile.TemporaryDirectory() as tmp_dir:
      out_dir = Path(tmp_dir)

      def fake_analyze(cmd, stdout=None):
        self.assertIs(stdout, sys.stderr)
        out_json = Path(cmd[4])
        out_json.write_text(
            json.dumps({'status': 'No dependency'}), encoding='utf-8')

      mock_call.side_effect = fake_analyze
      filter_platform.should_skip(
          str(out_dir), ['some/file with spaces.cc'], [
              'cobalt:gn_all', '//starboard:nplb', 'dump_syms',
              'cobalt_loaded_content', 'chromedriver', 'dump_syms', 'all', '',
              'null'
          ], ['base:base_unittests', '//cobalt:cobalt_unittests'])
      mock_output.assert_called_once_with(
          ['gn', 'ls', str(out_dir), '--default-toolchain'], text=True)
      in_json = json.loads(
          (out_dir / 'analyze_in.json').read_text(encoding='utf-8'))
      self.assertEqual(in_json['additional_compile_targets'], [
          '//cobalt:gn_all',
          '//starboard:nplb',
          '//third_party/breakpad:dump_syms',
          '//cobalt:cobalt_loaded_content',
          '//chrome/test/chromedriver:chromedriver',
          '//build/fuchsia/cipd:chromedriver',
          'all',
      ])
      self.assertEqual(in_json['test_targets'], [
          '//base:base_unittests',
          '//cobalt:cobalt_unittests',
      ])
      self.assertEqual(in_json['files'], ['//some/file with spaces.cc'])

  @mock.patch('subprocess.check_output')
  @mock.patch('subprocess.check_call')
  def test_unresolved_bare_target_raises(self, mock_call, mock_output):
    mock_output.return_value = '//cobalt:gn_all\n'
    with tempfile.TemporaryDirectory() as tmp_dir:
      with self.assertRaisesRegex(RuntimeError, 'missing_target'):
        filter_platform.should_skip(tmp_dir, ['some/file.cc'],
                                    ['missing_target'])
      mock_call.assert_not_called()

  def test_empty_targets_raises(self):
    with self.assertRaisesRegex(RuntimeError, 'At least one'):
      filter_platform.should_skip('out/dummy', ['some/file.cc'], [], [])

  @mock.patch('subprocess.check_call')
  def test_gn_analyze_errors_and_bad_status_raise(self, mock_call):
    cases = [
        {'error': 'Target not found'},
        {'error': ''},
        {'status': 'No dependency', 'invalid_targets': ['//bad:target']},
        {'status': 'Unknown status'},
    ]
    with tempfile.TemporaryDirectory() as tmp_dir:
      out_dir = Path(tmp_dir)
      for payload in cases:
        with self.subTest(payload=payload):

          def fake_analyze(cmd, stdout=None, payload=payload):
            self.assertIs(stdout, sys.stderr)
            out_json = Path(cmd[4])
            out_json.write_text(json.dumps(payload), encoding='utf-8')

          mock_call.side_effect = fake_analyze
          with self.assertRaises(RuntimeError):
            filter_platform.should_skip(
                str(out_dir), ['some/file.cc'], ['//cobalt'])

  @mock.patch('cobalt.build.filter_platform.should_skip', return_value=True)
  def test_main_preserves_spaces_and_loads_test_targets(self, mock_skip):
    with tempfile.TemporaryDirectory() as tmp_dir:
      changed = Path(tmp_dir) / 'changed.txt'
      changed.write_text(
          'dir/file with spaces.cc\n\ndir/other.cc\n', encoding='utf-8')
      test_targets = Path(tmp_dir) / 'test_targets.json'
      test_targets.write_text(
          json.dumps([
              {'disabled': {'foo': 'bar'}},
              {'target': 'base:base_unittests'},
              {'target': '  '},
              {'internal_target': 'yts'},
          ]),
          encoding='utf-8')
      argv = [
          'filter_platform.py',
          '--out-dir',
          tmp_dir,
          '--changed-files',
          str(changed),
          '--targets',
          '["cobalt:gn_all"]',
          '--test-targets-json',
          str(test_targets),
      ]
      stdout = io.StringIO()
      with mock.patch.object(sys, 'argv', argv), mock.patch.object(
          sys, 'stdout', stdout):
        filter_platform.main()
      mock_skip.assert_called_once_with(
          tmp_dir,
          ['dir/file with spaces.cc', 'dir/other.cc'],
          ['cobalt:gn_all'],
          ['base:base_unittests'],
      )
      self.assertEqual(stdout.getvalue(), 'true\n')


if __name__ == '__main__':
  unittest.main()
