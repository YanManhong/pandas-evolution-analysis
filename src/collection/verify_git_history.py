"""只下载 Git 提交对象，核对默认分支历史与 API 提交集合；证书验证始终开启。"""
from __future__ import annotations
import argparse
from datetime import datetime, timezone
import json
import hashlib
import os
from pathlib import Path
import shutil
import subprocess


def parse_time(value):
    result=datetime.fromisoformat(value.replace('Z','+00:00'))
    if result.tzinfo is None:raise ValueError('核验时间必须包含时区。')
    return result.astimezone(timezone.utc)


def parse_git_log(text):
    rows=[]
    for line in text.splitlines():
        if not line:continue
        parts=line.split('\t')
        if len(parts)!=3:raise ValueError('Git log 输出不符合 SHA/作者时间/提交时间三列定义。')
        rows.append(dict(zip(['sha','author_date','committer_date'],parts)))
    return rows


def compare_commits(git_rows,api_rows,start,end):
    lower,upper=parse_time(start),parse_time(end)
    # REST 端筛提交时间，原清洗程序另按作者时间筛选；两种条件都显式核对。
    git_ids={r['sha'] for r in git_rows if lower<=parse_time(r['committer_date'])<upper
             and lower<=parse_time(r['author_date'])<upper}
    api_ids={r['sha'] for r in api_rows}
    missing,extra=sorted(git_ids-api_ids),sorted(api_ids-git_ids)
    fingerprint=lambda ids:hashlib.sha256('\n'.join(sorted(ids)).encode('utf-8')).hexdigest()
    return dict(status='passed' if not missing and not extra else 'mismatch',git_count=len(git_ids),
                api_count=len(api_ids),missing_from_api=missing,missing_from_git=extra,
                git_sha_set_digest=fingerprint(git_ids),api_sha_set_digest=fingerprint(api_ids))


def verify(data_dir,proxy=None,repo='pandas-dev/pandas',branch='main',refresh=True):
    if not shutil.which('git'):raise RuntimeError('未找到已有 Git 程序。')
    meta=json.loads((data_dir/'raw/metadata.json').read_text(encoding='utf-8'))
    if meta['repo']!=repo:raise ValueError('Git 仓库与数据元信息不一致。')
    cache=(data_dir/'git-history'/'pandas.git').resolve()
    cache.parent.mkdir(parents=True,exist_ok=True)
    env=os.environ.copy();env.update(GIT_TERMINAL_PROMPT='0',GCM_INTERACTIVE='Never',GIT_NO_LAZY_FETCH='1')
    base=['git','-c','http.sslBackend=openssl','-c','http.sslVersion=tlsv1.2','-c','credential.helper=']
    if proxy:base+=['-c','http.proxy='+proxy]
    def run(args,timeout=240):
        result=subprocess.run(base+args,capture_output=True,text=True,encoding='utf-8',errors='replace',env=env,timeout=timeout)
        if result.returncode:
            # 只反馈命令类别和退出码，避免代理认证参数进入可提交报告。
            error=result.stderr[-500:]
            if proxy:error=error.replace(proxy,'[proxy]')
            raise RuntimeError(f'Git 操作失败，退出码 {result.returncode}：{error}')
        return result.stdout
    if not cache.exists():run(['init','--bare',str(cache)])
    remote='https://github.com/'+repo+'.git'
    existing=subprocess.run(base+['-C',str(cache),'remote','get-url','origin'],capture_output=True,text=True,env=env)
    if existing.returncode:run(['-C',str(cache),'remote','add','origin',remote])
    elif existing.stdout.strip()!=remote:raise RuntimeError('核验缓存的 origin 与目标仓库不一致。')
    if refresh:
        print('拉取默认分支的全部提交对象（tree:0，不下载文件树和代码内容） ...',flush=True)
        run(['-C',str(cache),'fetch','--no-tags','--filter=tree:0','origin',f'+refs/heads/{branch}:refs/remotes/origin/{branch}'])
    head=run(['-C',str(cache),'rev-parse',f'refs/remotes/origin/{branch}']).strip()
    text=run(['-C',str(cache),'log','--no-patch','--format=%H%x09%aI%x09%cI',f'refs/remotes/origin/{branch}'])
    git_rows=parse_git_log(text)
    api=[]
    with (data_dir/'raw/commits.jsonl').open(encoding='utf-8') as stream:
        for line in stream:
            if line.strip():
                obj=json.loads(line)
                if parse_time(meta['start'])<=parse_time(obj['commit']['author']['date'])<parse_time(meta['end']):api.append(obj)
    result=compare_commits(git_rows,api,meta['start'],meta['end'])
    result.update(checked_at=datetime.now(timezone.utc).isoformat(),repo=repo,branch=branch,head=head,
                  start=meta['start'],end_exclusive=meta['end'],full_reachable_commit_objects=len(git_rows),
                  filter='tree:0',tls_certificate_verification=True,
                  scope='Full commit DAG reachable from the current default branch; not all remote branches or deleted commits.',
                  cache_bytes=sum(p.stat().st_size for p in cache.rglob('*') if p.is_file()))
    (data_dir/'raw/git_verification.json').write_text(json.dumps(result,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps({k:result[k] for k in ['status','git_count','api_count','full_reachable_commit_objects','cache_bytes']},ensure_ascii=False),flush=True)
    return result


if __name__=='__main__':
    from collect_data import PROJECT_ROOT,load_setting
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--data-dir',type=Path,default=PROJECT_ROOT/'data')
    parser.add_argument('--offline',action='store_true',help='使用已经抓取的 Git 提交缓存重新核验，不联网')
    args=parser.parse_args()
    result=verify(args.data_dir,proxy=load_setting('GITHUB_PROXY'),refresh=not args.offline)
    if result['status']!='passed':raise SystemExit('Git 与 API 集合不一致，必须先核实差异再交付分析。')
