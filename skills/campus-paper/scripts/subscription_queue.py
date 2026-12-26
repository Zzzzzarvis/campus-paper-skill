"""Serial, resumable DOI downloads, verified before publication to the output directory."""
import csv
from filelock import FileLock, Timeout
import hashlib
import io
import json
import os
import re
import tempfile
import threading
import time
import unicodedata
from pathlib import Path
from urllib.parse import unquote, urlsplit

from papers import is_pdf

GAP = 65
DOI = re.compile(r"10\.\d{4,9}/[^\s\"|]+", re.I)


def normalize(value):
    value = value.strip().strip('`').strip()
    value = re.sub(r'^doi:\s*', '', value, flags=re.I)
    if value.lower().startswith(('https://', 'http://')):
        url = urlsplit(value)
        if url.hostname not in ('doi.org', 'dx.doi.org'):
            return ''
        value = unquote(url.path.lstrip('/'))
    return value.lower() if DOI.fullmatch(value) else ''


def read_entries(raw):
    raw = raw.lstrip('\ufeff').strip()
    if not raw:
        raise ValueError('请提供 DOI 或带 DOI 列的 UTF-8 清单。')
    delimiter = '\t' if '\t' in raw.splitlines()[0] else ','
    rows = csv.reader(io.StringIO(raw), delimiter=delimiter)
    fields = [s.strip().lower() for s in next(rows)]
    result = {}
    if 'doi' in fields or 'doi_url' in fields:
        column = fields.index('doi' if 'doi' in fields else 'doi_url')
        title = next((i for i, s in enumerate(fields) if s in ('title', '题名', '标题')), None)
        for line, row in enumerate(rows, 2):
            if not any(s.strip() for s in row):
                continue
            doi = normalize(row[column]) if len(row) > column else ''
            if not doi:
                raise ValueError(f'清单第 {line} 行缺少有效 DOI，请修正后重试。')
            result.setdefault(doi, row[title].strip() if title is not None and len(row) > title else '')
    else:
        for line, value in enumerate(raw.splitlines(), 1):
            if not value.strip():
                continue
            doi = normalize(value)
            if not doi:
                raise ValueError(f'第 {line} 行无法识别。请每行填写一个 DOI，或导入带 DOI 列的清单。')
            result.setdefault(doi, '')
    if not result:
        raise ValueError('清单中没有论文。')
    return result


def compact(text):
    return ''.join(c for c in unicodedata.normalize('NFKC', text).casefold() if c.isalnum())


def verify_pdf(path, doi, title='', minimum=2):
    from pypdf import PdfReader
    if path.is_symlink() or not is_pdf(path):
        raise ValueError('未取得完整的 PDF 文件')
    try:
        with path.open('rb') as stream:
            reader = PdfReader(stream)
            count = len(reader.pages)
            text = '\n'.join(page.extract_text() or '' for page in reader.pages[:2])
            # Force parsing of the final page as well, catching truncated downloads.
            reader.pages[-1].get_contents()
    except Exception as err:
        raise ValueError('PDF 无法解析或已加密。') from err
    if count < minimum:
        raise ValueError(f'共 {count} 页，少于预期 {minimum} 页，请核对是否为预览。')
    page = unicodedata.normalize('NFKC', text).lower()
    identifier = re.escape(doi.lower())
    match = (re.search(r'(?<!\d)' + identifier + r'(?![\w/-]|\.[\w])', page)
             or re.search(r'(?<!\d)' + identifier + r'(?![\w./-])', re.sub(r'\s+', '', page)))
    expected = compact(title)
    threshold = 8 if re.search(r'[\u3400-\u9fff]', expected) else 18
    title_ok = len(expected) >= threshold and expected in compact(page)
    other = re.search(r'(?:doi\.org/|doi\s*:\s*)10\.\d{4,9}/', page)
    if not match and not (title_ok and not other):
        raise ValueError('PDF 前两页未匹配目标 DOI 或题名，需人工核对。')
    if re.search(r'preview of subscription content|this is a preview of|abstract only\s*$', page):
        raise ValueError('可能为订阅预览，请核对原文。')
    return count


def read_list(path):
    if path.suffix.lower() != '.xlsx':
        return read_entries(path.read_text(encoding='utf-8-sig'))
    from openpyxl import load_workbook
    book = load_workbook(path, read_only=True, data_only=True)
    try:
        results = {}
        for sheet in book:
            rows = sheet.iter_rows(values_only=True)
            headers = [str(v or '').strip().lower() for v in next(rows, ())]
            if not {'doi', 'doi_url'}.intersection(headers):
                continue
            data = io.StringIO()
            writer = csv.writer(data)
            writer.writerow(headers)
            writer.writerows(rows)
            for key, value in read_entries(data.getvalue()).items():
                results.setdefault(key, value)
        if not results:
            raise ValueError('没有找到包含 DOI 或 DOI_URL 表头的工作表。')
        return results
    finally:
        book.close()


def digest(path):
    h = hashlib.sha256()
    with path.open('rb') as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b''):
            h.update(chunk)
    return h.hexdigest()


class Queue:
    def __init__(self, output, port):
        self.port = port
        self.output = Path(output).expanduser().resolve()
        self.lock = threading.Lock()
        self.stop = threading.Event()
        self.thread = None
        self.state = dict(active=False, message='等待提交', item='', number=0, total=0, saved=0,
                          reused=0, missed=0, manual=False, ticket=0)
        self.action = ''

    def snapshot(self):
        with self.lock:
            return dict(self.state)

    def update(self, **values):
        with self.lock:
            self.state.update(values)
        if 'message' in values:
            print(values['message'], flush=True)

    def start(self, entries, browser):
        with self.lock:
            if self.state['active']:
                raise ValueError('有一份清单正在下载，请等待当前队列结束。')
            self.state.update(active=True, manual=False, total=len(entries), number=0, saved=0,
                              reused=0, missed=0, item='', message='正在准备可见 Chrome')
            self.action = ''
            self.stop.clear()
            self.thread = threading.Thread(target=self.run, args=(dict(entries), browser), daemon=True)
            self.thread.start()

    def signal(self, action, ticket):
        with self.lock:
            if not self.state['manual'] or self.state['ticket'] != ticket or action not in ('retry', 'skip'):
                raise ValueError('该操作已过期，请查看当前进度。')
            self.action = action
            self.state['manual'] = False

    def manual(self, reason):
        with self.lock:
            self.action = ''
            self.state['ticket'] += 1
        self.update(manual=True, message=reason + '。请在出版社窗口操作，返回工具点击「已操作，继续」或「跳过」。')

    def take_action(self):
        with self.lock:
            value, self.action = self.action, ''
            return value

    def run(self, entries, browser):
        from visible_chrome import PublicationSession
        try:
            self.output.mkdir(parents=True, exist_ok=True)
            with FileLock(str(self.output / '.campus.lock'), timeout=0):
                manifest = self.output / 'downloads.json'
                records = json.loads(manifest.read_text(encoding='utf-8')) if manifest.exists() else {}
                def persist():
                    temporary = manifest.with_suffix('.json.tmp')
                    temporary.write_text(json.dumps(records, ensure_ascii=False, indent=2) + '\n', encoding='utf-8')
                    os.replace(temporary, manifest)

                for doi, title in entries.items():
                    records.setdefault(doi, dict(title=title, status='待下载'))
                persist()
                last = None
                with PublicationSession(browser) as session:
                    for index, (doi, title) in enumerate(entries.items(), 1):
                        if self.stop.is_set():
                            break
                        self.update(number=index, item=doi, manual=False)
                        old = records[doi]
                        name = old.get('file', '')
                        path = self.output/name
                        if (name and Path(name).name == name and path.is_file() and not path.is_symlink() and is_pdf(path)
                                and digest(path) == old.get('sha256')):
                            self.update(reused=self.snapshot()['reused'] + 1, message=f'{doi} 已核验，跳过下载')
                            continue
                        if last is not None:
                            self.update(message=f'等待下一篇 · {doi}')
                            if self.stop.wait(max(0, last + GAP - time.monotonic())):
                                break
                        from setup_routes import verified_port
                        verified_port(self.port)
                        last = time.monotonic()
                        self.update(message=f'正在打开 {doi}')
                        records[doi] = dict(title=title, status='进行中')
                        persist()
                        try:
                            with tempfile.TemporaryDirectory(dir=self.output, prefix='.收件-') as tmp:
                                file, pages, actual_title = session.fetch(doi, title, Path(tmp), self)
                                sha = digest(file)
                                stem = re.sub(r'[^\w.-]+', '_', doi)[:120]
                                name = f'{stem}-{sha[:12]}.pdf'
                                dest = self.output/name
                                if dest.exists() and digest(dest) != sha:
                                    raise ValueError('目标位置已存在其他文件，请检查目录')
                                if not dest.exists():
                                    os.replace(file, dest)
                                records[doi] = dict(title=actual_title, status='已核验', file=name, pages=pages, sha256=sha)
                                self.update(saved=self.snapshot()['saved'] + 1, message=f'已核验 {pages} 页 · {doi}')
                        except ValueError as exc:
                            records[doi].update(status='未取得', reason=str(exc))
                            self.update(missed=self.snapshot()['missed'] + 1, message=f'{doi} · {exc}')
                        finally:
                            self.update(manual=False)
                            persist()
                done = self.snapshot()
                if self.stop.is_set():
                    self.update(message='队列已暂停；重新提交同一清单可续传。')
                else:
                    self.update(message=f"本次结束 · 新下载 {done['saved']}，已核验跳过 {done['reused']}，未取得 {done['missed']}")
        except Timeout:
            self.update(message='另一个窗口正在写入此下载目录。')
        except Exception as exc:
            self.update(message=f'队列中断 · {exc}')
        finally:
            self.update(active=False, manual=False)
