"""Preview, install, verify and undo a per-profile campus download policy."""
import argparse
import base64
import copy
import hashlib
import json
import os
from pathlib import Path
import re
import sys
import tempfile
import time

import yaml
from filelock import FileLock, Timeout

from controller import Controller, ConfigError, load_config, profile
from routing import GROUP, INBOUND, GPT, GPT_HOSTS, available_port, build, candidates, extra_domain, verify, check_rules, probe, TRACE


def digest(data):
    return hashlib.sha256(data).hexdigest()


def atomic(path, data):
    fd, name = tempfile.mkstemp(dir=path.parent, prefix='.campus-')
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(name, path)
    finally:
        Path(name).unlink(missing_ok=True)


def encode(value):
    return json.dumps(value, ensure_ascii=True, separators=(',', ':')).encode()


def extension(original, policy):
    source = original.decode('utf-8-sig')
    if not source.strip():
        source = 'function main(config) { return config; }'
    if not re.search(r'\bfunction\s+main\s*\(', source):
        raise ConfigError('当前扩展不是标准 function main 脚本，未修改。')
    # Nest the existing function to preserve its name, helpers and return value.
    return ('''// campus-paper managed profile. Use setup_routes.py restore to remove.
function main(config, profileName) {
  const previous = (function () {
''' + source + '''
    return main;
  })();
  const result = previous(config, profileName) || config;
  const policy = ''' + encode(policy).decode() + ''';
  // A renamed or removed node must not invalidate the entire subscription.
  const group = policy["proxy-groups"][0];
  group.proxies = group.proxies.filter(name =>
    name === "REJECT" || (result.proxies || []).some(item => item.name === name));
  if (group.use) {
    group.use = group.use.filter(name => (result["proxy-providers"] || {})[name]);
    if (group.use.length === 0) delete group.use;
  }
  for (const key of ["rules","proxy-groups","listeners"]) {
    result[key] = policy[key].concat(result[key] || []);
  }
  return result;
}
''').encode()


def clean_config(raw, old):
    cfg = copy.deepcopy(raw)
    if old:
        policy = old['policy']
        for key in ('listeners', 'proxy-groups', 'rules'):
            values = cfg.get(key) or []
            owned = policy[key]
            if values[:len(owned)] == owned:
                cfg[key] = values[len(owned):]
    if (any(p.get('name') == GROUP for p in (cfg.get('proxy-groups') or []) + (cfg.get('proxies') or []))
            or any(p.get('name') == INBOUND for p in cfg.get('listeners') or [])
            or any(GROUP in str(r) or INBOUND in str(r) for r in cfg.get('rules') or [])):
        raise ConfigError('配置包含同名组、监听器或已改动的分流规则。请先检查配置以免覆盖其他设置。')
    return cfg


def merged(config, policy):
    result = copy.deepcopy(config)
    for key, values in policy.items():
        result[key] = values + (result.get(key) or [])
    return result


def serialized(cfg):
    return yaml.safe_dump(cfg, allow_unicode=True, sort_keys=False, width=100000).encode()


def reload_live(api, runtime, cfg, selections):
    # Mihomo restricts paths to its data directory. Keep temporary files there,
    # with user-only permissions, and leave Verge's generated YAML untouched.
    fd, tmp = tempfile.mkstemp(dir=runtime.parent, prefix='.campus-', suffix='.yaml')
    try:
        with os.fdopen(fd, 'wb') as handle:
            handle.write(serialized(cfg))
        api.reload(tmp)
        api.restore_selections(selections, GROUP)
    finally:
        Path(tmp).unlink(missing_ok=True)


def state_path(target):
    tag = digest(str(target).encode('utf-8'))[:24]
    return Path.home() / '.campus-paper' / 'profiles' / (tag + '.json')


def read_state(path):
    return json.loads(path.read_bytes()) if path.exists() else None


def active(api):
    if not api.request('/version').get('meta'):
        raise ConfigError('此工具需要 Mihomo 内核。')
    live = api.request('/configs')
    if str(live.get('mode', '')).lower() != 'rule':
        raise ConfigError('请使用 Clash 规则模式（Rule），切换完成后重试。')
    return live


def verified_port(expected=None):
    path, script = profile()
    record = read_state(state_path(script or path))
    if not record or record.get('pending'):
        raise ConfigError('尚未完成分流配置。请先运行 setup_routes.py apply。')
    if digest((script or path).read_bytes()) != record['installed']:
        raise ConfigError('配置已由外部修改，请先检查分流。')
    api = Controller(load_config(path))
    policy = record['policy']
    check_rules(api, policy)
    if api.selections().get(GROUP) != record['node']:
        raise ConfigError('北美出口已切换，请先重新运行 setup_routes.py apply。')
    port = policy['listeners'][0]['port']
    if expected is not None and port != expected:
        raise ConfigError('校园入口已更改。请重启工具后续传。')
    return port


def observe(api, old, host, seconds):
    if not old or old.get('pending'):
        raise ConfigError('未安装分流或正在配置。')
    check_rules(api, old['policy'])
    deadline = time.monotonic() + seconds
    expected_gpt = any(host == key or host.endswith('.' + key) for key in GPT + GPT_HOSTS)
    while True:
        connections = api.request('/connections').get('connections') or []
        chains = [item.get('chains', []) for item in connections
                  if item.get('metadata', {}).get('host', '').lower() == host]
        if chains:
            if expected_gpt:
                if all(GROUP in c and old['node'] in c for c in chains):
                    print(host, old['country'], '已核实策略组', len(chains))
                    return
            elif all(c == ['DIRECT'] for c in chains):
                print(host, 'DIRECT', len(chains))
                return
            raise ConfigError(f'{host} 仍有连接未命中目标规则，检查浏览器代理和旧连接。')
        if time.monotonic() >= deadline:
            raise ConfigError(f'未观测到 {host} 的活动连接。')
        time.sleep(.5)


def choose(api, policy, nodes):
    group = policy['proxy-groups'][0]['name']
    options = api.request('/proxies')['proxies'].get(group, {}).get('all', [])
    eligible = [n for n, _ in nodes if n in options]
    if not eligible:
        raise ConfigError('策略组中没有可用的北美节点。请检查订阅是否已就绪。')
    last = ''
    for name in eligible[:5]:
        api.select(group, name)
        try:
            country = probe(api, policy['listeners'][0]['port'], TRACE, name, trace=True, group=group)
            probe(api, policy['listeners'][0]['port'], 'api.openai.com', name, group=group)
            return name, country
        except ConfigError as exc:
            last = str(exc)
    raise ConfigError('本轮没有核实可用的美加出口。' + last)


def run(args):
    path, script = profile()
    target = script or path
    state = state_path(target)
    cfg = load_config(path)
    api = Controller(cfg)
    before = target.read_bytes()
    old = read_state(state)
    saved = base64.b64decode(old['original']) if old else before
    if args.action == 'plan':
        live = api.request('/configs')
        print(json.dumps(dict(client='Clash Verge Rev' if script else 'Mihomo',
                              controller=api.kind, mode=live.get('mode'),
                              tun=bool((live.get('tun') or {}).get('enable')),
                              candidates=len(candidates(api, cfg)), installed=bool(old),
                              backup=str(state) if old else None), ensure_ascii=False))
        return
    if old and digest(before) != old['installed'] and not (old.get('pending') and digest(before) in (old.get('previous'), digest(saved))):
        raise ConfigError(f'活动配置已被其他程序改写，保留原状。备份位于 {state}')
    if args.action == 'restore' and not old:
        print('当前配置没有安装记录。')
        return
    if args.action == 'observe':
        return observe(api, old, args.host.strip().lower(), min(120, max(0, args.seconds)))
    host = extra_domain(args.host)
    if args.action == 'check':
        if not old or old.get('pending'):
            raise ConfigError('请先完成 apply 或使用 restore 复原。')
        node = api.selections().get(GROUP)
        if not node or node != old['node']:
            raise ConfigError('当前选项与已核实的节点不同，请重新 apply。')
        country = verify(api, old['policy'], node, host)
        print(f'GPT {country} | {host} DIRECT | 127.0.0.1:{old["port"]}')
        return
    active(api)
    if old and old.get('pending') and args.action != 'restore':
        raise ConfigError('检测到中断的写入。请先运行 restore。')
    base = clean_config(cfg, old)
    if args.action == 'restore':
        desired, after, record = base, saved, None
    else:
        domains = set(old.get('domains', [])) if old else set()
        domains.update(extra_domain(d) for d in args.campus_domain)
        nodes = candidates(api, base)
        if args.node:
            nodes = [pair for pair in nodes if pair[0] == args.node]
        if old and not args.node and domains == set(old['domains']):
            current = api.selections().get(GROUP)
            if current == old['node']:
                try:
                    country = verify(api, old['policy'], current, host)
                    print(f'沿用已核实配置 | GPT {country} | {host} DIRECT | 127.0.0.1:{old["port"]}')
                    return
                except ConfigError:
                    pass
        port = old['port'] if old else available_port()
        policy = build(nodes, domains, port)
        record = dict(original=base64.b64encode(saved).decode('ascii'), installed=digest(before),
                      policy=policy, port=port, domains=sorted(domains), pending=True,
                      previous=digest(before))
    selections = api.selections()
    previous = merged(base, old['policy']) if old and GROUP in selections else cfg
    # An incomplete journal is recoverable even if the controller disconnects.
    if target.read_bytes() != before or profile() != (path, script):
        raise ConfigError('当前订阅已变更，未提交。')
    written = False
    try:
        if record:
            atomic(state, encode(record))
            # Qualify candidates through this local listener before changing live GPT traffic.
            trial = copy.deepcopy(policy)
            trial_port = available_port()
            trial_in = INBOUND + '-probe-' + str(trial_port)
            trial_group = GROUP + '-probe-' + str(trial_port)
            trial['proxy-groups'][0]['name'] = trial_group
            trial['listeners'][0].update(port=trial_port, name=trial_in)
            trial['rules'] = [f'IN-NAME,{trial_in},{trial_group}']
            reload_live(api, path, merged(previous, trial), selections)
            if GROUP in selections:
                api.select(GROUP, selections[GROUP])
            node, country = choose(api, trial, nodes)
            # Persist only the qualified node. A subscription refresh cannot select another region.
            policy = build([pair for pair in nodes if pair[0] == node], domains, port)
            desired = merged(base, policy)
            after = extension(saved, policy) if script else serialized(desired)
            record.update(policy=policy, installed=digest(after))
            atomic(state, encode(record))
            reload_live(api, path, desired, selections)
            api.select(GROUP, node)
            country = verify(api, policy, node, host)
            record.update(node=node, country=country, pending=False)
            record.pop('previous', None)
        else:
            reload_live(api, path, desired, selections)
            if GROUP in api.selections():
                raise ConfigError('复原后仍检测到专用组。')
        if target.read_bytes() != before or profile() != (path, script):
            raise ConfigError('操作期间切换或编辑了订阅，请重新加载当前配置。')
        atomic(target, after)
        written = True
        if record:
            atomic(state, encode(record))
            print(f'已配置 | GPT {country} | {host} DIRECT | 127.0.0.1:{port} | 本地备份 {state}')
        else:
            state.unlink()
            print('已恢复原配置并移除本工具的分流。')
    except BaseException:
        if written and target.read_bytes() == after:
            atomic(target, before)
        try:
            if profile() == (path, script) and target.read_bytes() == before:
                reload_live(api, path, previous, selections)
                if GROUP in selections:
                    api.select(GROUP, selections[GROUP])
            else:
                raise ConfigError('切换了订阅或同时编辑了文件')
        except Exception:
            raise ConfigError(f'无法确认运行中的配置已恢复。请在 Clash 重新加载原订阅，备份位置 {state}') from None
        if old:
            atomic(state, encode(old))
        else:
            state.unlink(missing_ok=True)
        raise


def main():
    parser = argparse.ArgumentParser(description='Clash Verge Rev / Mihomo 校园论文分流')
    parser.add_argument('action', choices=['plan', 'apply', 'check', 'observe', 'restore'])
    parser.add_argument('--campus-domain', action='append', default=[], help='新增学校或论文域名，可重复')
    parser.add_argument('--host', default='doi.org', help='实际验证的论文站点，需支持 HTTPS')
    parser.add_argument('--seconds', type=int, default=5, help='observe 等待连接的秒数')
    parser.add_argument('--node', help='限定一个可识别的美加节点名称')
    args = parser.parse_args()
    if args.action in ('plan', 'check', 'observe'):
        return run(args)
    root = Path.home() / '.campus-paper'
    (root / 'profiles').mkdir(mode=0o700, parents=True, exist_ok=True)
    with FileLock(str(root / 'routes.lock'), timeout=1):
        return run(args)


if __name__ == '__main__':
    try:
        main()
    except (ConfigError, OSError, KeyError, ValueError, TypeError, Timeout) as exc:
        sys.exit(str(exc) if isinstance(exc, (ConfigError, OSError, Timeout)) else
                 '配置格式异常。请在本机检查订阅、扩展脚本和控制端口。')
