#!/usr/bin/env python3
import argparse
import os
from contextlib import contextmanager
import json
import secrets
import subprocess
import sys
import tempfile
import threading
import time
from html import escape
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlencode, urlsplit

from setup_routes import verified_port
from papers import DOWNLOADS, PUBLISHERS, Transport, catalogue, download_with_access, portal, search, web_url

from subscription_queue import Queue, normalize, read_entries, read_list

HERE = Path(__file__).resolve().parent
CHROME = Path('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome')
SOURCES = [('crossref', '综合检索（Crossref）'), ('wf', '兰大万方校内镜像')]
SOURCES.extend((key, name) for key, (name, _) in PUBLISHERS.items())
LANGS = [('0', '中文数据库'), ('1', '外文数据库')]


def select_field(name, options, value):
    items = ''.join(f'<option value="{k}"' + (' selected' if k == value else '') +
                    f'>{v}</option>' for k, v in options)
    return f'<select aria-label="选择来源" name="{name}">{items}</select>'


def external(url, label):
    return f'<a target="_blank" rel="noopener noreferrer" href="{escape(web_url(url))}">{escape(label)}</a>'


def download_form(url='', title=''):
    entry = (f'<input type="hidden" name="url" value="{escape(url)}">' if url else
             '<input required aria-label="DOI 或论文网址" name="url" placeholder="DOI、论文详情页或 PDF 链接">')
    return (f'<form class="download search" action="save" method="post">{entry}'
            f'<input type="hidden" name="title" value="{escape(title)}">'
            '<button class="' + ('small' if url else '') +
            '">下载 PDF</button><output aria-live="polite"></output></form>')


class Tool(BaseHTTPRequestHandler):
    def log_message(self, *_):
        pass  # Queries and publisher URLs stay out of the terminal log.

    def respond(self, content, status=200, mime='text/html'):
        data = content.encode()
        self.send_response(status)
        self.send_header('Content-Type', mime + '; charset=utf-8')
        self.send_header('Content-Length', str(len(data)))
        self.send_header('Cache-Control', 'no-store')
        self.send_header('Referrer-Policy', 'no-referrer')
        self.send_header('X-Frame-Options', 'DENY')
        self.end_headers()
        self.wfile.write(data)

    def valid_path(self):
        host = '127.0.0.1:' + str(self.server.server_port)
        origin = self.headers.get('Origin')
        return (self.headers.get('Host') == host and (not origin or origin == 'http://' + host)
                and urlsplit(self.path).path.startswith(self.server.prefix))

    def do_POST(self):
        action = self.path[len(self.server.prefix):]
        if not self.valid_path() or action not in ('save', 'enqueue', 'control'):
            self.send_error(403)
            return
        url = ''
        try:
            size = int(self.headers.get('Content-Length', 0))
            if not 0 < size <= 4_000_000:
                raise ValueError('下载参数长度异常。')
            params = parse_qs(self.rfile.read(size).decode())
            if action == 'control':
                self.server.queue.signal(params.get('action', [''])[0], int(params.get('ticket', [0])[0]))
                self.respond('{}', mime='application/json')
                return
            verified_port(self.server.queue.port)
            value = params.get('url', [''])[0]
            if action == 'enqueue' or normalize(value):
                entries = (read_entries(params.get('entries', [''])[0]) if action == 'enqueue'
                           else {normalize(value): params.get('title', [''])[0]})
                self.server.queue.start(entries, self.server.endpoint)
                self.respond(json.dumps({'message': f'已提交 {len(entries)} 篇', 'queue': True}), mime='application/json')
                return
            url = web_url(value)
            saved, access = download_with_access(self.server.net, url, params.get('title', [''])[0])
            message = '已保存　' + saved.name
            self.respond(json.dumps({'message': message + (' · ' + access if access else '')}), mime='application/json')
        except (ValueError, OSError) as exc:
            reply = {'message': str(exc)}
            if url:
                reply['publisher'] = url
            self.respond(json.dumps(reply), 422, 'application/json')

    def do_GET(self):
        if not self.valid_path():
            self.send_error(404)
            return
        parts = urlsplit(self.path)
        tab = parts.path[len(self.server.prefix):] or 'batch'
        if tab == 'status':
            self.respond(json.dumps(self.server.queue.snapshot()), mime='application/json')
            return
        tabs = {'batch': '订阅全文下载', 'search': '论文检索', 'pdf': '链接下载', 'db': '兰大数据库目录'}
        if tab not in tabs:
            self.send_error(404)
            return
        nav = ''.join(f'<a href="{k}"' + (' aria-current="page"' if k == tab else '') +
                      f'>{v}</a>' for k, v in tabs.items())
        params = {k: v[0] for k, v in parse_qs(parts.query).items()}
        try:
            if tab in ('search', 'db'):
                verified_port(self.server.queue.port)
            if tab == 'batch':
                body = (HERE/'batch.html').read_text(encoding='utf-8')
            elif tab == 'search':
                body = self.search_page(params)
            elif tab == 'db':
                body = self.catalogue_page(params)
            else:
                body = ('<h1>按 DOI 或网址下载</h1>' + download_form() +
                        '<p class="note">支持学校已订阅的收费论文。输入 DOI 或出版社论文页，可识别机构授权并获取出版版 PDF。需要登录时可在原站继续。</p>')
        except (OSError, ValueError, KeyError, TypeError) as exc:
            body = f'<h1>暂时无法读取</h1><p class="error">{escape(str(exc))}</p>'
        doc = self.server.template.replace('{{INTERFACE}}', escape(self.server.interface))
        doc = doc.replace('{{DIRECTORY}}', escape(str(self.server.queue.output if tab == 'batch' else DOWNLOADS))).replace('{{NAV}}', nav)
        self.respond(doc.replace('{{BODY}}', body))

    def search_page(self, params):
        source = params.get('source', 'crossref')
        query = params.get('q', '').strip()
        page = max(1, min(1000, int(params.get('page', '1'))))
        body = ('<h1>检索论文</h1><form class="search" action="search">' +
                select_field('source', SOURCES, source) +
                f'<input name="q" aria-label="检索词" required placeholder="输入论文题名或关键词" value="{escape(query)}">'
                '<button>检索</button></form>')
        if not query:
            return body + '<p class="note">检索外文收费论文时，可选择出版社或外文综合检索。下载时由出版社核验学校对该篇论文的访问权。</p>'
        rows, more = search(self.server.net, source, query, page)
        body += f'<h2>第 {page} 页 · {len(rows)} 条结果</h2>'
        if not rows:
            body += '<p>没有找到匹配的论文。可以缩短关键词，或更换检索来源。</p>'
        for row in rows:
            body += ('<article><h3>' + external(row.detail, row.title) + '</h3><small>' + escape(row.info) +
                     '</small><div class="actions">' + external(row.detail, '打开原文' if source == 'wf' else '在出版社使用机构权限') +
                     (download_form(row.download, row.title) if row.download else '此条目未列全文') + '</div></article>')
        body += '<div class="pages">'
        for number, label in ((page-1, '上一页'), (page+1, '下一页')):
            if number >= 1 and (number < page or more):
                href = '?' + urlencode(dict(q=query, source=source, page=number))
                body += f'<a href="{escape(href)}">{label}</a>'
        return body + '</div>'

    def catalogue_page(self, params):
        lang = params.get('lang', '0')
        if lang not in ('0', '1'):
            raise ValueError('未知目录')
        query = params.get('q', '').strip()
        body = ('<h1>兰大数据库目录</h1><form class="search" action="db">' +
                select_field('lang', LANGS, lang) +
                f'<input aria-label="数据库名称" name="q" placeholder="按数据库名称筛选" value="{escape(query)}">'
                '<button>查看</button></form><p class="note">' + external(portal(lang), '查看学校原始目录') + '</p>')
        entries = [(n, u) for n, u in catalogue(self.server.net, lang) if query.casefold() in n.casefold()]
        body += f'<h2>{len(entries)} 个数据库</h2><ul class="catalogue">'
        return body + ''.join('<li>' + external(u, n) + '</li>' for n, u in entries) + '</ul>'


def chrome_binary():
    if os.environ.get('CAMPUS_CHROME'):
        options = [Path(os.environ['CAMPUS_CHROME'])]
    elif sys.platform == 'win32':
        options = [Path(os.environ[k]) / 'Google/Chrome/Application/chrome.exe'
                   for k in ('PROGRAMFILES', 'PROGRAMFILES(X86)', 'LOCALAPPDATA') if os.environ.get(k)]
    else:
        options = [CHROME, Path.home() / 'Applications/Google Chrome.app/Contents/MacOS/Google Chrome']
    for path in options:
        if path.is_file() and 'for testing' not in str(path).lower():
            return path
    raise ValueError('请先安装正式版 Google Chrome 或设置 CAMPUS_CHROME 可执行文件路径。')


@contextmanager
def publisher_browser(args, profile, control):
    prefs = profile/'Default'/'Preferences'
    prefs.parent.mkdir(parents=True, exist_ok=True)
    if not prefs.exists():
        prefs.write_text(json.dumps({'plugins': {'always_open_pdf_externally': True},
                                     'download': {'prompt_for_download': False}}))
    flags = [arg for arg in args[:-1] if not arg.startswith('--user-data-dir=')]
    flags += ['--user-data-dir=' + str(profile), '--remote-debugging-port=0',
              '--remote-debugging-address=127.0.0.1', control]
    port_file = profile/'DevToolsActivePort'
    port_file.unlink(missing_ok=True)
    proc = subprocess.Popen(flags, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    try:
        deadline = time.monotonic() + 15
        while not port_file.is_file() and time.monotonic() < deadline and proc.poll() is None:
            time.sleep(.1)
        if not port_file.is_file():
            raise ValueError('出版社窗口未能启动。请重新打开工具。')
        port, path = port_file.read_text(encoding='utf-8').splitlines()[:2]
        yield f'ws://127.0.0.1:{int(port)}{path}'
    finally:
        if proc.poll() is None:
            proc.terminate()
            proc.wait()


def start_browser(net, iface, initial=None, output=None):
    chrome = chrome_binary()
    DOWNLOADS.mkdir(exist_ok=True, parents=True)
    with ThreadingHTTPServer(('127.0.0.1', 0), Tool) as server, tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as profile:
        server.interface = iface
        server.queue = Queue(output or DOWNLOADS/'订阅全文', int(iface.split(':')[-1]))
        server.prefix = '/' + secrets.token_urlsafe(24) + '/'
        server.template = (HERE/'interface.html').read_text(encoding='utf-8')
        server.net = net
        local = f'http://127.0.0.1:{server.server_port}{server.prefix}'
        preferences = Path(profile)/'Default'/'Preferences'
        preferences.parent.mkdir()
        preferences.write_text(json.dumps({'download': {'default_directory': str(DOWNLOADS),
                                                         'prompt_for_download': False},
                                           'plugins': {'always_open_pdf_externally': True},
                                           'https_upgrades': {'policy': {'http_allowlist': ['202.201.7.21']}}}))
        # Fixed loopback proxy with no DIRECT fallback. Chrome resolves remote hosts
        # through the relay. Only the tool UI uses Chrome's implicit loopback bypass.
        args = [str(chrome), '--user-data-dir=' + profile, '--no-first-run', '--disable-quic',
                '--no-default-browser-check', '--disable-extensions', '--disable-background-networking',
                '--disable-sync', '--disable-background-mode', '--force-webrtc-ip-handling-policy=disable_non_proxied_udp',
                '--host-resolver-rules=MAP * ~NOTFOUND, EXCLUDE 127.0.0.1',
                '--proxy-server=' + net.relay, '--new-window', local]
        server.endpoint = lambda: publisher_browser(args, Path(profile)/'出版社会话', local+'batch')
        threading.Thread(target=server.serve_forever, daemon=True).start()
        print(f'校园下载通道 {iface}。使用期间请保留启动终端。', flush=True)
        # The CLI uses the publisher window for both the controls and article tabs.
        proc = None if initial else subprocess.Popen(args, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            if initial:
                server.queue.start(initial, server.endpoint)
            while proc is None or proc.poll() is None:
                if initial and not server.queue.snapshot()['active']:
                    break
                time.sleep(.3)
            if initial:
                state = server.queue.snapshot()
                return 0 if state['saved'] + state['reused'] == len(initial) else 1
        finally:
            server.queue.stop.set()
            if server.queue.thread:
                server.queue.thread.join(timeout=4)
            if proc is not None and proc.poll() is None:
                proc.terminate()
                proc.wait()
            server.shutdown()


def main():
    parser = argparse.ArgumentParser(description='校园论文检索与下载，默认启动专用浏览器。')
    sub = parser.add_subparsers(dest='command')
    sub.add_parser('doctor', help='检查分流状态及兰大数据库目录')
    find = sub.add_parser('search', help='检索论文')
    find.add_argument('keyword')
    find.add_argument('--source', choices=[key for key, _ in SOURCES], default='crossref')
    get = sub.add_parser('download', help='保存已授权获取的 PDF')
    get.add_argument('url', help='DOI、论文详情页或 PDF 链接')
    get.add_argument('--title', default='')
    get.add_argument('--out', type=Path)
    batch = sub.add_parser('batch', help='使用可见 Chrome 逐篇下载校园订阅全文')
    batch.add_argument('doi', nargs='*')
    batch.add_argument('--list', type=Path, help='UTF-8 TXT、CSV、TSV 或 XLSX 清单')
    batch.add_argument('--out', type=Path, help='归档目录，同目录支持续传')
    args = parser.parse_args()
    entries = None
    if args.command == 'batch':
        entries = read_list(args.list) if args.list else {}
        if args.doi:
            for doi in read_entries('\n'.join(args.doi)):
                entries.setdefault(doi, '')
        if not entries:
            parser.error('batch 需要 DOI 或 --list 清单')
    elif args.command == 'download' and normalize(args.url):
        entries = {normalize(args.url): args.title}
    port = verified_port()
    iface = f'127.0.0.1:{port}'
    net = Transport('http://' + iface)
    if entries:
        return start_browser(net, iface, entries, args.out)
    if args.command == 'doctor':
        print(f'Clash 专用入口 {iface}，论文规则指向 DIRECT。')
        for key, label in LANGS:
            print(label, len(catalogue(net, key)), '条')
    elif args.command == 'search':
        for row in search(net, args.source, args.keyword)[0]:
            print(row.title, row.info, row.detail, sep='\n', end='\n\n')
    elif args.command == 'download':
        path, access = download_with_access(net, args.url, args.title, args.out or DOWNLOADS)
        if access:
            print(access, file=sys.stderr)
        print(path)
    else:
        start_browser(net, iface)


if __name__ == '__main__':
    try:
        sys.exit(main())
    except (OSError, ValueError) as error:
        sys.exit(str(error))
    except KeyboardInterrupt:
        pass
