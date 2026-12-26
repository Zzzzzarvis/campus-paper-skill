#!/usr/bin/env python3
"""Self-contained CLI entrypoint for the campus-paper skill (Python 3.10+)."""
import hashlib
import os
from pathlib import Path
import subprocess
import sys
import venv

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE / 'scripts'
ROUTES = {'plan', 'apply', 'check', 'restore', 'observe'}
LIBRARY = {'queue', 'status', 'note', 'import-pdf'}
NETWORK = {'search', 'download', 'batch', 'doctor', 'ui'}


def setup():
    if sys.version_info < (3, 10):
        sys.exit('需要 Python 3.10 或更高版本。')
    requirements = SCRIPTS / 'requirements.txt'
    version = hashlib.sha256(requirements.read_bytes()).hexdigest()[:12]
    env = Path.home() / '.campus-paper' / f'py{sys.version_info.major}{sys.version_info.minor}-{version}'
    exe = env / ('Scripts/python.exe' if os.name == 'nt' else 'bin/python')
    if not exe.exists():
        venv.EnvBuilder(with_pip=True).create(env)
    stamp = env / '.ready'
    if not stamp.exists():
        subprocess.run([str(exe), '-m', 'pip', 'install', '--disable-pip-version-check',
                        '-r', str(requirements)], check=True)
        stamp.touch()
    return [str(exe), '-B', '-X', 'utf8']


def main():
    args = sys.argv[1:]
    if not args or args[0] not in (ROUTES | LIBRARY | NETWORK):
        print('campus.py  plan | apply | check | observe | restore\n'
              '           queue | import-pdf | note | status  [--out DIR]\n'
              '           search | download | batch | doctor | ui\n'
              '用 campus.py <命令> --help 查看参数。首次在线使用前请执行 plan 并授权 apply。')
        return 0 if not args or args[0] in ('--help', '-h') else 2
    cmd = args[0]
    run = setup()
    if cmd in ROUTES:
        entry = 'setup_routes.py'
    elif cmd in LIBRARY:
        entry = 'library.py'
        if '--out' in args:
            i = args.index('--out')
            if i + 1 >= len(args):
                sys.exit('请提供输出目录。')
            args = args[i:i + 2] + args[:i] + args[i + 2:]
    else:
        # The UI and scripts also verify that the selected profile is still active.
        if not any(k in args for k in ('--help', '-h')):
            status = subprocess.call(run + [str(SCRIPTS / 'setup_routes.py'), 'check'])
            if status:
                return status
        entry = 'campus_paper.py'
        if cmd == 'ui':
            args = args[1:]
    return subprocess.call(run + [str(SCRIPTS / entry)] + args)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except subprocess.CalledProcessError:
        sys.exit('依赖安装失败，请检查 Python、pip 和网络连接后重试。')
    except KeyboardInterrupt:
        sys.exit(130)
