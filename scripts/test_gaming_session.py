"""Gaming Mode hooks. Every system command is faked."""
import contextlib
import importlib.machinery
import importlib.util
import io
import json
import os
from pathlib import Path
import tempfile
import tomllib
from types import SimpleNamespace
import unittest
from unittest.mock import patch

FILES = Path(__file__).resolve().parents[1] / 'files/gaming/session'


def load(name):
    loader = importlib.machinery.SourceFileLoader(name.replace('-', '_'), str(FILES / name))
    module = importlib.util.module_from_spec(importlib.util.spec_from_loader(loader.name, loader))
    loader.exec_module(module)
    return module


with patch('sys.dont_write_bytecode', True):
    switch = load('cosmic-session-switch')
    update = load('os-update')


class Switch(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        for name, path in (('OPT_IN', 'opt-in'), ('STATE', 'state'), ('CONFIG', 'state/greetd.toml'),
                           ('DROPIN', 'greetd.service.d/switch.conf')):
            self.enterContext(patch.object(switch, name, self.root / path))
        self.run = self.enterContext(patch.object(switch.subprocess, 'run'))

    def ask(self, target='gaming', uid=1000, name='user', owner='1000'):
        with patch.object(switch.pwd, 'getpwuid', return_value=SimpleNamespace(pw_name=name)), \
                patch.object(switch, 'active_session', return_value=('7', owner)), \
                patch.dict(os.environ, {'PKEXEC_UID': str(uid)}), \
                contextlib.redirect_stderr(io.StringIO()):
            return switch.main([target])

    def test_only_the_opted_in_active_user_can_switch(self):
        self.assertEqual(self.ask(), 3)
        switch.OPT_IN.touch()
        for bad in ({'uid': 0}, {'uid': 950}, {'owner': '1001'}, {'name': 'a"\nb'}, {'target': 'shell'}):
            with self.subTest(**bad):
                self.assertEqual(self.ask(**bad), 3)
        self.run.assert_not_called()
        self.assertEqual(self.ask(), 0)
        self.assertEqual(self.run.call_args.args[0][-4:], ['--run', 'gaming', 'user', '7'])

    def test_worker_cannot_be_reached_through_pkexec(self):
        with patch.dict(os.environ, {'PKEXEC_UID': '1000'}), patch.object(switch, 'switch') as worker, \
                contextlib.redirect_stderr(io.StringIO()):
            self.assertEqual(switch.main(['--run', 'gaming', 'root', '7']), 2)
        worker.assert_not_called()

    def test_configuration_is_used_once_and_removed_on_failure(self):
        seen = {}

        def run(command, **_):
            if command[:2] == ['systemctl', 'restart']:
                seen.update(tomllib.loads(switch.CONFIG.read_text()))
                self.assertIn(str(switch.CONFIG), switch.DROPIN.read_text())
                raise RuntimeError('greetd failed')
            return SimpleNamespace(returncode=0, stdout='closing\n')

        self.run.side_effect = run
        with self.assertRaises(RuntimeError):
            switch.switch('desktop', 'user', '7')
        self.assertEqual(seen['initial_session']['user'], 'user')
        self.assertTrue(seen['initial_session']['command'].endswith('/usr/bin/start-cosmic'))
        self.assertEqual(seen['default_session']['user'], 'cosmic-greeter')
        self.assertFalse(switch.DROPIN.exists() or switch.CONFIG.exists())

    def test_session_that_never_ends_leaves_greetd_alone(self):
        with patch.object(switch, 'wait', return_value=False), self.assertRaises(TimeoutError):
            switch.switch('desktop', 'user', '7')
        self.run.assert_not_called()


class Update(unittest.TestCase):
    booted = {'image': {'imageDigest': 'sha256:old', 'image': {'image': 'example.org/os:nightly', 'transport': 'registry'}}}

    def call(self, action, **status):
        out = io.StringIO()
        with patch.object(update, 'status', return_value={'booted': self.booted, **status}), \
                contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
            return update.main([action]), out.getvalue()

    def test_check_reports_only_updates_that_are_not_staged(self):
        with patch.object(update, 'remote', return_value=('sha256:new', '2026.12', 4)):
            self.assertEqual(self.call('check'), (0, 'Update available: 2026.12\n'))
            self.assertEqual(self.call('check', staged=self.booted), (7, ''))
        with patch.object(update, 'remote', return_value=('sha256:old', '2026.11', 4)):
            self.assertEqual(self.call('check'), (7, ''))
        with patch.object(update, 'remote', side_effect=OSError('offline')):
            self.assertEqual(self.call('check'), (1, ''))

    def test_progress_counts_layers_and_failure_is_not_complete(self):
        def bootc(code):
            def popen(command, pass_fds, **_):
                for steps in (0, 1, 1, 4):
                    os.write(pass_fds[0], json.dumps({'type': 'ProgressBytes', 'steps': steps, 'stepsCached': 1}).encode() + b'\n')
                return SimpleNamespace(wait=lambda: code)
            return popen

        with patch.object(update, 'remote', return_value=('sha256:new', '2026.12', 5)):
            with patch.object(update.subprocess, 'Popen', side_effect=bootc(0)):
                self.assertEqual(self.call('update'), (0, '0%\n20%\n40%\n99%\n100%\n'))
            with patch.object(update.subprocess, 'Popen', side_effect=bootc(1)):
                self.assertEqual(self.call('update'), (1, '0%\n20%\n40%\n99%\n'))
