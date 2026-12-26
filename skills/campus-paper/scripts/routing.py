"""Mihomo rules for ChatGPT, Codex, the current Chrome and a dedicated local entry."""
import http.client
import re
import socket
import ssl
from urllib.parse import urlsplit

from controller import ConfigError

GROUP = 'CampusPaper-NA'
INBOUND = 'CampusPaper-Local'
TRACE = 'www.cloudflare.com'
GPT = """
openai.com chatgpt.com chat.com oaistatic.com oaiusercontent.com oaistatsig.com
openaimerge.com openai.org openaiapi-site.azureedge.net chatgpt.livekit.cloud
chatgpt.livekit.run openai.net
""".split()
# Shared services other apps also use are matched by exact host, not wildcard.
GPT_HOSTS = """
cdn.workos.com forwarder.workos.com frontend-apps-multi-region.workos.com
images.workoscdn.com setup.workos.com workos.imgix.net o207216.ingest.sentry.io o33249.ingest.sentry.io
""".split()
PAPERS = """
doi.org crossref.org openalex.org unpaywall.org arxiv.org europepmc.org ncbi.nlm.nih.gov
semanticscholar.org core.ac.uk doaj.org zenodo.org figshare.com osf.io hal.science
sciencedirect.com sciencedirectassets.com elsevier.com elsevierpure.com els-cdn.com
scopus.com springer.com springerlink.com springernature.com springernature.cn
nature.com wiley.com wiley-vch.de wileyopenaccess.com tandfonline.com taylorfrancis.com
jstor.org ametsoc.org aag.org agupubs.org aps.org aip.org acs.org science.org
sciencemag.org pnas.org royalsocietypublishing.org rsc.org iop.org ieee.org
ieeecomputersociety.org acm.org cambridge.org oup.com oxfordjournals.org
sagepub.com emerald.com spiedigitallibrary.org proquest.com ebsco.com
mdpi.com mdpi-res.com frontiersin.org copernicus.org plos.org pubs.geoscienceworld.org
cnki.net cnki.com.cn cnki.com wanfangdata.com.cn cqvip.com vipinfo.com.cn
chaoxing.com duxiu.com book.sciencereading.cn carsi.edu.cn lzu.edu.cn
webofscience.com webofknowledge.com clarivate.com
""".split()
CLIENTS = ['ChatGPT', 'ChatGPT.exe', 'Codex', 'Codex.exe', 'codex', 'codex.exe',
           'ChatGPT Helper', 'ChatGPT Helper (Renderer)', 'Codex Helper', 'Codex Helper (Renderer)',
           'Codex Helper (Plugin)', 'ChatGPT Helper (Plugin)']
REGION = re.compile(r'🇺🇸|🇨🇦|美国|美國|加拿大|美西|美东|美東|洛杉矶|洛杉磯|西雅图|纽约|多伦多|温哥华|'
                    r'(?<![a-z])(?:us|usa|united states|los angeles|seattle|new york|san jose|ca|canada|toronto|vancouver)(?![a-z])', re.I)
UNSUITABLE = re.compile(r'剩余|套餐|流量|过期|到期|重置|官网|公告|expire|traffic|remaining|test only|[\r\n,\x60]', re.I)


def extra_domain(value):
    host = (urlsplit(value).hostname if '://' in value else value) or ''
    host = host.strip().lower().strip('.').encode('idna').decode('ascii')
    if (not re.fullmatch(r'(?:[a-z0-9][a-z0-9\-]{0,62}\.)+[a-z]{2,63}', host)
            or host in ('co.uk', 'edu.cn', 'com.cn', 'ac.uk', 'com.au', 'gov.cn')
            or any(host == g or host.endswith('.' + g) or g.endswith('.' + host) for g in GPT + GPT_HOSTS)):
        raise ConfigError('补充域名须为具体的论文站点或学校主机名，且不能覆盖 GPT 域名。')
    return host


def candidates(api, conf):
    proxies = api.request('/proxies')['proxies']
    providers = api.request('/providers/proxies')['providers']
    direct_names = {p['name'] for p in conf.get('proxies') or []}
    sources = {}
    for name in conf.get('proxy-providers') or {}:
        for p in providers.get(name, {}).get('proxies') or []:
            if p.get('name') and not p.get('all'):
                sources.setdefault(p['name'], (name, p))
    for name in direct_names:
        if name in proxies:
            sources[name] = (None, proxies[name])
    # Prefer a working US/CA node already selected for AI.
    active = set()
    for name in proxies:
        if name == GROUP or re.search(r'ChatGPT|OpenAI|\bAI\b', name, re.I):
            while name in proxies and name not in active:
                active.add(name)
                name = proxies[name].get('now')
            if name:
                active.add(name)

    def rank(item):
        node, (_, data) = item
        history = data.get('history') or [{}]
        ms = history[-1].get('delay') or 99999
        return (data.get('alive') is False, node not in active, ms, node)

    return [(name, origin) for name, (origin, data) in sorted(sources.items(), key=rank)
            if REGION.search(name) and not UNSUITABLE.search(name)
            and str(data.get('type', '')).lower() not in ('direct', 'reject', 'compatible', 'pass', 'dns', 'selector')]


def build(nodes, domains, port):
    if not nodes:
        raise ConfigError('未识别到美国或加拿大节点。检查订阅内节点名称和地区。')
    # An explicit REJECT means an empty provider can never turn into COMPATIBLE/DIRECT.
    group = {'name': GROUP, 'type': 'select', 'proxies': [n for n, p in nodes if not p] + ['REJECT'], 'empty-fallback': 'REJECT'}
    providers = sorted({p for _, p in nodes if p})
    if providers:
        def escape(value):
            return re.sub(r'([\\.*+?()\[\]{}^$|])', r'\\\1', value)
        group.update(use=providers, filter='^(' + '|'.join(escape(n) for n, p in nodes if p) + ')$')
    listener = {'name': INBOUND, 'type': 'mixed', 'port': port, 'listen': '127.0.0.1'}
    rules = [f'DOMAIN-SUFFIX,{d},{GROUP}' for d in GPT]
    rules += [f'DOMAIN,{d},{GROUP}' for d in GPT_HOSTS]
    rules += [f'AND,((IN-NAME,{INBOUND}),(DOMAIN,{TRACE})),{GROUP}', f'IN-NAME,{INBOUND},DIRECT']
    rules += [f'PROCESS-NAME,{p},{GROUP}' for p in CLIENTS]
    rules += [f'DOMAIN-SUFFIX,{d},DIRECT' for d in dict.fromkeys(PAPERS + sorted(domains))]
    rules += ['IP-CIDR,202.201.7.21/32,DIRECT,no-resolve']
    return {'rules': rules, 'proxy-groups': [group], 'listeners': [listener]}


def available_port():
    with socket.socket() as probe:
        probe.bind(('127.0.0.1', 0))
        return probe.getsockname()[1]


def check_rules(api, policy):
    live = api.request('/configs')
    if str(live.get('mode')).lower() != 'rule':
        raise ConfigError('需要 Clash 规则模式。请先在客户端切换为 Rule。')
    actual = api.request('/rules')['rules']
    if len(actual) < len(policy['rules']):
        raise ConfigError('当前规则未完整加载')
    for line, rule in zip(policy['rules'], actual):
        kind, payload, target = line.split(',', 2)
        if kind == 'AND':
            if rule.get('type', '').upper() != 'AND':
                raise ConfigError('专用入口的出口校验规则与预期不符。')
            target = GROUP
        elif (str(rule['payload']).lower() != payload.lower()
              or (kind not in ('IP-CIDR',) and rule['type'].replace('-', '').lower() != kind.replace('-', '').lower())):
            raise ConfigError(f'规则顺序与预期不符，请查看 {kind} {payload} 或重载后的扩展顺序。')
        if rule.get('proxy') != target.split(',')[0] or (rule.get('extra') or {}).get('disabled'):
            raise ConfigError('部分分流规则已被停用或目标不匹配。')
    return live


def probe(api, port, host, node=None, trace=False, group=GROUP):
    # Check this very socket in the controller. A host match alone can belong to another app.
    try:
        with socket.create_connection(('127.0.0.1', port), timeout=9) as raw:
            src = raw.getsockname()[1]
            raw.sendall(f'CONNECT {host}:443 HTTP/1.1\r\nHost: {host}:443\r\n\r\n'.encode('ascii'))
            header = b''
            while b'\r\n\r\n' not in header and len(header) < 8192:
                part = raw.recv(4096)
                if not part:
                    break
                header += part
            if not header.startswith((b'HTTP/1.1 200 ', b'HTTP/1.0 200 ')):
                raise ConfigError(f'无法通过 Clash 连接 {host}，检查代理端口和本机认证。')
            with ssl.create_default_context().wrap_socket(raw, server_hostname=host) as tls:
                conns = api.request('/connections').get('connections') or []
                chain = next((c['chains'] for c in conns if str(c['metadata'].get('sourcePort')) == str(src)
                              and c['metadata'].get('host', '').lower() == host), [])
                if node and (node not in chain or group not in chain):
                    raise ConfigError(f'{host} 的实际连接未命中指定北美节点。')
                if not node and chain != ['DIRECT']:
                    raise ConfigError(f'{host} 的实际连接未确认 DIRECT。')
                if trace:
                    tls.sendall(f'GET /cdn-cgi/trace HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n'.encode('ascii'))
                    with http.client.HTTPResponse(tls) as resp:
                        resp.begin()
                        loc = re.search(rb'(?m)^loc=(US|CA)\s*$', resp.read(8192))
                        if resp.status != 200 or not loc:
                            raise ConfigError('该节点的实际出口未核实为美国或加拿大。')
                        return loc[1].decode('ascii')
    except (OSError, http.client.HTTPException) as exc:
        raise ConfigError(f'无法核对 {host} 的实际出口 ({type(exc).__name__})。') from None


def verify(api, policy, node, host='doi.org'):
    live = check_rules(api, policy)
    port = policy['listeners'][0]['port']
    # Also check the ordinary port through which system-proxied Chrome normally connects.
    standard = live.get('mixed-port') or live.get('port') or port
    country = probe(api, port, TRACE, node, trace=True)
    probe(api, standard, 'api.openai.com', node)
    probe(api, standard, host)
    probe(api, port, host)
    return country
