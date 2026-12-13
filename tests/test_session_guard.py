import subprocess
import sys
import unittest

from telegram_config import BASE_DIR, session_guard


class SessionGuardTests(unittest.TestCase):
    def test_other_process_cannot_acquire_session_while_locked(self):
        with session_guard():
            result = subprocess.run([
                sys.executable, '-c',
                'from telegram_config import session_guard\nwith session_guard():\n    print("acquired")',
            ], cwd=BASE_DIR, capture_output=True, text=True, timeout=10)
        self.assertNotEqual(result.returncode, 0)
        self.assertIn('session is busy', result.stderr)
        self.assertNotIn('acquired', result.stdout)

    def test_guard_released_after_error(self):
        with self.assertRaises(ValueError):
            with session_guard():
                raise ValueError('test')
        with session_guard():
            pass


if __name__ == '__main__':
    unittest.main()
