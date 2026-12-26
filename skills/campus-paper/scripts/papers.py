"""Library catalogue, paper discovery and verified PDF saving."""
import json
import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import quote, urlencode, urljoin, urlsplit

SCHOOL = 'https://wisdom.chaoxing.com'
PORTAL = SCHOOL + '/newwisdom/doordatabase/database.html'
MIRROR = 'http://202.201.7.21'
DOWNLOADS = Path.home() / 'Downloads' / 'CampusPapers'
CROSSREF = 'https://api.crossref.org/works'
DOI = re.compile(r'10\.\d{4,9}/\S+', re.I)
PUBLISHERS = {
    'nature': ('Nature 期刊', '10.1038'),
    'springer': ('Springer 期刊', '10.1007'),
    'aps': ('美国物理学会 APS', '10.1103'),
    'elsevier': ('Elsevier 期刊', '10.1016'),
}
SPRINGER_SITES = {'www.nature.com', 'link.springer.com'}


def portal(lang, name=''):
    return PORTAL + '?' + urlencode(dict(pageId=51729, wfwfid=145952, websiteId=41192,
                                          choren=lang, scope=1, sw=name))


def web_url(value):
    value = value.strip()
    if DOI.fullmatch(value):
        value = 'https://doi.org/' + quote(value, safe='/():;._-')
    parts = urlsplit(value)
    if parts.scheme not in ('http', 'https') or not parts.hostname or parts.username is not None:
        raise ValueError('请输入 DOI 或完整的 http(s) 论文网址。')
    return quote(value, safe=":/?&=%#-._~!$'()*+,;@[]")


class Page(HTMLParser):
    def __init__(self, content):
        super().__init__(convert_charrefs=True)
        self.links = []
        self.meta = {}
        self.anchor = None
        self.article_free = None
        self.access_labels = []
        self.label_tag = None
        self.reading_schema = False
        self.refresh = ''
        self.feed(content)

    def handle_starttag(self, tag, attrs):
        a = dict(attrs)
        if tag == 'a':
            self.anchor = (a, [])
        if tag == 'meta':
            self.meta[(a.get('name') or a.get('property') or '').lower()] = a.get('content') or ''
            if (a.get('http-equiv') or '').lower() == 'refresh':
                self.refresh = a.get('content') or ''
        if tag == 'script':
            self.reading_schema = a.get('type') == 'application/ld+json'
        classes = (a.get('class') or '').split()
        if (a.get('data-test') == 'access-message' or 'app-article-masthead__access' in classes
                or 'article-feature-tag' in classes):
            self.label_tag = tag

    def handle_data(self, data):
        if self.anchor:
            self.anchor[1].append(data)
        if self.label_tag:
            self.access_labels.append(data.strip())
        if self.reading_schema:
            try:
                schema = json.loads(data)
            except ValueError:
                return
            if isinstance(schema, dict):
                article = schema.get('mainEntity', schema)
                if isinstance(article, dict) and article.get('@type') == 'ScholarlyArticle':
                    self.article_free = article.get('isAccessibleForFree')

    def handle_endtag(self, tag):
        if tag == 'a' and self.anchor:
            a, chunks = self.anchor
            self.links.append((a, ''.join(chunks).strip()))
            self.anchor = None
        if tag == self.label_tag:
            self.label_tag = None
        if tag == 'script':
            self.reading_schema = False

    def access_status(self, base):
        host = urlsplit(base).hostname
        labels = ' '.join(self.access_labels).lower()
        university = 'lanzhou university' in labels or '兰州大学' in labels
        if host in SPRINGER_SITES and self.meta.get('citation_doi'):
            access = self.meta.get('access', '').lower()
            if access == 'no' and self.article_free is False:
                return 'preview'
            if self.article_free is True:
                return 'free'
            if access == 'yes' and self.article_free is False and university:
                return 'subscription'
        if host == 'journals.aps.org' and 'access by lanzhou university' in labels:
            return 'institution'
        return ''

    def pdf_links(self, base):
        # Database home pages also link to user manuals and other PDFs. Only
        # follow links attributed to this article, or the mirror's download step.
        parts = urlsplit(base)
        if parts.hostname == urlsplit(MIRROR).hostname:
            record = parts.path.lower().split('/')[-1]
            links = []
            for attrs, _ in self.links:
                href = urljoin(base, attrs.get('href') or '')
                target = urlsplit(href)
                if target.hostname != parts.hostname:
                    continue
                handoff = (parts.path.lower() == '/f/download.aspx' and attrs.get('id') == 'doDownload'
                           and target.path.lower() == '/f/fulltext.ashx')
                detail = (parts.path.lower().startswith('/d/') and
                          target.path.lower() == '/f/download/' + record)
                if handoff or detail:
                    links.append(href)
            return list(dict.fromkeys(links))
        candidates = []
        doi = self.meta.get('citation_doi', '').strip().lower()
        if parts.hostname == 'linkinghub.elsevier.com':
            # Follow the official HTML handoff with its cookies and referer.
            _, _, value = self.refresh.partition(';')
            if value.strip().lower().startswith('url='):
                handoff = urljoin(base, value.strip()[4:].strip().strip("'\""))
                link = urlsplit(handoff)
                if link.hostname == parts.hostname and link.path.startswith('/retrieve/'):
                    candidates.append(handoff)
        if doi and parts.hostname in SPRINGER_SITES:
            for attrs, _ in self.links:
                target = urljoin(base, attrs.get('href') or '')
                if attrs.get('data-article-pdf') == 'true' and urlsplit(target).hostname == parts.hostname:
                    candidates.append(target)
        if parts.hostname == 'www.sciencedirect.com' and re.fullmatch(r'/science/article/pii/[A-Za-z0-9]+', parts.path):
            for attrs, _ in self.links:
                target = urljoin(base, attrs.get('href') or '')
                link = urlsplit(target)
                if link.hostname == parts.hostname and link.path == parts.path + '/pdfft':
                    candidates.append(target)
        if doi and parts.hostname == 'journals.aps.org':
            for attrs, _ in self.links:
                target = urljoin(base, attrs.get('href') or '')
                link = urlsplit(target)
                if link.hostname == parts.hostname and link.path.lower().endswith('/pdf/' + doi):
                    candidates.append(target)
        declared = self.meta.get('citation_pdf_url')
        if declared:
            target = urljoin(base, declared)
            if urlsplit(target).scheme in ('http', 'https'):
                candidates.append(target)
        return list(dict.fromkeys(candidates))


class Transport:
    def __init__(self, relay):
        self.relay = relay

    def fetch(self, url, dest, jar, referer=None, limit=200 * 1024**2):
        curl = 'curl.exe' if os.name == 'nt' else '/usr/bin/curl'
        cmd = [curl, '-q', '--globoff', '--proxy', self.relay, '--noproxy', '', '--proto', '=http,https',
               '--proto-redir', '=http,https', '--silent', '--show-error', '--location', '--fail',
               '--max-redirs', '10', '--connect-timeout', '15', '--max-time', '90',
               '--cookie', str(jar), '--cookie-jar', str(jar), '--compressed',
               '--max-filesize', str(limit), '--output', str(dest), '--write-out', '%{url_effective}']
        if referer:
            cmd += ['--referer', referer]
        result = subprocess.run(cmd + ['--', web_url(url)], capture_output=True, text=True, encoding='utf-8', errors='replace')
        if result.returncode:
            # URLs and redirect parameters may contain transient publisher credentials.
            status = re.search(r'error: (\d{3})', result.stderr)
            reason = 'HTTP ' + status[1] if status else 'curl ' + str(result.returncode)
            raise ValueError('校园直连请求失败（' + reason + '）。请检查校园连接，或在专用窗口打开原文。')
        return result.stdout

    def read(self, url):
        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / 'response'
            self.fetch(url, dest, Path(tmp)/'cookies', limit=16*1024**2)
            return dest.read_text(encoding='utf-8-sig', errors='replace')


@dataclass
class Paper:
    title: str
    detail: str
    download: str
    info: str


def mirror_search(net, query, page):
    url = MIRROR + '/S/Paper.aspx?' + urlencode(dict(q=query + ' DBID:WF_QK', f='c.Periodical', p=page))
    html = net.read(url)
    parsed = Page(html)
    full = {}
    results = []
    for attrs, _ in parsed.links:
        link = urljoin(url, attrs.get('href') or '')
        if '/f/download/' in urlsplit(link).path.lower():
            full[urlsplit(link).path.split('/')[-1].lower()] = link
    for attrs, title in parsed.links:
        link = urljoin(url, attrs.get('href') or '')
        path = urlsplit(link).path
        if title and path.lower().startswith('/d/periodical_') and not any(r.detail == link for r in results):
            results.append(Paper(title, link, full.get(path.split('/')[-1].lower(), ''), '万方校内镜像 · 期刊论文'))
    if not results and 'queryBox' not in html:
        raise ValueError('万方未返回可识别的检索页，请从数据库目录打开校内镜像。')
    return results, any(label == '下一页' for _, label in parsed.links)


def search(net, source, query, page=1):
    if source == 'wf':
        return mirror_search(net, query, page)
    if source != 'crossref' and source not in PUBLISHERS:
        raise ValueError('未知检索来源')
    params = {'query.bibliographic': query, 'rows': 10, 'offset': (page-1)*10}
    if source in PUBLISHERS:
        params['filter'] = 'type:journal-article,prefix:' + PUBLISHERS[source][1]
    message = json.loads(net.read(CROSSREF + '?' + urlencode(params)))['message']
    rows = []
    for item in message['items']:
        doi = item.get('DOI')
        if not doi:
            continue
        title = unescape(re.sub(r'<[^>]+>', '', (item.get('title') or [doi])[0]))
        url = web_url(doi)
        year = (item.get('issued', {}).get('date-parts') or [[]])[0]
        info = ' · '.join(filter(None, [(item.get('container-title') or [''])[0],
                                        str(year[0]) if year else '', doi]))
        rows.append(Paper(title, url, url, info))
    return rows, message.get('total-results', 0) > page*10


def catalogue(net, lang):
    params = dict(wfwfid=145952, pageno=1, pagesize=1000, sort='name', pageType=1, scope=1, choren=lang)
    data = json.loads(net.read(SCHOOL + '/center/doorElecresource/list.action?' + urlencode(params)))
    entries = []
    for item in data['datas']:
        name = item['name']
        link = ''
        for field in ('openUrl', 'jxurl', 'url'):
            candidate = (item.get(field) or '').split(';')[0].strip()
            if candidate.startswith(('http://', 'https://')):
                link = candidate
                break
        entries.append((name, link or portal(lang, name)))
    return entries


def is_pdf(path):
    with path.open('rb') as stream:
        if stream.read(5) != b'%PDF-':
            return False
        stream.seek(max(0, path.stat().st_size - 4096))
        return b'%%EOF' in stream.read()


ACCESS_LABELS = {'subscription': '兰大图书馆订阅全文', 'institution': '出版社确认兰大机构访问',
                 'free': '出版社标记为免费全文'}


def download_with_access(net, value, title='', directory=DOWNLOADS):
    url = web_url(value)
    directory.mkdir(parents=True, exist_ok=True)
    # Keep temporary content on the destination filesystem for atomic publication.
    with tempfile.TemporaryDirectory(dir=directory, prefix='.fetch-') as tmp:
        dest = Path(tmp) / 'body'
        jar = Path(tmp) / 'cookies'
        candidates = [(url, None, 0, '')]
        visited = set()
        last_error = None
        for _ in range(8):
            if not candidates:
                break
            target, referer, depth, access = candidates.pop(0)
            if target in visited:
                continue
            visited.add(target)
            try:
                effective = net.fetch(target, dest, jar, referer)
            except ValueError as e:
                last_error = e
                continue
            if is_pdf(dest):
                stem = title or urlsplit(url).path.rstrip('/').split('/')[-1] or '论文'
                stem = re.sub(r'[\x00-\x1f/\\:*?"<>|]', '_', stem).strip(' .') or '论文'
                stem = re.sub(r'\.pdf$', '', stem, flags=re.I)
                stem = stem.encode('utf-8')[:185].decode('utf-8', errors='ignore')
                if re.fullmatch(r'(?i)(?:com[1-9]|lpt[1-9]|con|prn|aux|nul)(?:\..*)?', stem):
                    stem = '_' + stem
                index = 1
                while True:
                    suffix = '' if index == 1 else ' (' + str(index) + ')'
                    final = directory / (stem + suffix + '.pdf')
                    try:
                        with final.open('xb') as stream:
                            try:
                                with dest.open('rb') as source:
                                    import shutil
                                    shutil.copyfileobj(source, stream)
                            except BaseException:
                                stream.close()
                                final.unlink(missing_ok=True)
                                raise
                        return final, ACCESS_LABELS.get(access, '')
                    except FileExistsError:
                        index += 1
            if depth < 3 and dest.stat().st_size < 8*1024**2:
                parsed = Page(dest.read_text(encoding='utf-8', errors='replace'))
                access = parsed.access_status(effective) or access
                if access == 'preview':
                    raise ValueError('出版社仅提供订阅预览。请在校园网下重试，或打开原站选择自己的学校登录。')
                title = title or parsed.meta.get('citation_title', '')
                candidates[0:0] = [(link, effective, depth+1, access) for link in parsed.pdf_links(effective)
                                   if link not in visited and link != effective]
        if last_error:
            raise last_error
        raise ValueError('站点未返回完整 PDF。请打开原文，查看机构权限或按站点提示手动下载。')


def save_pdf(net, value, title='', directory=DOWNLOADS):
    path, _ = download_with_access(net, value, title, directory)
    return path
