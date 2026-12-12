import subprocess
import sys
import unittest
from unittest.mock import patch
from scripts.ensure_speaker_dependencies import ensure_dependencies, PROBE


def result(code=0, stdout='', stderr=''):
    return subprocess.CompletedProcess([], code, stdout, stderr)


class SpeakerDependencyRepairTests(unittest.TestCase):
    @patch('scripts.ensure_speaker_dependencies.subprocess.run')
    def test_existing_dependencies_no_pip(self, run):
        run.return_value = result(stdout='TalkNet-Audiotest erfolgreich')
        self.assertEqual(ensure_dependencies(), 0)
        run.assert_called_once_with([sys.executable, '-c', PROBE], capture_output=True, text=True)

    @patch('scripts.ensure_speaker_dependencies.subprocess.run')
    def test_missing_scipy_installs_and_retests(self, run):
        run.side_effect = [result(1, stderr="No module named 'scipy'"), result(), result()]
        self.assertEqual(ensure_dependencies(), 0)
        command = run.call_args_list[1].args[0]
        self.assertEqual(command[:4], [sys.executable, '-m', 'pip', 'install'])
        self.assertIn('scipy>=1.10,<2', command)
        self.assertIn('python_speech_features>=0.6,<1', command)
        self.assertNotIn('--upgrade', command)
        self.assertEqual(run.call_args_list[2].args[0], [sys.executable, '-c', PROBE])

    @patch('scripts.ensure_speaker_dependencies.subprocess.run')
    def test_install_failure_is_not_ignored(self, run):
        run.side_effect = [result(1), result(7)]
        self.assertEqual(ensure_dependencies(), 7)
        self.assertEqual(run.call_count, 2)

    @patch('scripts.ensure_speaker_dependencies.subprocess.run')
    def test_broken_mfcc_after_install_fails(self, run):
        run.side_effect = [result(1), result(), result(1)]
        self.assertEqual(ensure_dependencies(), 1)


if __name__ == '__main__':
    unittest.main()
