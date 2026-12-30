"""Materialize only pinned public inputs. Called on a fresh, dedicated runner."""
import hashlib, json, os, re, signal, subprocess, sys, sysconfig, tarfile, time, zipfile
from pathlib import Path, PurePosixPath
import urllib.request as urlrequest
from urllib.parse import urlsplit
from urllib.error import HTTPError

OFFICIAL="8a23813252c3af4c08ec3ddc66c3f70e4914f076dc6694555fe776f865b34338"
CORPUS_HASH="9cd6b8b9e24fec81396c8d857350b83b4185062d053f3426cbcafedd34415f68"
CORPUS_COMMIT="511b1b61a75a7b485be817f888434a9ac23a628b"
def sha(p):
    with Path(p).open('rb') as f: return hashlib.file_digest(f,'sha256').hexdigest()
class NoRedirect(urlrequest.HTTPRedirectHandler):
    def redirect_request(self,*a,**kw):
        raise RuntimeError('unexpected_download_redirect')
def get(url,host,n,dest=None):
    u=urlsplit(url)
    if u.scheme!='https' or u.netloc!=host or u.username or u.password or u.fragment or u.query:
        raise RuntimeError('unapproved_input_url')
    op=urlrequest.build_opener(urlrequest.ProxyHandler({}),NoRedirect())
    req=urlrequest.Request(url,headers={'User-Agent':'SMI-reproducible-benchmark/1 (public artifact verification)','Accept-Encoding':'identity'})
    with op.open(req,timeout=30) as body:
        if body.status!=200 or body.geturl()!=url:raise RuntimeError('unexpected_response')
        data=bytearray();count=0
        f=dest.open('xb') if dest else None
        try:
            while b:=body.read(min(1<<20,n-count+1)):
                count+=len(b)
                if count>n:raise RuntimeError('download_exceeds_frozen_size')
                if f:f.write(b)
                else:data.extend(b)
        finally:
            if f:f.close()
    return count if dest else bytes(data)
def wheel(item,folder):
    fn,need,size=item['file'],item['sha256'],item['size']
    if not re.fullmatch(r'[A-Za-z0-9_.+-]{1,200}\.whl',fn) or not re.fullmatch(r'[a-f0-9]{64}',need) or type(size)!=int or not 0<size<=32<<20:raise RuntimeError('invalid_wheel_spec')
    name,version=fn.split('-')[:2]
    project=re.sub(r"[-_.]+","-",name).lower()
    data=json.loads(get(f'https://pypi.org/pypi/{project}/{version}/json','pypi.org',4<<20))
    matches=[x for x in data['urls'] if x['filename']==fn and x['digests']['sha256']==need and x['size']==size and x['packagetype']=='bdist_wheel']
    if len(matches)!=1:raise RuntimeError('pypi_artifact_does_not_match_lock')
    p=folder/fn
    if get(matches[0]['url'],'files.pythonhosted.org',size,p)!=size or sha(p)!=need:
        raise RuntimeError('wheel_hash_or_size_mismatch')
    return p
def _run(args,env,deadline,cwd=None):
    left=deadline-time.monotonic()
    if left<1:raise RuntimeError('staging_budget_exhausted')
    # Never expose arbitrary build, dependency or fixture output in Actions logs.
    p=subprocess.Popen(list(map(str,args)),env=env,cwd=cwd,stdout=subprocess.DEVNULL,stderr=subprocess.DEVNULL,start_new_session=True)
    try:
        if p.wait(timeout=left)!=0:raise RuntimeError('staging_subprocess_nonzero')
    except BaseException:
        try:os.killpg(p.pid,signal.SIGKILL)
        except ProcessLookupError:pass
        p.wait();raise
def lfsafe(p):
    return not p.is_symlink() and p.is_file()
def _mkvenv(path,deadline,env):
    _run([sys.executable,'-I','-m','venv',path],env,deadline)
    return path/'bin'/'python'
def _install(py,files,env,deadline):
    _run([py,'-I','-m','pip','--isolated','--disable-pip-version-check','install','--no-cache-dir',
         '--no-index','--no-deps','--only-binary=:all:','--no-compile',*files],env,deadline)
def _safe_rel(name):
    rel=PurePosixPath(name)
    if rel.is_absolute() or '..' in rel.parts or '\\' in name or '\x00' in name:
        raise RuntimeError('unsafe_archive_member')
    return rel
def unpack_mibs(src,dst,index_path):
    """Recreate exact historical manifest from verified public archive; no large git blob necessary."""
    root=(f'librenms-{CORPUS_COMMIT}','mibs');observed=set();total=0
    with tarfile.open(src,'r|gz') as t:
        for item in t:
            rel=_safe_rel(item.name)
            if rel.parts[:2]!=root or len(rel.parts)<=2:continue
            path=PurePosixPath(*rel.parts[2:]).as_posix();p=dst/path
            if item.isdir():p.mkdir(exist_ok=True,parents=True);continue
            if not item.isreg() or path in observed or len(observed)>=4984:raise RuntimeError('unexpected_corpus_member')
            total+=item.size
            if not (0<=item.size<=47947619) or total>433878906:raise RuntimeError('corpus_unpacked_size')
            p.parent.mkdir(exist_ok=True,parents=True)
            f=t.extractfile(item);count=0
            with f,p.open('xb') as dest:
                while b:=f.read(1<<20):count+=len(b);dest.write(b)
            if count!=item.size:raise RuntimeError('truncated_corpus_member')
            observed.add(path)
    if total!=433878906 or len(observed)!=4984:raise RuntimeError('corpus_inventory_mismatch')
    dirs=[dst]+sorted((p for p in dst.rglob('*') if p.is_dir()),key=lambda p:p.relative_to(dst).as_posix())
    extensions=['','.mib','.txt','.my'];files=[];nm={};best={}
    order={d.relative_to(dst).as_posix():i for i,d in enumerate(dirs)}
    for d in dirs:
        for f in sorted(d.iterdir()):
            if not f.is_file():continue
            row=dict(path=f.relative_to(dst).as_posix(),bytes=f.stat().st_size,sha256=sha(f));files.append(row)
            if not f.name.startswith('.') and f.suffix.lower() in extensions:nm.setdefault(f.stem,[]).append(row['path'])
    for row in files:
        f=PurePosixPath(row['path'])
        if f.suffix not in extensions or f.stem not in nm:continue
        rank=(order[f.parent.as_posix()],extensions.index(f.suffix))
        if f.stem not in best or rank<best[f.stem][0]:best[f.stem]=(rank,row)
    targets=[dict(name=n,**best[n][1],aliases=nm[n]) for n in sorted(nm)]
    selected=[r for r in targets if r['bytes']<=10*1024**2];over=[r for r in targets if r['bytes']>10*1024**2]
    doc=dict(commit=CORPUS_COMMIT,archive_sha256=CORPUS_HASH,directory_order=list(order),extension_order=extensions,
             files=files,targets=selected,oversize=over)
    if (len(dirs),len(selected),sum(x['bytes'] for x in selected))!=(418,4820,364152375):raise RuntimeError('corpus_counts')
    index_path.write_text(json.dumps(doc,sort_keys=True,indent=2)+'\n')
    if sha(index_path)!='e1cf72bf236d437afddcc8885e692c8eeca77e6baf2843ab376115931b1c2b45':raise RuntimeError('corpus_manifest_mismatch')
def unpack_source(source,rev,dst):
    # No checkout hooks. Only files proven to be from the frozen Git tree.
    proc=subprocess.Popen(['git','-C',str(source),'archive',rev],stdout=subprocess.PIPE,stderr=subprocess.DEVNULL)
    try:
        with tarfile.open(fileobj=proc.stdout,mode='r|') as t:
            for entry in t:
                rel=_safe_rel(entry.name);p=dst/rel
                if entry.isdir():p.mkdir(exist_ok=True,parents=True);continue
                if not entry.isreg() or not (0<=entry.size<=64<<20):raise RuntimeError('unexpected_git_member')
                p.parent.mkdir(exist_ok=True,parents=True)
                with t.extractfile(entry) as f,p.open('xb') as g:
                    while b:=f.read(1<<20):g.write(b)
                os.chmod(p,entry.mode & 0o755)
    finally:
        proc.stdout.close()
        if proc.wait()!=0:raise RuntimeError('git_archive_failed')
def integrity(source,rev,wheel_file):
    with zipfile.ZipFile(wheel_file) as z:
        names=z.namelist()
        if len(names)!=len(set(names)) or z.testzip():raise RuntimeError('wheel_zip_invalid')
        payload={x for x in names if x.startswith('trishul_smi/') and not x.endswith('/')}
        repo=set(subprocess.check_output(['git','-C',source,'ls-tree','-r','--name-only',rev,'--','trishul_smi'],text=True).splitlines())
        if repo!=payload:raise RuntimeError('candidate_wheel_member_inventory')
        for n in sorted(payload):
            if subprocess.check_output(['git','-C',source,'show',rev+':'+n])!=z.read(n):raise RuntimeError('candidate_wheel_member_difference')
    return len(payload)
def _stage(m,work,source,deadline):
    """Returns immutable private local paths by arm. Never return paths into public job logs."""
    work,source=Path(work),Path(source)
    if sys.version_info[:3]!=(3,12,16) or len(m['runtime_wheels'])!=22 or len(m['build_wheels'])!=8 or m['baseline']['sha256']!=OFFICIAL:raise RuntimeError('input_lock_invalid')
    env=dict(PATH=f'{Path(sys.executable).parent}:/usr/bin:/bin',LD_LIBRARY_PATH=sysconfig.get_config_var('LIBDIR'),
             HOME=str(work/'home'),TMPDIR=str(work/'tmp'),LC_ALL='C.UTF-8',LANG='C.UTF-8',TZ='UTC',
             SOURCE_DATE_EPOCH=str(m['source_date_epoch']),PIP_NO_INDEX='1',PIP_NO_CACHE_DIR='1',
             PYTHONHASHSEED='621063',OMP_NUM_THREADS='1',OPENBLAS_NUM_THREADS='1')
    d=work/'inputs';d.mkdir(mode=0o700)
    runtime=[wheel(i,d) for i in m['runtime_wheels']]
    build=[wheel(i,d) for i in m['build_wheels']]
    a=wheel(m['baseline'],d)
    env['PIP_FIND_LINKS']=str(d)
    um=work/'candidate-source';um.mkdir();unpack_source(source,m['candidate_sha'],um)
    builder=_mkvenv(work/'builder',deadline,env)
    _install(builder,build,env,deadline)
    # Mirror worker18's verified gate: isolated sdist, then wheel FROM that sdist.
    out=work/'dist';out.mkdir()
    _run([builder,'-I','-m','build','-q','--outdir',out],env,deadline,cwd=um)
    wheels=sorted(out.glob('*.whl'))
    if len(wheels)!=1 or sha(wheels[0])!=m['candidate_wheel_sha']:raise RuntimeError('candidate_exact_wheel_not_reproduced')
    n=integrity(source,m['candidate_sha'],wheels[0])
    arms={};inventories=[]
    from evidence import installed
    for name,artifact in [('A0',a),('A1',a),('C0',wheels[0])]:
        py=_mkvenv(work/name,deadline,env);_install(py,[*runtime,artifact],env,deadline)
        _run([py,'-I','-m','pip','--isolated','--disable-pip-version-check','check'],env,deadline)
        installed(work/name,artifact)
        for dep in runtime:installed(work/name,dep)
        expected_version='0.6.3' if name=='C0' else '0.6.2'
        info=work/name/'runtime-inventory.json'
        prog="import sys,importlib.metadata as im,json;from pathlib import Path;import trishul_smi as x; assert Path(x.__file__).resolve().is_relative_to(Path(sys.prefix).resolve());assert sys.version_info[:3]==(3,12,16);assert im.version('trishul-smi')==sys.argv[1];Path(sys.argv[2]).write_text(json.dumps(sorted((k.metadata['Name'].lower().replace('_','-'),k.version) for k in im.distributions())))"
        _run([py,'-I','-B','-c',prog,expected_version,info],env,deadline)
        inventories.append([row for row in json.loads(info.read_text()) if row[0]!='trishul-smi'])
        arms['C' if name=='C0' else name]=str(py)
    if inventories[0]!=inventories[1] or inventories[1]!=inventories[2] or len(inventories[0])<22:
        raise RuntimeError('installed_runtime_versions_disagree')
    corpus_tar=d/'mibs.tar.gz'
    if get(f'https://codeload.github.com/librenms/librenms/tar.gz/{CORPUS_COMMIT}','codeload.github.com',88696291,corpus_tar)!=88696291 or sha(corpus_tar)!=CORPUS_HASH:raise RuntimeError('pinned_corpus_hash_mismatch')
    corpus=work/'mibs';corpus.mkdir();unpack_mibs(corpus_tar,corpus,work/'corpus-manifest.json')
    if time.monotonic()>deadline:raise RuntimeError('setup_time_limit')
    return dict(arms=arms,work=str(work),mibs=str(corpus),runtime_files=n,dependency_inventory=inventories[0],format='candidate-release-v1')

def stage(m,work,source,deadline):
    # Absolute monotonic stage budget, including per-read stalls, tar streaming, hash verification and build grandchildren.
    def expire(*unused):raise TimeoutError('absolute_staging_deadline')
    left=deadline-time.monotonic()
    if left<=0:raise TimeoutError('absolute_staging_deadline')
    old=signal.signal(signal.SIGALRM,expire);signal.setitimer(signal.ITIMER_REAL,left)
    try:return _stage(m,work,source,deadline)
    finally:signal.setitimer(signal.ITIMER_REAL,0);signal.signal(signal.SIGALRM,old)
