"""Drive only the visible, campus-bound Chrome launched by campus_paper."""
import json
import time
from contextlib import ExitStack, suppress
from urllib.parse import quote, urlsplit

from subscription_queue import verify_pdf


# Only article-level controls are eligible. On ScienceDirect even an abstract
# can have many "View PDF" links belonging to the references.
INSPECT = r"""(wanted => {
 const meta = n => document.querySelector('meta[name="'+n+'" i],meta[property="'+n+'" i]')?.content || '';
 const doi = meta('citation_doi') || meta('prism.doi');
 const text = (document.body?.innerText || '').slice(0, 9000);
 const host = location.hostname;
 const path = decodeURI(location.pathname).toLowerCase();
 const current = doi ? doi.toLowerCase().trim() === wanted :
   path.includes(wanted) || text.toLowerCase().includes(wanted);
 const title = current ? meta('citation_title') : '';
 const preview = /preview of subscription content|purchase this article to access/i.test(text);
 const denied = /you do not currently have access to this content|your institution does not have access to this/i.test(text);
 const check = /verify you are human|are you a robot|正在进行安全验证|checking your browser|just a moment/i.test(document.title+' '+text.slice(0,500));
 if (check || denied) return {title,reason:check?'原站要求人工验证':'出版社显示本机构无此篇访问权'};
 if (preview) return {title,reason:'出版社仅显示订阅预览，请使用 Access through your institution 登录'};
 if (!current) return {title};
 const firstPage = meta('citation_firstpage') || meta('prism.startingpage');
 const lastPage = meta('citation_lastpage') || meta('prism.endingpage');
 const pages = /^\d+$/.test(firstPage) && /^\d+$/.test(lastPage)
   ? Math.max(0, Number(lastPage) - Number(firstPage) + 1) : 0;
 const links = Array.from(document.querySelectorAll('a[href]')).filter(a =>
   !a.closest('[id*="reference" i], [class*="reference" i], aside, footer') &&
   !/supplement|appendix|supporting|purchase|preview|reprints/i.test(a.href));
 let link;
 if (host.endsWith('.sciencedirect.com')) {
   const pii = location.pathname.match(/\/pii\/([^/]+)/i)?.[1];
   link = links.find(a => pii && a.href.includes('/'+pii+'/pdfft')) ||
     links.find(a => /^View PDF/i.test(a.getAttribute('aria-label') || '') && a.href.includes(pii));
 } else {
   link = links.find(a => /^(download (article )?pdf|view pdf|full.text pdf|pdf)(\s*[([]|$)/i.test(
     (a.getAttribute('aria-label') || a.getAttribute('title') || a.innerText || '').trim()) &&
     (/pdf/i.test(a.href) || host.endsWith('jstor.org')));
 }
 let url = link?.href || meta('citation_pdf_url');
 if (host.endsWith('.onlinelibrary.wiley.com') || host === 'onlinelibrary.wiley.com') {
   url = location.origin+'/doi/pdfdirect/'+wanted.split('/').map(encodeURIComponent).join('/');
 }
 if (!url) return {title,pages};
 const resolved = new URL(url, location.href);
 return {title,pages,url:resolved.protocol==='https:' ? resolved.href : ''};
})"""


def article_url(doi):
    encoded = quote(doi, safe='/')
    if doi.startswith('10.1029/'):
        return 'https://agupubs.onlinelibrary.wiley.com/doi/pdfdirect/' + encoded
    if doi.startswith(('10.1002/joc.', '10.1002/qj.')):
        return 'https://rmets.onlinelibrary.wiley.com/doi/pdfdirect/' + encoded
    return 'https://doi.org/' + encoded


class PublicationSession:
    def __init__(self, endpoint):
        self.endpoint = endpoint
        self.sequence = 0
        self.owned = set()
        self.connection = None
        self.sessions = {}
        self.throttled = False

    def __enter__(self):
        try:
            from websockets.sync.client import connect
        except ImportError:
            raise ValueError('可见 Chrome 控制需要 Python websockets 15 或以上，请安装本 Skill 的 requirements.txt。')
        self.resources = ExitStack()
        try:
            endpoint = self.resources.enter_context(self.endpoint())
            self.connection = self.resources.enter_context(connect(
                endpoint, proxy=None, open_timeout=8, close_timeout=2, max_size=16 * 1024 * 1024))
        except BaseException:
            self.resources.close()
            raise
        return self

    def __exit__(self, *_):
        self.resources.close()

    def call(self, method, params=None, session=None):
        self.sequence += 1
        msg = dict(id=self.sequence, method=method, params=params or {})
        if session:
            msg['sessionId'] = session
        self.connection.send(json.dumps(msg))
        until = time.monotonic() + 15
        while True:
            reply = json.loads(self.connection.recv(timeout=max(0.01, until - time.monotonic())))
            if reply.get('id') == self.sequence:
                if 'error' in reply:
                    raise RuntimeError(method + ' · ' + reply['error']['message'])
                return reply.get('result', {})
            if reply.get('method') == 'Network.responseReceived' and reply.get('sessionId') in self.sessions.values():
                p = reply['params']
                if p['type'] == 'Document' and p['response']['status'] == 429:
                    self.throttled = True

    def tabs(self):
        pages = [t for t in self.call('Target.getTargets')['targetInfos'] if t['type'] == 'page']
        return [t for t in pages if t['targetId'] in self.owned]

    def attach(self, tab):
        if tab not in self.sessions:
            session = self.call('Target.attachToTarget', {'targetId': tab, 'flatten': True})['sessionId']
            self.sessions[tab] = session
            self.call('Network.enable', session=session)
        return self.sessions[tab]

    def navigate(self, tab, url):
        # Scheduling navigation keeps the UI responsive on slow publisher redirects.
        self.evaluate(tab, 'setTimeout(() => location.assign(' + json.dumps(url) + '), 0)')

    def evaluate(self, tab, script):
        result = self.call('Runtime.evaluate', {'expression': script, 'returnByValue': True}, self.attach(tab))
        return result.get('result', {}).get('value')

    def new_tab(self):
        tab = self.call('Target.createTarget', dict(url='about:blank'))['targetId']
        self.owned.add(tab)
        return tab

    def fetch(self, doi, title, stage, queue):
        self.sessions.clear()
        self.owned.clear()
        self.throttled = False
        self.call('Browser.setDownloadBehavior', dict(behavior='allow', downloadPath=str(stage)))
        try:
            article = self.new_tab()
            self.navigate(article, article_url(doi))
            return self.wait_for_pdf(doi, title, stage, queue)
        finally:
            for tab in self.owned:
                with suppress(RuntimeError, TimeoutError):
                    self.call('Target.closeTarget', {'targetId': tab})

    def wait_for_pdf(self, doi, title, stage, queue):
        attempted, rejected = set(), set()
        start = time.monotonic()
        manual_since = None
        reason = '需要机构登录或手动点击本文的 PDF'
        expected_pages = 0
        while not queue.stop.wait(0.7):
            action = queue.take_action()
            if action == 'skip':
                raise ValueError(reason + '；用户跳过')
            if action == 'retry':
                attempted.clear()
                start, manual_since = time.monotonic(), None
                queue.update(message=f'继续检查 {doi}')
            for file in stage.iterdir():
                if file.name.startswith('.') or file.suffix == '.crdownload' or not file.is_file() or file in rejected:
                    continue
                try:
                    pages = verify_pdf(file, doi, title, minimum=expected_pages or 2)
                    if pages < expected_pages:
                        raise ValueError(f'PDF 仅 {pages} 页，少于出版社标注的 {expected_pages} 页')
                    return file, pages, title
                except ValueError as exc:
                    rejected.add(file)
                    reason = str(exc)
            tabs = self.tabs()
            if self.throttled:
                queue.stop.set()
                raise ValueError('出版社返回 HTTP 429，已停止整份队列，请稍后续传')
            if not tabs:
                raise ValueError('出版社窗口已关闭')
            if manual_since is not None:
                continue  # Keep the interactive page open until the user responds.
            for tab in tabs:
                if not tab['url'].startswith('https://'):
                    continue
                try:
                    state = self.evaluate(tab['targetId'], INSPECT + '(' + json.dumps(doi) + ')') or {}
                except (TimeoutError, RuntimeError):
                    continue  # Chrome may replace a tab or frame during SSO.
                title = title or state.get('title') or ''
                expected_pages = max(expected_pages, state.get('pages', 0))
                if state.get('reason'):
                    reason = state['reason']
                    queue.manual(reason)
                    manual_since = time.monotonic()
                    break
                url = state.get('url')
                if (url and urlsplit(url).scheme == 'https' and url not in attempted and url != tab['url']
                        and len(attempted) < 3 and not state.get('reason')):
                    attempted.add(url)
                    # Preserve the article for an institution-login or consent prompt.
                    self.navigate(self.new_tab(), url)
                    start = time.monotonic()
                    break
            partial = any(stage.glob('*.crdownload'))
            if manual_since is None and time.monotonic() - start > (180 if partial else 50):
                queue.manual(reason)
                manual_since = time.monotonic()
        raise ValueError('本次任务已暂停')
