"""Distilled SDK metadata from Swift symbol graphs: curated Swift names, enum cases, param classes, and async variants.

Tables are extracted once per macOS SDK version using `swift-symbolgraph-extract` and cached under the XDG cache directory. Missing Xcode Command Line Tools emit a warning and fall back to an empty table.
"""
# - order: 4
# - title: Distilled SDK tables

import json, keyword, re, warnings

from fastcore.utils import *
from fastcore.xdg import xdg_cache_home

from .swifttool import sdk_path, symbolgraph

__all__ = ['sdktable', 'enumns']

_KINDS = {'swift.method', 'swift.type.method', 'swift.init'}


def _param_type(p):
    "Objective-C class for constructing options, or Swift type spelling for display."
    types = [f for f in p['declarationFragments'] if f['kind']=='typeIdentifier']
    if not types: return None,None
    # For nested classes (NSWorkspace.OpenConfiguration), the last type names the class.
    if m := re.match(r'c:objc\(cs\)(\w+)', types[-1].get('preciseIdentifier', '')): return m[1],None
    text = '.'.join(f['spelling'] for f in types)
    return None,text if text and text!='Any' else None


def _clean(s): return ' '.join(s.split())[:200]


def _parsedoc(lines):
    "An `(abstract, {param: doc})` pair from HeaderDoc comment lines: `@abstract` (else `@discussion`, else untagged lead text), plus `@param`s"
    tags, cur = {'': []}, ''
    for l in lines:
        if (m := re.match(r'\s*@(\w+)\s*(.*)', l)):
            cur = m[1]
            tags.setdefault(cur, []).append(m[2])
        else: tags.setdefault(cur, []).append(l)
    abstract = _clean(' '.join(tags.get('abstract') or tags.get('discussion') or tags['']))
    params = {}
    for p in tags.get('param', []):
        w = p.split(None, 1)
        if len(w) == 2: params[w[0]] = _clean(w[1])
    return abstract, params


def _selector(decl):
    "Read the selector outside parenthesized types and block signatures."
    flat,depth = '',0
    for ch in decl:
        if ch == '(': depth += 1
        elif ch == ')': depth -= 1
        elif not depth: flat += ch
    if parts := re.findall(r'(\w+)\s*:', flat): return ':'.join(parts) + ':'
    if match := re.match(r'[-+]\s*(\w+)', flat): return match[1]


def _read_header(lines, seldocs, clsdocs):
    cls, pending, slashes = None, None, []
    for s in lines:
        if s.startswith('///'):
            slashes.append(s[3:])
            continue
        if slashes: pending,slashes = _parsedoc(slashes),[]
        if s.startswith(('/*!', '/**')) and not s.startswith('/**/'):
            block = [s[3:]]
            while '*/' not in block[-1]:
                if (line := next(lines, None)) is None: return
                block.append(line)
            block[-1] = block[-1].partition('*/')[0]
            pending = _parsedoc(l.lstrip('* ') for l in block)
        elif m := re.match(r'@(?:interface|protocol)\s+(\w+)', s):
            cls = m[1]
            if pending and pending[0]: clsdocs.setdefault(cls, pending[0])
            pending = None
        elif s.startswith('@end'): cls = None
        elif cls and s.startswith(('-', '+')):
            while ';' not in s and '{' not in s:
                if (line := next(lines, None)) is None: return
                s += ' ' + line
            if pending and pending[0] and (sel := _selector(s)): seldocs.setdefault((cls,sel), pending)
            pending = None
        elif s and not s.startswith('//') and not re.fullmatch(r'[A-Z][A-Z0-9_]*(\(.*\))?;?', s):
            pending = None  # Availability macros can separate a comment from its declaration.


def _headerdocs(modname):
    seldocs, clsdocs = {}, {}
    fw = sdk_path()/f'System/Library/Frameworks/{modname}.framework'
    hdir = first(p for p in (fw/'Versions/A/Headers', fw/'Headers') if p.exists())
    if hdir:
        for h in hdir.glob('*.h'):
            with h.open(errors='replace') as f: _read_header(map(str.strip, f), seldocs, clsdocs)
    return seldocs, clsdocs


def _method(s, match, docs):
    owner,cls,side,sel = match.groups()
    head,_,tail = s['names']['title'].partition('(')
    params = (s.get('functionSignature') or {}).get('parameters', [])
    names = [p.get('name') for p in params]
    types = [_param_type(p) for p in params]
    labels = [label for label in tail.removesuffix(')').split(':') if label]
    e = dict(cls=cls, sel=sel, labels=labels, side=side, ptypes=[t for t,_ in types])
    if owner=='pl': e['proto'] = 1
    if any(texts := [txt for _,txt in types]): e['ptexts'] = texts
    if any(names): e['pnames'] = names
    if (hd := docs.get((cls,sel))):
        e['doc'] = hd[0]
        if any(pd := [hd[1].get(n) for n in names]): e['pdocs'] = pd
    for f in s.get('declarationFragments', []):
        if f['kind']=='keyword' and f['spelling'] in ('throws','async'): e[f['spelling']] = 1
    return head,e


def _distill(g, hdocs):
    classes, enums, props = {}, {}, {}
    seldocs, clsdocs = hdocs or ({}, {})
    for s in g['symbols']:
        usr, kind = s['identifier']['precise'], s['kind']['identifier']
        if '::SYNTHESIZED::' in usr: continue  # Swift aliases and protocol-extension copies
        if kind == 'swift.property' and (m := re.fullmatch(r'c:objc\((?:cs|pl)\)(\w+)\(py\)(\w+)', usr)):
            decl = ''.join(f['spelling'] for f in s.get('declarationFragments', []))
            if t := re.match(r'var \w+: (.+?)(?: \{.*)?$', decl): props.setdefault(m[1], {})[m[2]] = t[1]
        elif kind == 'swift.enum.case' and (m := re.fullmatch(r'c:@E@(\w+)@(\w+)', usr)):
            enums.setdefault(m[1], {})[s['pathComponents'][-1]] = m[2]
        elif kind in _KINDS and (m := re.fullmatch(r'c:objc\((cs|pl)\)(\w+)\((im|cm)\)(.+)', usr)):
            head,e = _method(s, m, seldocs)
            classes.setdefault(e['cls'], {}).setdefault(head, []).append(e)
    return dict(classes=classes, enums=enums, classdocs={k:v for k,v in clsdocs.items() if k in classes}, proptypes=props)


_tables = {}


def _cache_dir(): return xdg_cache_home()/'fastcocoa'/'v6'/sdk_path().resolve().name


def _methods(table):
    for heads in table.get('classes', {}).values():
        for head,entries in heads.items():
            for entry in entries: yield head,entry


def sdktable(modname: str) -> dict:
    "Return the distilled symbol table (`classes`, `enums`, `classdocs`, `proptypes`) for framework `modname`, cached in memory and on disk per SDK version, or `{}` if extraction fails."
    if modname in _tables: return _tables[modname]
    try:
        f = _cache_dir()/f'{modname}.json'
        if not f.exists():
            f.parent.mkdir(parents=True, exist_ok=True)
            try: hdocs = _headerdocs(modname)
            except Exception: hdocs = None  # docs are best-effort: a header parse failure must not cost the Swift names
            f.write_text(json.dumps(_distill(symbolgraph(modname), hdocs)))
        t = json.loads(f.read_text())
    except Exception as e:
        warnings.warn(f'fastcocoa: no Swift names for {modname} (symbol graph extraction failed: {e})')
        t = {}
    _tables[modname] = t
    return t


def _swiftkey(k):
    "A Python kwarg as its Swift label: one trailing underscore comes off a keyword spelling, so `for_` matches `for`"
    return k[:-1] if k.endswith('_') and keyword.iskeyword(k[:-1]) else k


_enumns = {}


class _EnumMeta(type):
    "Metaclass for enum-case namespaces, so the namespace itself displays as its case table"
    def __repr__(cls): return '\n'.join([cls.__name__] + [f'  {k} = {v!r}' for k, v in vars(cls).items() if not k.startswith('_')])


def enumns(mod, name: str) -> type:
    "Return a namespace type for Objective-C enum `name` in framework `mod` (e.g. `enumns(EventKit, 'EKSpan').thisEvent` gives `EKSpanThisEvent`)."
    key = (mod.__name__, name)
    if key not in _enumns:
        cs = sdktable(mod.__name__).get('enums', {}).get(name)
        if cs is None: raise AttributeError(name)
        _enumns[key] = _EnumMeta(name, (), {k: getattr(mod, c) for k, c in cs.items()})
    return _enumns[key]
