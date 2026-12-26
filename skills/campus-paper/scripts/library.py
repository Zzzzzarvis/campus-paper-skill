"""Use the same ledger for normal Chrome saves and the optional batch window."""
import argparse
import json
import os
from pathlib import Path
import re
import shutil
import sys
import tempfile
from urllib.parse import quote

from filelock import FileLock, Timeout

from papers import DOWNLOADS
from subscription_queue import digest, normalize, read_list, verify_pdf


def store(manifest, rows):
    with tempfile.NamedTemporaryFile('w', encoding='utf-8', delete=False, dir=manifest.parent) as f:
        json.dump(rows, f, indent=2, ensure_ascii=False)
        f.write('\n')
    os.replace(f.name, manifest)


def valid(row, folder):
    name = row.get('file', '')
    if not name or Path(name).name != name:
        return False
    path = folder / name
    return path.is_file() and not path.is_symlink() and digest(path) == row.get('sha256')


def archive(folder, doi, src, title, pages):
    source = src.expanduser().absolute()
    if source.suffix.lower() != '.pdf' or not source.is_file() or source.is_symlink():
        raise ValueError('需要已下载完成的普通 PDF 文件。')
    actual = verify_pdf(source, doi, title, minimum=pages or 2)
    sha = digest(source)
    dest = source
    if source.parent.resolve() != folder:
        stem = re.sub(r'[^\w.-]+', '_', doi)[:110]
        dest = folder / f'{stem}-{sha[:12]}.pdf'
        if not dest.exists():
            with tempfile.TemporaryDirectory(dir=folder) as tmp:
                copy = Path(tmp) / 'paper.pdf'
                shutil.copy2(source, copy)
                if digest(copy) != sha:
                    raise ValueError('文件正在变化，请等待 Chrome 完成下载。')
                if not dest.exists():
                    os.replace(copy, dest)
        if dest.is_symlink() or digest(dest) != sha:
            raise ValueError('目标文件名冲突，已保留原文件。')
    return dict(title=title, status='已核验', file=dest.name, sha256=sha, pages=actual)


def main():
    parser = argparse.ArgumentParser(description='从常用 Chrome 导入已下载的论文或检查待办清单。')
    parser.add_argument('--out', type=Path, default=DOWNLOADS / '订阅全文')
    cmds = parser.add_subparsers(dest='action', required=True)
    plan = cmds.add_parser('queue')
    plan.add_argument('doi', nargs='*')
    plan.add_argument('--list', type=Path)
    add = cmds.add_parser('import-pdf')
    add.add_argument('doi')
    add.add_argument('pdf', type=Path)
    add.add_argument('--title', default='')
    add.add_argument('--pages', type=int, help='已核实的最少页数，单页短文可指定 1')
    note = cmds.add_parser('note')
    note.add_argument('doi')
    note.add_argument('reason', choices=['login', 'captcha', 'no-access', 'not-found', 'check-pdf', 'rate-limit'])
    cmds.add_parser('status')
    args = parser.parse_args()
    folder = args.out.expanduser().resolve()
    folder.mkdir(exist_ok=True, parents=True)
    manifest = folder / 'downloads.json'
    with FileLock(str(folder / '.campus.lock'), timeout=2):
        rows = json.loads(manifest.read_bytes()) if manifest.exists() else {}
        if args.action in ('queue', 'status'):
            if args.action == 'queue':
                todo = read_list(args.list) if args.list else {}
                for value in args.doi:
                    key = normalize(value)
                    if not key:
                        raise ValueError('请提供有效的 DOI 或 doi.org 链接。')
                    todo.setdefault(key, '')
                if not todo:
                    parser.error('queue 需要 DOI 或 --list')
                for key, title in todo.items():
                    rows.setdefault(key, dict(title=title, status='待下载'))
                    if title and not rows[key].get('title'):
                        rows[key]['title'] = title
                store(manifest, rows)
            else:
                todo = rows
            for key in todo:
                row = rows[key]
                ok = valid(row, folder)
                state = '已核验' if ok else ('需要复核' if row.get('file') else row.get('status', '待下载'))
                print(json.dumps(dict(doi=key, status=state, title=row.get('title'),
                                      url='https://doi.org/' + quote(key, safe='/'),
                                      file=row.get('file') if ok else None), ensure_ascii=False))
            return
        doi = normalize(args.doi)
        if not doi:
            raise ValueError('DOI 格式无效。')
        old = rows.get(doi, {})
        if valid(old, folder):
            print('已有已核验版本', folder / old['file'])
            return
        if args.action == 'import-pdf':
            if args.pages is not None and args.pages < 1:
                parser.error('页数需为正整数')
            rows[doi] = archive(folder, doi, args.pdf, args.title or old.get('title', ''), args.pages)
        else:
            rows[doi] = dict(title=old.get('title', ''), status=args.reason)
        store(manifest, rows)
        print(doi, rows[doi]['status'], rows[doi].get('file', ''), rows[doi].get('pages', ''))


if __name__ == '__main__':
    try:
        main()
    except (ValueError, OSError, Timeout) as exc:
        sys.exit(str(exc))
