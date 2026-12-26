"""Local Mihomo controller. Do not forward subscriptions or auth to remote hosts."""
import http.client
import json
import os
from pathlib import Path
import re
import socket
import sys
import time
from urllib.parse import quote

import yaml


class ConfigError(ValueError):
    pass


class ProfileLoader(yaml.SafeLoader):
    """Keep unquoted on/off, timestamps and phone-like node names as strings."""
    yaml_implicit_resolvers = {
        k: [(t, rx) for t, rx in pairs if t.split(':')[-1] not in ('bool', 'timestamp')]
        for k, pairs in yaml.SafeLoader.yaml_implicit_resolvers.items()
    }


ProfileLoader.add_implicit_resolver('tag:yaml.org,2002:bool', re.compile('^(?:true|false)$', re.I), list('tTfF'))


def load_config(path):
    try:
        data = yaml.load(path.read_text(encoding='utf-8-sig'), Loader=ProfileLoader)
        if not isinstance(data, dict):
            raise ConfigError('需要 YAML 配置文件')
        return data
    except (yaml.YAMLError, UnicodeError) as exc:
        raise ConfigError(f'{path.name} 无法解析，请在 Clash 中检查该配置。') from None


def profile():
    """Support current Clash Verge Rev profiles and standalone Mihomo."""
    if os.environ.get('CAMPUS_CONFIG'):
        path = Path(os.environ['CAMPUS_CONFIG']).expanduser().resolve(strict=True)
        return path, None
    if os.environ.get('CAMPUS_VERGE_DIR'):
        root = Path(os.environ['CAMPUS_VERGE_DIR']).expanduser()
    elif sys.platform == 'win32':
        root = Path(os.environ['APPDATA']) / 'io.github.clash-verge-rev.clash-verge-rev'
    elif sys.platform == 'darwin':
        root = Path.home() / 'Library/Application Support/io.github.clash-verge-rev.clash-verge-rev'
    else:
        raise ConfigError('请用 CAMPUS_CONFIG 指定独立 Mihomo YAML，或用 CAMPUS_VERGE_DIR 指定 Clash Verge Rev 数据目录。')
    root = root.resolve()
    if not (root / 'profiles.yaml').is_file():
        raise ConfigError('找不到 Clash Verge Rev 数据目录。请指定 CAMPUS_VERGE_DIR 或 CAMPUS_CONFIG。')
    profiles = load_config(root / 'profiles.yaml')
    items = {p['uid']: p for p in profiles['items']}
    current = items.get(profiles.get('current')) or {}
    script_id = (current.get('option') or {}).get('script')
    script = items.get(script_id) or {}
    if (not script_id or script_id == 'Script' or script.get('type') != 'script'
            or sum((p.get('option') or {}).get('script') == script_id for p in items.values()) != 1):
        raise ConfigError('需要当前订阅独有的「扩展脚本」。请在该订阅中创建并保存一次后重试。')
    file = (root / 'profiles' / script['file']).resolve(strict=True)
    if file.parent != root / 'profiles' or file.suffix != '.js':
        raise ConfigError('当前订阅的扩展脚本路径无效')
    return root / 'clash-verge.yaml', file


class LocalIPC(http.client.HTTPConnection):
    def __init__(self, address):
        super().__init__('localhost', timeout=10)
        self.address = address

    def connect(self):
        if sys.platform == 'win32':
            self.sock = Pipe(self.address)
        else:
            self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            self.sock.settimeout(self.timeout)
            self.sock.connect(self.address)


class Pipe:
    """Adapt Mihomo's local Windows byte pipe to a single HTTP request."""
    def __init__(self, name):
        self.file = open(name, 'r+b', buffering=0)

    def sendall(self, data):
        view = memoryview(data)
        while view:
            n = self.file.write(view)
            if not n:
                raise OSError('无法写入本机管道')
            view = view[n:]

    def makefile(self, mode):
        import io
        return io.BufferedReader(self.file)

    def close(self):
        # HTTPResponse keeps its reader after HTTPConnection.close().
        self.file = None


class Controller:
    def __init__(self, config):
        self.auth = {}
        override = os.environ.get('CAMPUS_CONTROLLER')
        addr = override or config.get('external-controller') or ''
        ipc = config.get('external-controller-pipe' if sys.platform == 'win32' else 'external-controller-unix')
        if not override and ipc and (
                (sys.platform == 'win32' and str(ipc).lower().startswith('\\\\.\\pipe\\'))
                or (sys.platform != 'win32' and Path(ipc).is_socket())):
            self.open = lambda: LocalIPC(ipc)
            self.kind = 'local IPC'
        else:
            m = re.fullmatch(r'(?:http://)?(?:localhost|127\.0\.0\.1|0\.0\.0\.0|\[::1\]):(\d{1,5})', addr)
            if not m or not 0 < int(m[1]) < 65536:
                raise ConfigError('请启动 Clash 的本机控制器，或设置 CAMPUS_CONTROLLER=127.0.0.1:端口。')
            host = '::1' if '[::1]' in addr else '127.0.0.1'
            self.open = lambda: http.client.HTTPConnection(host, int(m[1]), timeout=12)
            self.kind = 'local TCP'
            secret = os.environ.get('CAMPUS_SECRET', config.get('secret'))
            if secret:
                self.auth = {'Authorization': 'Bearer ' + str(secret)}

    def request(self, url, method='GET', data=None):
        conn = self.open()
        try:
            conn.request(method, url, body=json.dumps(data).encode() if data is not None else None,
                         headers={**self.auth, 'Content-Type': 'application/json', 'Connection': 'close'})
            with conn.getresponse() as resp:
                if not 200 <= resp.status < 300:
                    raise ConfigError(f'Clash 控制器 {method} {url.split("?")[0]} 返回 HTTP {resp.status}')
                body = resp.read()
                return json.loads(body) if body else {}
        except (OSError, http.client.HTTPException, json.JSONDecodeError, UnicodeError) as exc:
            raise ConfigError(f'本机 Clash 控制器连接失败 ({type(exc).__name__})。检查客户端是否已启动或指定本机控制端口。') from None
        finally:
            conn.close()

    def reload(self, path):
        # Only a file path is sent, even over loopback. Do not close unrelated connections.
        self.request('/configs?force=false', 'PUT', {'path': str(path)})
        for _ in range(12):
            try:
                if self.request('/version'):
                    return
            except ConfigError:
                pass
            time.sleep(.4)
        raise ConfigError('重载后控制器未响应')

    def select(self, group, name):
        self.request('/proxies/' + quote(group, safe=''), 'PUT', {'name': name})

    def selections(self):
        return {name: p.get('now') for name, p in self.request('/proxies')['proxies'].items()
                if p.get('type', '').lower() == 'selector' and p.get('now')}

    def restore_selections(self, before, managed):
        current = self.selections()
        for key, value in before.items():
            if key != managed and key in current and current[key] != value:
                self.select(key, value)
