#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""删除本工具在服务器上产生的测试记录（run/deleteCrsRunRecordById）。

注意：部分校区服务器**未实现**该接口（404 Not Found），
App 内虽有此方法，但该校后端没有对应路由，因此实际无法通过 API 删除记录；
脚本保留用于其他学校/后端版本。

安全默认：
  - 默认 dry-run（只打印将删除的 id 与目标，不发请求）；
  - `--base` 必填，源码不内置外部默认地址；
  - 真正执行必须同时给 `--execute --allow-non-test-target`；
  - 每条记录独立 try/except，一条失败不影响其余。

用法:
  python cleanup.py --base <授权目标/m-api/> --token <TOKEN> --id <RECORD_ID>
  python cleanup.py --base <...> --token <...> --id 1 2 3 --execute --allow-non-test-target
"""
import argparse
import os
import sys

from .session import Client, host_is_loopback


def main(argv=None):
    ap = argparse.ArgumentParser(prog='yunzhi-workbench cleanup', description='删除测试记录（默认 dry-run；该校后端通常 404）')
    ap.add_argument('--base', default=os.environ.get('YZ_BASE', ''),
                    help='授权目标 /m-api/ 基址（必填；也从 YZ_BASE 读）')
    ap.add_argument('--token', default=os.environ.get('YZ_TOKEN', ''), help='ACCESS_TOKEN（或 YZ_TOKEN）')
    ap.add_argument('--pub-key', default=None, help='可选：覆盖 SM2 公钥（Base64）')
    ap.add_argument('--id', nargs='+', default=[])
    ap.add_argument('--list-from', default=None, help='每行一个记录 id 的文件')
    ap.add_argument('--execute', action='store_true', help='真正发请求（默认只打印计划）')
    ap.add_argument('--allow-non-test-target', action='store_true',
                    help='访问非回环目标必须显式确认')
    args = ap.parse_args(argv)

    ids = list(args.id)
    if args.list_from:
        with open(args.list_from, encoding='utf-8') as f:
            ids += [line.strip() for line in f if line.strip()]
    ids = [x for x in ids if x]

    if not ids:
        print('[!] 没有要删除的记录 id')
        sys.exit(2)
    if not args.base:
        print('[!] 必须显式提供 --base（或 YZ_BASE）；源码不再内置外部目标地址')
        sys.exit(2)
    if not args.token:
        print('[!] 需要 --token 或环境变量 YZ_TOKEN')
        sys.exit(2)
    if not host_is_loopback(args.base) and not args.allow_non_test_target:
        print('[!] 非回环目标必须显式 --allow-non-test-target（当前 %s）' % args.base)
        sys.exit(2)

    print('[*] base=%s  ids=%d' % (args.base, len(ids)))
    if not args.execute:
        for rid in ids:
            print('  [dry-run] 将删除 id=%s' % rid)
        print('[*] 默认 dry-run，未发任何请求；确认后加 --execute。')
        return

    cli = Client(args.base, args.token, pub_key=args.pub_key)
    ok = 0
    for rid in ids:
        try:
            r = cli.call('run/deleteCrsRunRecordById', {'id': str(rid)})
            if r.get('error'):
                print('[!] delete %s 失败：%s' % (rid, r['error']))
                continue
            print('[*] delete %s -> %s' % (rid, json_brief(r)))
            ok += 1
        except Exception as exc:  # 单条异常不影响其余 id
            print('[!] delete %s 异常：%s' % (rid, exc))
    print('[*] 完成：成功 %d / 共 %d（该校后端可能 404，属预期）' % (ok, len(ids)))


def json_brief(r):
    import json
    return json.dumps(r.get('json') if r.get('json') is not None else r.get('plain'),
                      ensure_ascii=False)[:300]


if __name__ == '__main__':
    main()
