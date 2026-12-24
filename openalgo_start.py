"""Foreground public scanner plus optional broker comparison. No saved keys."""
import getpass
import os
import sys
from pathlib import Path
import subprocess


def main():
    if not sys.stdin.isatty():
        raise SystemExit("Use a private interactive console.")
    key = getpass.getpass('OpenAlgo API key (hidden, this session only): ').strip()
    if not key:
        raise SystemExit('No key supplied. Use Start.cmd for the public scanner.')
    env = {k:v for k,v in os.environ.items() if not k.upper().startswith(('KITE_', 'TG_', 'TW_', 'WA_'))}
    env['EDGE_OPENALGO_KEY'] = key
    return subprocess.call([sys.executable, '-B', '-X', 'utf8', 'terminal.py', '--source', 'public', '--openalgo'],
                           env=env, cwd=Path(__file__).resolve().parent)


if __name__ == '__main__':
    raise SystemExit(main())
