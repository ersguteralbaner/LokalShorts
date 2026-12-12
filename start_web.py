"""Run Kitty as a local web server (no Electron)."""
import argparse, os, sys, threading, webbrowser, socket, time
from pathlib import Path
p=argparse.ArgumentParser();p.add_argument('--lan',action='store_true');p.add_argument('--no-browser',action='store_true');a=p.parse_args()
root=Path(__file__).resolve().parent; os.chdir(root)
# Refuse to start with a mixed-version installation.
from scripts.check_web_release import verify_release
try:
    verify_release(root)
except (OSError, ValueError, RuntimeError) as exc:
    sys.exit(str(exc))
# Refuse to start with an older, partially updated password middleware.
from server import browser_web
if getattr(browser_web, 'WEB_LAN_RELEASE', None) != '0.1.40':
    sys.exit('LAN-Fix unvollstaendig: server/browser_web.py im aktuellen App-Ordner ersetzen.')
print('LokalShorts Kitty Web 0.1.40 | Ordner:', root, flush=True)
if not (root/'ui/webdist/index.html').is_file():sys.exit('Frontend fehlt. Bitte Setup.cmd ausführen.')
# Do not inherit a previous session's LAN mode.
os.environ.pop('KITTY_WEB_LAN_PASSWORD',None)
os.environ['KITTY_WEB_LAN']='1' if a.lan else '0'
if a.lan:
    print('LAN ohne Passwort: http://<PC-IP>:43116 – nur im vertrauenswürdigen Heimnetz.',flush=True)
    try:
        with socket.socket(socket.AF_INET,socket.SOCK_DGRAM) as s:
            s.connect(('192.0.2.1',80));print('Adresse:',f'http://{s.getsockname()[0]}:43116/?lan=019',flush=True)
    except OSError:pass
os.environ['KITTY_WEB_MODE']='1'
os.environ['CLIPS_STUDIO_DATA_DIR']=str(root/'Projekte')
os.environ['CLIPS_STUDIO_API']='http://127.0.0.1:43116'
os.environ['PYTHONUTF8']='1'
try:
    with socket.socket() as test:
        if os.name == 'nt' and hasattr(socket, 'SO_EXCLUSIVEADDRUSE'):
            test.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
        test.bind(('0.0.0.0' if a.lan else '127.0.0.1',43116))
except OSError:sys.exit('Port 43116 ist belegt. Bitte die alte LokalShorts-Instanz beenden.')
# Catch invalid FFmpeg options before any download/transcription/analysis.
from scripts.check_web_render import check_render
try:
    check_render()
except Exception as exc:
    sys.exit('FFmpeg-Test fehlgeschlagen: '+str(exc))
def open_when_ready():
    for _ in range(120):
        try:
            with socket.create_connection(('127.0.0.1',43116),timeout=.5):pass
            webbrowser.open('http://127.0.0.1:43116/?lan=019');return
        except OSError:time.sleep(.5)
if not a.no_browser:threading.Thread(target=open_when_ready,daemon=True).start()
sys.argv=['main.py','serve','--port','43116','--host','0.0.0.0' if a.lan else '127.0.0.1']
import runpy
runpy.run_path(str(root/'main.py'),run_name='__main__')
