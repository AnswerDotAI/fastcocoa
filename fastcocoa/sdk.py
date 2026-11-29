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


def _has_kw(s, kw): return any(f.get('kind') == 'keyword' and f.get('spelling') == kw for f in s.get('declarationFragments', []))


def _labels(title):
    "Argument labels from a Swift name like `save(_:span:)`"
    return [l for l in title[title.index('(')+1:title.rindex(')')].split(':') if l] if '(' in title else []


def _ptypes(s):
    "Per-parameter ObjC class names (None for value/enum/block params)"
    res = []
    for p in (s.get('functionSignature') or {}).get('parameters', []):
        t = last(f for f in p['declarationFragments'] if f['kind'] == 'typeIdentifier')  # nested Swift names (NSWorkspace.OpenConfiguration) emit outer then inner: the inner is the class
        m = re.match(r'c:objc\(cs\)(\w+)', t.get('preciseIdentifier', '')) if t else None
        res.append(m[1] if m else None)
    return res


def _ptexts(s, ptypes):
    "Type spellings for positions `_ptypes` left None (value typedefs like `CGDirectDisplayID`), for signature display"
    res = []
    for p, t in zip((s.get('functionSignature') or {}).get('parameters', []), ptypes):
        sp = '.'.join(f['spelling'] for f in p['declarationFragments'] if f['kind'] == 'typeIdentifier')
        res.append(sp if t is None and sp and sp != 'Any' else None)
    return res


def _clean(s):
    "A comment body as one capped line: decorations stripped, whitespace collapsed"
    return re.sub(r'\s+', ' ', s).strip()[:200]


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


def _selparts(decl):
    "`(selector, [internal names])` for an ObjC method declaration, read from its paren-depth-0 text"
    body, flat, depth = re.sub(r'^[-+]\s*', '', decl), '', 0
    for ch in body:
        if ch == '(': depth += 1
        elif ch == ')':
            depth -= 1
            if depth == 0: flat += '\x00'
            continue
        if depth == 0: flat += ch
    parts = re.findall(r'(\w+)\s*:', flat)
    if not parts:
        m = re.match(r'\s*\x00\s*(\w+)', flat)
        return (m[1], []) if m else (None, [])
    return ':'.join(parts) + ':', re.findall(r':\s*\x00\s*(\w+)', flat)


def _headerdocs(modname):
    "Per-framework header prose: `({(cls, sel): (abstract, {param: doc})}, {cls: abstract})`, best-effort from `Headers/*.h`"
    seldocs, clsdocs = {}, {}
    fw = sdk_path()/f'System/Library/Frameworks/{modname}.framework'
    hdir = first(p for p in (fw/'Versions/A/Headers', fw/'Headers') if p.exists())
    if hdir is None: return seldocs, clsdocs
    for h in hdir.glob('*.h'):
        cls, pend, block, decl, sls = None, None, None, None, []
        for line in h.read_text(errors='replace').splitlines():
            s = line.strip()
            if decl is not None:  # a wrapped method declaration continues until ; or {
                decl += ' ' + s
                if ';' in s or '{' in s:
                    sel, _ = _selparts(decl)
                    if pend and pend[0] and sel: seldocs.setdefault((cls, sel), pend)
                    decl = pend = None
                continue
            if block is not None:  # inside a /*! or /** comment
                if '*/' in s:
                    block.append(s.split('*/')[0].lstrip('* '))
                    pend, block = _parsedoc(block), None
                else: block.append(s.lstrip('* '))
                continue
            if s.startswith('///'):
                sls.append(s.removeprefix('///'))
                continue
            if sls: pend, sls = _parsedoc(sls), []
            if s.startswith(('/*!', '/**')) and not s.startswith('/**/'):
                body = s[3:]
                if '*/' in body: pend = _parsedoc([body.split('*/')[0]])
                else: block = [body]
            elif (m := re.match(r'@(?:interface|protocol)\s+(\w+)', s)):
                cls = m[1]
                if pend and pend[0]: clsdocs.setdefault(cls, pend[0])
                pend = None
            elif s.startswith('@end'): cls = None
            elif s.startswith(('-', '+')) and cls:
                if ';' in s or '{' in s:
                    sel, _ = _selparts(s)
                    if pend and pend[0] and sel: seldocs.setdefault((cls, sel), pend)
                    pend = None
                else: decl = s
            elif s and not s.startswith('//') and not re.fullmatch(r'[A-Z][A-Z0-9_]*(\(.*\))?;?', s): pend = None  # availability macros sit between a comment and its declaration
    return seldocs, clsdocs


def _pnames(s):
    "Per-parameter internal names from the Swift signature, naming positions whose label is `_`"
    return [p.get('name') for p in (s.get('functionSignature') or {}).get('parameters', [])]


def _distill(g, hdocs=None):
    "One framework's symbol graph as `{'classes': {cls: {head: [entry,...]}}, 'enums': {objc_name: {case: constant}}, 'classdocs': {cls: abstract}, 'proptypes': {cls: {prop: swift_type}}}`"
    classes, enums, props = {}, {}, {}
    seldocs, clsdocs = hdocs or ({}, {})
    for s in g['symbols']:
        usr, kind = s['identifier']['precise'], s['kind']['identifier']
        if '::SYNTHESIZED::' in usr: continue  # Swift-version aliases and protocol-extension copies
        if kind == 'swift.property':
            if (m := re.match(r'c:objc\((?:cs|pl)\)(\w+)\(py\)(\w+)$', usr)):
                decl = ''.join(f['spelling'] for f in s.get('declarationFragments', []))
                sp = m2[1] if (m2 := re.match(r'var \w+: (.+?)(?: \{.*)?$', decl)) else None  # `var name: TYPE { get set }`
                if sp: props.setdefault(m[1], {})[m[2]] = sp
            continue
        if kind == 'swift.enum.case':
            if (m := re.match(r'c:@E@(\w+)@(\w+)$', usr)): enums.setdefault(m[1], {})[s['pathComponents'][-1]] = m[2]
        elif kind in _KINDS:
            if (m := re.match(r'c:objc\((cs|pl)\)(\w+)\((im|cm)\)(.+)$', usr)) is None: continue
            side0, cname, side, sel = m.groups()
            title = s['names']['title']
            e = dict(cls=cname, sel=sel, labels=_labels(title), side=side, ptypes=_ptypes(s))
            if side0 == 'pl': e['proto'] = 1
            if any(pt := _ptexts(s, e['ptypes'])): e['ptexts'] = pt
            if any(ns := _pnames(s)): e['pnames'] = ns
            if (hd := seldocs.get((cname, sel))):
                e['doc'] = hd[0]
                if any(pd := [hd[1].get(n) for n in ns]): e['pdocs'] = pd
            if _has_kw(s, 'throws'): e['throws'] = 1
            if _has_kw(s, 'async'): e['async'] = 1
            classes.setdefault(cname, {}).setdefault(title.split('(')[0], []).append(e)
    return dict(classes=classes, enums=enums, classdocs={k: v for k, v in clsdocs.items() if k in classes}, proptypes=props)


_tables = {}


def sdktable(
    modname:str, # Apple framework name (e.g. `'EventKit'` or `'Foundation'`)
)->dict: # Distilled symbol table (`classes`, `enums`, `classdocs`, `proptypes`), or empty dict if extraction fails
    "Return the distilled symbol table for framework `modname`, cached in memory and on disk per SDK version."
    if modname in _tables: return _tables[modname]
    try:
        f = xdg_cache_home()/'fastcocoa'/'v6'/sdk_path().resolve().name/f'{modname}.json'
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


def enumns(
    mod, # Loaded pyobjc framework module (e.g. `EventKit`)
    name:str, # Objective-C enum type name (e.g. `'EKSpan'`)
)->type: # Namespace class whose attributes map Swift case names to enum constants
    "Return a namespace type for Objective-C enum `name` in framework `mod` (e.g. `enumns(EventKit, 'EKSpan').thisEvent` gives `EKSpanThisEvent`)."
    key = (mod.__name__, name)
    if key not in _enumns:
        cs = sdktable(mod.__name__).get('enums', {}).get(name)
        if cs is None: raise AttributeError(name)
        _enumns[key] = _EnumMeta(name, (), {k: getattr(mod, c) for k, c in cs.items()})
    return _enumns[key]
