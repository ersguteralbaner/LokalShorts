"""Check and repair the local TalkNet audio dependencies, without touching other apps."""
import subprocess
import sys

# Run in a fresh process: a failed import may leave partially imported modules
# in memory, and installing a wheel cannot fix those in the current process.
PROBE = """
import numpy as np
import scipy
from video.asd import mfcc
features = mfcc(np.sin(np.arange(16000, dtype=np.float32) * 0.1))
assert features.ndim == 2 and features.shape[1] == 13 and np.isfinite(features).all(), 'MFCC test failed'
print('TalkNet-Audiotest erfolgreich (SciPy ' + scipy.__version__ + ', 13 MFCC-Baender).', flush=True)
"""


def ensure_dependencies():
    probe = [sys.executable, '-c', PROBE]
    result = subprocess.run(probe, capture_output=True, text=True)
    if result.returncode == 0:
        print(result.stdout.strip(), flush=True)
        return 0
    print('TalkNet-Audiobibliotheken fehlen oder sind nicht funktionsfaehig. Automatische Reparatur...', flush=True)
    if result.stderr:
        print(result.stderr.strip(), flush=True)
    # No --upgrade: keep existing compatible packages. Only install into the
    # interpreter that the app launcher selected (.venv on Windows).
    installed = subprocess.run([sys.executable, '-m', 'pip', 'install',
                                '--disable-pip-version-check', '--only-binary=scipy',
                                'scipy>=1.10,<2', 'python_speech_features>=0.6,<1'])
    if installed.returncode != 0:
        print('TalkNet-Reparatur fehlgeschlagen. Internetverbindung pruefen und Start.cmd erneut ausfuehren.', flush=True)
        return installed.returncode
    result = subprocess.run(probe)
    if result.returncode != 0:
        print('TalkNet-Audiotest nach Installation fehlgeschlagen; Details stehen oben.', flush=True)
    return result.returncode


if __name__ == '__main__':
    sys.exit(ensure_dependencies())
