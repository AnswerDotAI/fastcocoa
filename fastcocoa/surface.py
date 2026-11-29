"""Browse and search the distilled SDK: documented signatures, class and framework references, and cross-framework search.

`sdksearch`, `sdkclass`, `sdkgroups`, and `full_docs` are re-exported at top-level `fastcocoa`.
"""
# - order: 3
# - title: SDK surface and search

import keyword, objc, re
from datetime import datetime

from fastcore.utils import *
from fastcore.apisurface import mk_doc, mk_sig, OpGroup, full_docs

from fastcore.xdg import xdg_cache_home
from .sdk import _tables, sdktable
from .swifttool import sdk_path

__all__ = ['sdkops', 'sdkclass', 'sdkgroups', 'sdksearch', 'full_docs']

_STUBS = ['Foundation', 'AppKit', 'EventKit', 'Contacts', 'Photos', 'AVFoundation', 'Speech']
_annos = {}


_PYTYPES = dict(String=str, Date=datetime, Data=bytes, Bool=bool, Int=int, UInt=int,
    Double=float, Float=float, CGFloat=float, TimeInterval=float)  # bridged Swift value types, as the Python types the bridge accepts


def _anno(tn):
    "The type named `tn` as a signature annotation: the Python type a bridged value converts from, the live class, or a display placeholder"
    if tn not in _annos:
        if tn in _PYTYPES: _annos[tn] = _PYTYPES[tn]
        else:
            try: _annos[tn] = objc.lookUpClass(tn)
            except objc.error: _annos[tn] = type(tn, (), {'__module__': 'builtins'})  # display-only placeholder: inspect renders bare names only for builtins
    return _annos[tn]


def _swiftname(head, labels): return f"{head}({''.join(l + ':' for l in labels)})"


class SdkOp:
    "One distilled table entry as a documented, introspectable operation record (the `fastcore.apisurface` duck)"
    def __init__(self, framework, head, e):
        self.framework, self.name, self.entry = framework, head, e
        self.group = [framework, e['cls']]
        pnames = e.get('pnames') or [f'arg{i}' for i in range(len(e['labels']))]
        self.params = [n if l == '_' else l for l, n in zip(e['labels'], pnames)]
        self.required_params = list(self.params)  # Cocoa has no optional params
        self.param_types = {p: _anno(t or x) for p, t, x in zip(self.params, e['ptypes'], e.get('ptexts') or [None]*len(self.params)) if t or x}
        self.param_defaults = {}
        self.param_docs = {p: d for p, d in zip(self.params, e.get('pdocs') or []) if d}
        self.summary = e.get('doc', '')
        self.docs_url = f"https://developer.apple.com/documentation/{framework.lower()}/{e['cls'].lower()}/{_swiftname(head, e['labels']).lower()}"
        sp = {p: p + '_' if keyword.iskeyword(p) else p for p in self.params}  # the inverse of `swiftkey`: labels stay Swift's, only keywords grow an underscore
        self.__signature__ = mk_sig(self, sp)
        self.__doc__ = mk_doc(self, self.__signature__, sp)

    def __repr__(self): return f'<SdkOp {_opline(self)}>'


def _opline(op, link=True):
    "A one-bullet listing line in Cocoa's own casing: `[EKEventStore.save](url)(event, span): *abstract*`"
    head = f"{op.entry['cls']}.{op.name}"
    if link: head = f'[{head}]({op.docs_url})'
    head += f"({', '.join(op.__signature__.parameters)})"
    if op.entry.get('proto'): head += ' [protocol]'
    return f"{head}: *{op.summary}*" if op.summary else head


def sdkops(
    framework:str, # Apple framework name
    head:str, # Swift method or init head name
    entries:list[dict], # Distilled table entries for `head`
)->list[SdkOp]: # Documented `SdkOp` records with overload variants stacked in each docstring
    "Build `SdkOp` records for `head`'s distilled table entries."
    ops = [SdkOp(framework, head, e) for e in entries]
    if len(ops) > 1:
        for op in ops:
            others = '\n'.join(f'- {_opline(o)}' for o in ops if o is not op)
            op.__doc__ += f'\n\nOverloads:\n{others}'
    return ops


class SdkGroup(OpGroup):
    "An `OpGroup` whose listing keeps Cocoa's own casing (`EKEventStore.save`, not `ek_event_store.save`)"
    def __init__(self, name, ops):
        super().__init__(name, ops)
        self.__doc__ = '\n'.join(f'- {_opline(op)}' for op in self.ops)

    def _repr_markdown_(self): return f'## {self.name}\n\n{self.__doc__}'  # the title is repr-only: `full_docs` headings come from the group tree
    __repr__ = _repr_markdown_


_TYPECODES = {'c': 'bool', 'B': 'bool', 'i': 'int', 'l': 'int', 'q': 'int', 'Q': 'int', 'I': 'int', 'f': 'float', 'd': 'float', '@': 'object'}


def _propline(p, proptypes):
    "One property bullet: the graph's Swift type spelling when known, else decoded from the runtime typestr"
    ts = p['typestr'].decode() if isinstance(p['typestr'], bytes) else p['typestr']
    tn = proptypes.get(p['name']) or p.get('classname') or (m[1] if ts[:1] == '{' and (m := re.match(r'\{(\w+)=', ts)) else _TYPECODES.get(ts[:1], '?'))
    if tn in _PYTYPES: tn = _PYTYPES[tn].__name__  # bridged value types display as the Python type, like signatures do
    return f"- {p['name']} ({tn}{', readonly' if p.get('readonly') else ''})"


def _livecls(c):
    try: return objc.lookUpClass(c)
    except objc.error: return None


def sdkclass(
    c, # Class object, instance, or Objective-C class name string
    framework:str=None, # Framework name, needed only when `c` is a string not in any loaded table
)->SdkGroup: # Browsable class reference with methods, inits, and declared properties
    "Return one class as a browsable Markdown reference with signatures, abstracts, and declared properties."
    name = c if isinstance(c, str) else c.__name__
    if framework is None: framework = _clsframework(c if isinstance(c, str) else type(c) if not isinstance(c, type) else c)
    t = sdktable(framework)
    heads = t.get('classes', {}).get(name, {})
    g = SdkGroup(name, [op for h, es in sorted(heads.items()) for op in sdkops(framework, h, es)])
    parts = []
    if (a := t.get('classdocs', {}).get(name)): parts.append(a)
    if g.__doc__: parts.append(g.__doc__)
    if (cls := _livecls(name)) is not None and (ps := objc.propertiesForClass(cls)):
        pts = t.get('proptypes', {}).get(name, {})
        parts.append('Properties:\n' + '\n'.join(_propline(p, pts) for p in ps))
    g.__doc__ = '\n\n'.join(parts)
    return g


def _clsframework(c):
    "The framework a class belongs to: its bundle's name for a live class, else the loaded table naming it"
    if isinstance(c, str):
        if (fw := first(mn for mn, t in _tables.items() if c in t.get('classes', {}))): return fw
        c = _livecls(c)
        if c is None: raise ValueError('class not in any loaded table; pass `framework=`')
    from Foundation import NSBundle
    return Path(str(NSBundle.bundleForClass_(c).bundlePath())).stem


def sdkgroups(
    framework:str, # Apple framework name (e.g. `'EventKit'`)
)->dict[str, SdkGroup]: # Single-entry mapping `{framework: root_group}` for `full_docs`
    "Return a whole framework as an attribute-chained tree of `SdkGroup` objects; pass to `full_docs` for one Markdown reference."
    t = sdktable(framework)
    root = SdkGroup(framework, [])
    for cname in sorted(t.get('classes', {})):
        sub = sdkclass(cname, framework=framework)
        root.subgroups[cname] = sub
        setattr(root, cname, sub)
    return {framework: root}


def _extracted():
    "Framework names with a table already loaded or cached on disk for the current SDK (search never extracts silently)"
    try: cached = {f.stem for f in (xdg_cache_home()/'fastcocoa'/'v4'/sdk_path().resolve().name).glob('*.json')}
    except Exception: cached = set()
    return set(_tables) | cached


class SdkHit:
    "One `sdksearch` result: displays as its full documentation; `.op`, `.entry`, and `.caller(obj)` are the live pieces"
    def __init__(self, framework, kind, op=None, line=None):
        self.framework, self.kind, self.op = framework, kind, op
        self.cls = op.entry['cls'] if op else None
        self.line = line or _opline(op, link=False)  # preview stays short; the URL is in the full display
    @property
    def entry(self): return self.op.entry if self.op else None
    def caller(self, o):
        "This hit's pending call bound to `o`, documented as this exact overload; for an init hit, the class itself (its call is the constructor)"
        if self.op.name == 'init': return o if isinstance(o, type) else type(o)
        from . import _Caller  # runtime import: surface loads during the package's own import
        return _Caller(o, self.op.name, pin=self.op)
    def __repr__(self):
        if self.op is None: return self.line
        return '\n'.join([self.line, *self.op.__doc__.split('\n')[1:]])  # the line already carries the doc's summary


class SdkHits(L):
    "Search results as numbered previews; index one (`hits[3]`) to display it in full"
    def __init__(self, items=None, *args, unsearched=None, **kwargs):
        super().__init__(items or [], *args, **kwargs)
        self.unsearched = unsearched or []

    def _new(self, items, *args, **kwargs):
        "L's documented subclass contract: every derived collection routes through `_new`, which sees only the items, so extra whole-collection state is copied across here"
        res = super()._new(items, *args, **kwargs)
        res.unsearched = self.unsearched
        return res

    def __repr__(self):
        res = '\n'.join(f'{i:3} {truncstr(o.line, 156)}' for i, o in enumerate(self))
        if self.unsearched: res += f"\n-- not searched (no extracted table): {', '.join(self.unsearched)}"
        return res or f"(no hits{'; not searched: ' + ', '.join(self.unsearched) if self.unsearched else ''})"


def _kindof(e, head): return 'protocol' if e.get('proto') else 'init' if head == 'init' else e['side']


def sdksearch(
    pattern:str, # Regular expression (smart-case, like `rg`) matched against names, labels, parameter types, and doc text
    frameworks=None, # Framework name(s) to search, extracting tables if needed; default searches every already-extracted framework
    kind:str=None, # Filter: `'im'`, `'cm'`, `'init'`, `'protocol'`, `'enum'`, or `'property'`
)->SdkHits: # Matching `SdkHit` records as numbered previews
    "Search extracted SDK tables across methods, inits, protocols, enums, and properties."
    fws = sorted(listify(frameworks) if frameworks else _extracted())
    flags = 0 if re.search(r'[A-Z]', pattern) else re.IGNORECASE  # smart-case, like rg
    pat = re.compile(pattern, flags)
    hits = []
    for fw in fws:
        t = sdktable(fw)
        if kind in (None, 'im', 'cm', 'init', 'protocol'):
            for cname, heads in t.get('classes', {}).items():
                for head, es in heads.items():
                    for e in es:
                        if kind is not None and _kindof(e, head) != kind: continue
                        blob = ' '.join([cname, head, *e['labels'], *filter(None, e['ptypes']), e.get('doc', '')])
                        if pat.search(blob): hits.append(SdkHit(fw, _kindof(e, head), op=first(sdkops(fw, head, [e]))))
        if kind in (None, 'enum'):
            for en, cs in t.get('enums', {}).items():
                for case, const in cs.items():
                    if pat.search(f'{en} {case} {const}'): hits.append(SdkHit(fw, 'enum', line=f'{en}.{case} = {const}'))
        if kind in (None, 'property'):
            for cname, ps in t.get('proptypes', {}).items():
                for pname, ptype in ps.items():
                    if pat.search(f'{cname} {pname} {ptype}'): hits.append(SdkHit(fw, 'property', line=f'{cname}.{pname} ({ptype}) [property]'))
    hits.sort(key=lambda h: h.line)
    return SdkHits(hits, unsearched=sorted(set(_STUBS) - set(fws)) if frameworks is None else [])
