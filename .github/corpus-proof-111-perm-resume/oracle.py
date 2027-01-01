import json,hashlib,collections,re
from pathlib import PurePosixPath
DIRECTORY_ORDER=None
DIRTAILS={}
def ck(ok,msg):
    if not ok: raise ValueError(msg)

def hh(b):return hashlib.sha256(b).hexdigest()

def fh(p):
    h=hashlib.sha256()
    with p.open("rb") as f:
        for block in iter(lambda:f.read(1<<20),b""):h.update(block)
    return h.hexdigest()

def js(raw):
    def unique(pairs):
        d={}
        for k,v in pairs:
            ck(k not in d,"duplicate JSON key"); d[k]=v
        return d
    return json.loads(raw,object_pairs_hook=unique)

def jj(path):return js(path.read_bytes())

def canonical(x):return json.dumps(x,sort_keys=True,ensure_ascii=True,separators=(",",":"))

def norm(v,root,_field=None,_parent=None):
    # Portable normalization ONLY exact source-path fields, resolver source
    # map, and the complete FileReader diagnostic directory list. Preserve
    # all other strings; an unrecognized path occurrence is an explicit HOLD.
    if isinstance(v,str):
        if DIRECTORY_ORDER is not None and " not found in directories: " in v:
            match=re.fullmatch(r"MIB '([a-zA-Z0-9_-]+)' not found in directories: (.*)",v,re.DOTALL)
            if match:
                if root not in DIRTAILS:
                    DIRTAILS[root]=", ".join(str(PurePosixPath(root)/d) for d in DIRECTORY_ORDER)
                if match.group(2)==DIRTAILS[root]:
                    return "MIB '"+match.group(1)+"' not found in directories: "+", ".join(str(PurePosixPath("<pinned-corpus>")/d) for d in DIRECTORY_ORDER)
        if re.search(re.escape(root)+r'(?=/|$)',v):
            ck((_field in ("path","source_path","selected_source") or _parent=="source_paths") and (v==root or v.startswith(root+"/")),"unrecognized corpus-root occurrence")
            suffix=v[len(root):]
            ck(not suffix or (suffix.startswith("/") and PurePosixPath(suffix[1:]).as_posix()==suffix[1:] and ".." not in PurePosixPath(suffix[1:]).parts),"invalid portable source path")
            return "<pinned-corpus>"+suffix
        return v
    if type(v) is dict:
        result={}
        for k,value in v.items():
            ck(isinstance(k,str) and not re.search(re.escape(root)+r'(?=/|$)',k),"unrecognized corpus-root key")
            result[k]=norm(value,root,k,_field)
        return result
    if type(v) is list:return [norm(x,root,_field,_parent) for x in v]
    return v
def groups(rows,root):
    d=collections.defaultdict(list)
    for row in rows:d[row["name"]].append(norm(row,root))
    return {k:sorted(v,key=canonical) for k,v in d.items()}
