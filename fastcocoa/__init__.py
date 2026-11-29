"""Cocoa that reads like Swift: properties, kwarg selectors, and value bridging on top of pyobjc.

`pyobjc` has twenty years of irreplaceable metadata (C function signatures, `(value, error)` out-param tupling, block signatures), but Cocoa code written with it reads as ceremony: `f.setDateFormat_('yyyy')`, `str(e.title())`, `saveEvent_span_error_`. Swift's niceness over the same APIs is a finite list of mechanical transforms, and `fastcocoa` applies them to `pyobjc` classes in place:

```python
from fastcocoa.eventkit import EKEvent, EKEventStore
s = EKEventStore()
ev = EKEvent(eventStore=s, title=title, startDate=start)
s.save(ev, span='thisEvent')
```

Everything is real `pyobjc` underneath: the same objects, delegates, and framework coverage.

## Setup: import through the stubs

Importing a class through a framework stub pythonifies it, and no other setup exists. Stubs exist for `foundation`, `appkit`, `eventkit`, `contacts`, `photos`, `avfoundation`, and `speech`; for anything else, `pythonify(cls, mod=Framework)` is the primitive they wrap. Named imports only: `import *` from a stub sweeps nothing.

## The bridge

- Declared properties are real Python descriptors, generated from the ObjC runtime's own metadata. `ev.title = t` writes, and reads convert: `NSString` to `str`, `NSDate` to `datetime`, `NSData` to `bytes`, `NSNumber` to `bool`/`int`/`float`, containers recursively, lists to `fastcore`'s `L`.
- Keyword arguments are assembled into selectors: `o.saveEvent(ev, span=x)` calls `saveEvent:span:error:`, and a trailing `error:` out-param raises instead of returning (`chk` does the same for raw calls). A string passed where an integer enum belongs resolves by unique constant suffix, so `span='thisEvent'` finds `EKSpanThisEvent`.
- Constructor kwargs reach class factories, `initWith...` initializers, and settable properties in one call: `EKEvent(eventStore=s, title=t, startDate=d)`.
- Indexed collections (`count`/`objectAtIndex:`) get `len`, indexing, lazy iteration, and an `L`-style `map`, so `first(PHAsset.fetchAssets(options=o))` and `.map(f)` both work.
- Every object returned through the bridge is swept (pythonified) on the way out, so private cluster subclasses and KVO-swizzled instances behave like their public ancestors.

## Swift names

Beyond the runtime's own metadata, `fastcocoa` reads Apple's Swift symbol graphs, so methods also answer to their curated Swift names, with the argument labels every Swift tutorial shows:

```python
s.save(ev, span='thisEvent', commit=True)   # saveEvent:span:commit:error:
f.string(from_=d)                           # stringFromDate: (a keyword label takes a trailing underscore)
await store.requestFullAccessToEvents()     # the importer's async variant, as an awaitable
EKSpan.thisEvent                            # enum cases as namespaces, importable from the stubs
```

Where Swift knows a parameter's class, an omitted one is built from leftover kwargs: `session.dataTask(URL=u)` constructs the `NSURLRequest` for `dataTask(with:)`. The ObjC spellings keep working, and remain the only spelling for selectors outside the public SDK surface. Extraction runs once per SDK version and needs the Xcode Command Line Tools; without a toolchain, `fastcocoa` warns once and the ObjC spellings still work.

## Browse and search the SDK

The same tables carry Apple's header docs, so the surface is discoverable without leaving Python:

- A pending call documents itself: `doc(s.save)`, `s.save?`, and `inspect.signature` show the real labels, parameter classes, per-parameter docs, and a developer.apple.com link, with overloads stacked in the docstring. `dir(o)` includes the Swift heads.
- `sdkclass('EKEventStore')` is one class as a markdown reference: methods and inits with signatures and abstracts, plus declared properties.
- `sdkgroups('EventKit')` is a whole framework as an attribute-chained tree, and `full_docs(sdkgroups('EventKit'))` renders it as one markdown document, sized for LLM context.
- `sdksearch(pattern, frameworks=None, kind=None)` searches methods, inits, enums, and properties across extracted frameworks, matching names, labels, param and property types, and doc text, so "which methods take a `PHFetchOptions`" is `sdksearch('PHFetchOptions')` and "delete a reminder" is `sdksearch('remove.*reminder')`. `kind=` filters `'im'`/`'cm'`/`'init'`/`'protocol'`/`'enum'`/`'property'`. Search never extracts a table silently; pass `frameworks=` to opt in.

The search flow, end to end:

```python
hits = sdksearch('capture.*screen|screen.*captur')
hits                  # numbered previews:  1 AVCaptureScreenInput.init(displayID): *Creates an ...*
hits[1]               # that hit in full: line, docs URL, typed params
c = hits[1].caller(AVCaptureScreenInput)  # the hit's call bound to a receiver: for an init hit the class itself, else a caller documented as that exact overload
c(displayID=CGMainDisplayID())            # construct it
```

## Helpers

`sortd('-creationDate,title')` builds `NSSortDescriptor` lists. `nsurl`/`nsdate`/`pydate`/`topy` convert values by hand where needed. `Sig` awaits a Cocoa callback from the event loop; `wait_cb` is its blocking twin for worker threads, with a `...` argument marking where the callback goes. `camera` is a running capture session as a context manager. `fastcocoa.swifttool` holds the symbol-graph extractor plus Swift build/sign/bundle helpers for making small signed apps. The escape hatch from all conversion is `pyobjc`'s own: `o.pyobjc_instanceMethods.title()` bypasses every descriptor."""
# - order: 1
# - title: Bridge and SDK Search
__version__ = "0.1.1"



import asyncio, sys, threading
from contextlib import contextmanager
from datetime import datetime

import objc
from fastcore.utils import *
from Foundation import NSArray, NSData, NSDate, NSDictionary, NSNumber, NSSortDescriptor, NSURL

from .sdk import _tables, enumns, sdktable, _swiftkey

__all__ = ['pythonify', 'modattr', 'chk', 'topy', 'sortd', 'nsurl', 'nsdate', 'pydate', 'Sig', 'wait_cb', 'camera', 'sdksearch', 'sdkclass', 'sdkgroups', 'full_docs']

_INTS = b'cCsSiIlLqQB'
objc.registerListType(L)  # so an `L` (which every bridged list return is) passes back into Cocoa as NSArray

"""## Framework stubs and pythonify"""

def pythonify(
    *classes, # Objective-C classes to patch in place
    mod=None, # Framework module (e.g. `EventKit`), for resolving string enum names in calls
): # The single class when one is passed, else the tuple of classes
    """Give Cocoa classes Swift-grade Python ergonomics, in place.

    Declared properties become converted Python descriptors, keyword calls like `o.saveEvent(ev, span=x)` assemble `saveEvent:span:error:` (raising on trailing error out-params), and `EKEvent(eventStore=s)` reaches class factories and settable properties. Ancestry properties are attached directly on each leaf class so they win pyobjc's selector cache, and classes reached through object properties are swept too. Idempotent; untouched pyobjc classes are unaffected.
    """
    if _skip is None: _init_skip()
    nso = objc.lookUpClass('NSObject')
    for cls in classes:
        if cls is nso: continue  # patching NSObject itself would change every ObjC object
        if cls in _mods: continue
        _mods[cls] = mod
        for k in reversed([k for k in cls.__mro__ if k is not nso and isinstance(k, type) and issubclass(k, nso)]):
            for p in objc.propertiesForClass(k):
                if p['name'] in _skip: continue
                setattr(cls, p['name'], _mkprop(p))
                if 'classname' in p and p['classname'] not in _VALS:
                    try: pythonify(objc.lookUpClass(p['classname']), mod=mod)
                    except objc.error: pass  # private classes are unreachable by name, and unneeded
        if cls.instancesRespondToSelector_('objectAtIndex:') and cls.instancesRespondToSelector_('count'):
            cls.__len__ = objc.python_method(lambda self: self.pyobjc_instanceMethods.count())
            cls.__getitem__ = objc.python_method(lambda self, i: topy(self.pyobjc_instanceMethods.objectAtIndex_(i)))
            cls.__iter__ = objc.python_method(lambda self: (self[i] for i in range(len(self))))
            if not cls.instancesRespondToSelector_('map') and not cls.instancesRespondToSelector_('map:'):
                cls.map = objc.python_method(lambda self, f, *args, **kw: L(self).map(f, *args, **kw))
        cls.__getattr__ = objc.python_method(_fc_getattr)
        type(cls).__call__ = _fc_call
        type(cls).__getattr__ = _fc_mgetattr
        type(cls).__dir__ = _fc_mdir
        cls.__dir__ = objc.python_method(_fc_dir)  # completion shows the Swift heads beside the ObjC spellings
    return classes[0] if len(classes) == 1 else classes


def modattr(
    mod, # Loaded pyobjc framework module
    n:str, # Class, enum type, or constant name to look up
): # Pythonified class, enum namespace, or raw framework attribute
    "Framework stub `__getattr__`: classes arrive pythonified, and Objective-C enum type names arrive as case namespaces."
    try: return enumns(mod, n)
    except AttributeError: pass
    v = getattr(mod, n)
    if isinstance(v, objc.objc_class): pythonify(v, mod=mod)
    return v


"""## Value conversion and errors

Swept properties and method return values convert Cocoa primitives (`NSString`, `NSDate`, `NSData`, `NSNumber`, containers) to Python equivalents automatically and raise on trailing `error:` out-parameters. Call these functions when converting values explicitly or unpacking raw `pyobjc` results.
"""

def chk(
    res:tuple, # Cocoa `(value, error)` or `(ok, error)` out-param pair
): # Unpacked value when no error occurred
    "Unpack a Cocoa `(value, error)` or `(ok, error)` out-param pair, raising `RuntimeError` on failure."
    v, err = res
    if err is not None or v is False: raise RuntimeError(str(err) if err is not None else 'call failed')
    return v


def topy(
    o, # Cocoa or Python value to convert
): # Equivalent Python value (`str`, `datetime`, `bytes`, `bool`/`int`/`float`, `dict`, `L`), or pythonified Cocoa object
    "Convert a Cocoa value to its Python equivalent recursively; other Cocoa objects pass through with their live class swept."
    if isinstance(o, str): return str(o)
    if isinstance(o, NSDate): return pydate(o)
    if isinstance(o, NSData): return bytes(o)
    if isinstance(o, NSNumber):
        if o.objCType() in (b'c', b'B'): return bool(o)
        return int(o) if float(o) == int(o) else float(o)
    if isinstance(o, NSDictionary): return {topy(k): topy(v) for k,v in o.items()}
    if isinstance(o, (NSArray, list)): return L(topy(v) for v in o)  # a stored Python list round-trips as itself, not NSArray
    return _sweep(o)


def sortd(
    spec:str # Comma-separated keys, each optionally prefixed `-` for descending, e.g. `'-creationDate'`
)->list: # List of `NSSortDescriptor` objects
    "An `NSSortDescriptor` list from a compact spec, for the many Cocoa APIs that take one"
    return [NSSortDescriptor.sortDescriptorWithKey_ascending_(k.lstrip('-'), not k.startswith('-')) for k in spec.split(',')]


def nsurl(
    path:str|Path, # Local filesystem path (expands `~`)
): # File `NSURL`
    "Convert a filesystem path to a file `NSURL`."
    return NSURL.fileURLWithPath_(str(Path(path).expanduser()))


def nsdate(
    dt:datetime, # Python `datetime` to convert
): # Equivalent `NSDate`
    "Convert a Python `datetime` to an `NSDate`."
    return NSDate.dateWithTimeIntervalSince1970_(dt.timestamp())


def pydate(
    d, # `NSDate` instance, or `None`
)->datetime|None: # Equivalent local `datetime`, or `None`
    """Convert an `NSDate` to a Python `datetime`.

    ```{python}
    from datetime import datetime
    dt = datetime(2025, 1, 2, 3, 4, 5)
    assert pydate(nsdate(dt)) == dt
    assert len(sortd('-creationDate,title')) == 2
    ```
    """
    return datetime.fromtimestamp(d.timeIntervalSince1970()) if d is not None else None




def _sweep(o):
    "Pythonify the live class of a pass-through Cocoa object, so private subclasses work like their public ancestors"
    if isinstance(o, objc.objc_object): pythonify(type(o), mod=_findmod(type(o)))
    return o


_mods, _skip, _heads, _dirs = {}, None, {}, {}


def _enum(mod, s):
    "The unique constant in `mod` whose name ends with `s` capitalized, so `'thisEvent'` finds `EKSpanThisEvent`"
    if mod is None: raise ValueError(f'cannot resolve {s!r}: pass `mod=` to `pythonify` for enum name lookup')
    names = _dirs.setdefault(mod.__name__, dir(mod))
    suf = s[0].upper()+s[1:]
    cands = [n for n in names if n.endswith(suf)]
    if len(cands) != 1: raise ValueError(f'{s!r} matches {cands or "no constants"} in {mod.__name__}')
    return getattr(mod, cands[0])


def _findmod(cls):
    "The framework module for `cls`: a pythonified ancestor's, else the loaded table whose classes its runtime ancestry hits"
    if (m := first(m for c in cls.__mro__ if (m := _mods.get(c)) is not None)) is not None: return m
    names = {c.__name__ for c in cls.__mro__}
    mn = first(mn for mn, t in _tables.items() if names & t.get('classes', {}).keys())
    return sys.modules.get(mn) if mn else None


def _table(klass):
    "The distilled Swift-name table for `klass`'s framework, or empty when the class was never stubbed with one"
    mod = _findmod(klass)
    return sdktable(mod.__name__) if mod is not None else {}


def _entries(klass, head, side=None):
    "Swift-name entries for `head` on `klass`: nearest ancestor's row, else any row whose selector the class answers (facade classes like NSURLSessionDownloadTask aren't in the runtime ancestry)"
    cs = _table(klass).get('classes', {})
    for k in klass.__mro__:
        if (es := cs.get(k.__name__, {}).get(head)): return [e for e in es if side is None or e['side'] == side]
    return [e for e in _headindex(klass).get(head, []) if (side is None or e['side'] == side) and _responds(klass, e)]


_headidx = {}


def _headindex(klass):
    "Framework-wide `head -> entries` index for `klass`'s table"
    mod = _findmod(klass)
    if mod is None: return {}
    if mod.__name__ not in _headidx:
        idx = {}
        for hs in _table(klass).get('classes', {}).values():
            for h, es in hs.items(): idx.setdefault(h, []).extend(es)
        _headidx[mod.__name__] = idx
    return _headidx[mod.__name__]


def _responds(klass, e):
    "Does `klass` actually answer entry `e`'s selector, on the right side?"
    if e['side'] == 'im': return klass.instancesRespondToSelector_(e['sel'])
    return getattr(klass.pyobjc_classMethods, e['sel'].replace(':', '_'), None) is not None


_healed = set()


def _healmeta(klass, e):
    "pyobjc scopes selector metadata by class, so a private tree detached from its facade (download tasks) misses block signatures: copy the facade's Apple-curated metadata onto the runtime class"
    key = (klass.__name__, e['sel'])
    if key in _healed: return
    _healed.add(key)
    try: pub = objc.lookUpClass(e['cls'])
    except objc.error: return
    m = getattr(pub.pyobjc_instanceMethods, e['sel'].replace(':', '_'), None)
    if m is None: return
    md = m.__metadata__()
    args = {i: a for i, a in enumerate(md['arguments']) if isinstance(a, dict) and 'callable' in a}
    if args: objc.registerMetaDataForSelector(klass.__name__.encode(), e['sel'].encode(), dict(arguments=args))


def _swiftmatch(klass, head, args, kwargs, side=None):
    "The Swift-name entry matching this call shape, with values ordered per its labels; an omitted labeled param may be fused from leftover kwargs"
    ks = {_swiftkey(k): v for k, v in kwargs.items()}
    for e in _entries(klass, head, side):
        labs = e['labels']
        if len(args) > len(labs) or any(l != '_' for l in labs[:len(args)]): continue
        rem = labs[len(args):]
        if [k for k in ks if k in rem] != [l for l in rem if l in ks]: continue  # label order is Swift's
        extra = {k: v for k, v in ks.items() if k not in rem}
        gaps = [l for l in rem if l not in ks]
        if not gaps and not extra: return e, [*args, *(ks[l] for l in rem)]
        if len(gaps) == 1 and gaps[0] != '_' and extra and (o := _fuse(e, len(args) + rem.index(gaps[0]), extra)) is not None:
            return e, [*args, *(o if l == gaps[0] else ks[l] for l in rem)]
    return None, None


def _fuse(e, i, extra):
    "Construct entry `e`'s param `i` from leftover kwargs, when its class exists and they are all settable properties of it"
    if (tn := e['ptypes'][i]) is None: return None
    try: cls = objc.lookUpClass(tn)
    except objc.error: return None
    pythonify(cls, mod=_findmod(cls))
    if not all(_settable(cls, k) for k in extra): return None
    return cls(**extra)


def _enumvals(m, vals, klass):
    "String args destined for integer-typed slots resolved to enum constants, via `m`'s metadata"
    md = m.__metadata__()['arguments']
    return [_enum(_findmod(klass), v) if isinstance(v, str) and md[i+2]['type'][:1] in _INTS else v for i, v in enumerate(vals)]


def _acall(m, vals, throws):
    "An awaitable for an importer-generated async twin: call `m` with a completion callback, resolve with its converted args"
    async def go():
        loop = asyncio.get_running_loop()
        fut = loop.create_future()
        def cb(*a): loop.call_soon_threadsafe(_finish, fut, a, throws)
        m(*vals, cb)
        return await fut
    return go()


def _finish(fut, a, throws):
    if fut.cancelled(): return
    a = list(a)
    if throws and a:
        err = a.pop()
        if err is not None: return fut.set_exception(RuntimeError(str(err)))
    a = [topy(o) for o in a]
    fut.set_result(a[0] if len(a) == 1 else tuple(a) if a else None)


def _swiftinit(cls, kwargs):
    "An instance from the Swift `init(...)` table row matching `kwargs`: a class factory or `initWith...` selector"
    e, vals = _swiftmatch(cls, 'init', (), kwargs)
    if e is None: return None
    attr = e['sel'].replace(':', '_')
    m = getattr(cls.pyobjc_classMethods, attr, None) if e['side'] == 'cm' else getattr(cls.alloc(), attr, None)
    if m is None: return None
    vals = _enumvals(m, vals, cls)
    return chk(m(*vals, None)) if e.get('throws') and e['sel'].endswith('error:') else m(*vals)




def _with_join(name, ks): return f"{name}With{ks[0][0].upper()}{ks[0][1:]}_" + ''.join(f'{k}_' for k in ks[1:])


class _Caller:
    # A pending kwarg-selector call from `pythonify`'s `__getattr__`: `o.saveEvent(ev, span=x)` shapes.
    # The class comment lives here because `__doc__` below is the instance's own documentation.
    def __init__(self, o, name, pin=None): self.o, self.name, self.pin = o, name, pin  # `pin`: an `SdkOp` fixing which overload documents this caller (dispatch is unaffected)
    def __repr__(self): return f'<fastcocoa caller {self.name!r} of {self.o!r}>'

    def _ops(self):
        "Table records for this head, as documented `SdkOp`s (empty when the head has no Swift-name rows)"
        isc = isinstance(self.o, objc.objc_class)
        klass = self.o if isc else type(self.o)
        es = _entries(klass, self.name, 'cm' if isc else 'im')
        mod = _findmod(klass)
        return sdkops(mod.__name__, self.name, es) if es and mod is not None else []

    @property
    def __signature__(self):
        if self.pin is not None: return self.pin.__signature__
        ops = self._ops()
        if not ops: raise AttributeError('__signature__')  # inspect falls back to the generic shape
        return ops[0].__signature__

    @property
    def __doc__(self):
        ops = [self.pin] if self.pin is not None else self._ops()
        return ops[0].__doc__ if ops else None
    def __call__(self, *args, **kwargs):
        isc = isinstance(self.o, objc.objc_class)
        klass = self.o if isc else type(self.o)
        ms = self.o.pyobjc_classMethods if isc else self.o.pyobjc_instanceMethods
        e, vals = _swiftmatch(klass, self.name, args, kwargs, 'cm' if isc else 'im')
        if e is not None:
            if not isc and e['cls'] not in {c.__name__ for c in klass.__mro__}: _healmeta(klass, e)
        if e is not None and (m := getattr(ms, e['sel'].replace(':', '_'), None)) is not None:
            vals = _enumvals(m, vals, klass)
            if e.get('async'): return _acall(m, vals, e.get('throws'))
            return topy(chk(m(*vals, None)) if e.get('throws') and e['sel'].endswith('error:') else m(*vals))
        ks = list(kwargs)
        if len(args) == 1: cands = ['_'.join([self.name, *ks]) + '_']
        elif not args and ks: cands = [_with_join(self.name, ks)]  # no positional: the head absorbs the first label
        else: raise TypeError(f'{self.name}: pass at most one positional argument; label the rest')
        m, autoerr = None, False
        for c in cands:
            if (m := getattr(ms, c, None)) is not None: break
            if (m := getattr(ms, c+'error_', None)) is not None:
                autoerr = True
                break
        if m is None: raise AttributeError(f"{klass.__name__} has no selector like {' or '.join(cands)}")
        vals = _enumvals(m, [*args, *kwargs.values()], klass)
        res = chk(m(*vals, None)) if autoerr else m(*vals)
        return topy(res)


def _headset(klass, classside=False):
    "The selector-family heads `klass` answers on one side: dir-derived head shapes plus the table's Swift names"
    key = (klass, classside)
    if key not in _heads:
        sels = dir(klass.pyobjc_classMethods) if classside else objc.objc_class.__dir__(klass)  # the raw dir: our metaclass `__dir__` calls back in here
        hs = {s.split('With')[0].split('_')[0] for s in sels} | {s.split('_')[0] for s in sels}
        cs, side = _table(klass).get('classes', {}), 'cm' if classside else 'im'
        for k in klass.__mro__: hs |= {h for h, es in cs.get(k.__name__, {}).items() if any(e['side'] == side for e in es)}
        for h, es in _headindex(klass).items():
            if h not in hs and any(e['side'] == side and _responds(klass, e) for e in es): hs.add(h)
        _heads[key] = hs
    return _heads[key]


def _head_ok(klass, name, classside=False): return name in _headset(klass, classside)


def _fc_dir(self): return [*objc.objc_object.__dir__(self), *_headset(type(self))]


def _fc_mdir(cls): return [*objc.objc_class.__dir__(cls), *_headset(cls), *_headset(cls, True)]


def _fc_getattr(self, name):
    if name.startswith('_'): raise AttributeError(name)
    if not _head_ok(type(self), name): raise AttributeError(f'{type(self).__name__} has no property or selector family {name!r}')
    return _Caller(self, name)


def _fc_mgetattr(cls, name):
    if name.startswith('_') or name.startswith('pyobjc'): raise AttributeError(name)
    if not _head_ok(cls, name, classside=True): raise AttributeError(f'{cls.__name__} has no property or selector family {name!r}')
    return _Caller(cls, name)


def _fc_call(cls, *args, **kwargs):
    """Metaclass `__call__`: pyobjc's init handling first; then the longest leading kwarg run that names a class factory or `initWith...` (with or without a trailing `error:`), with every remaining kwarg assigned as a settable property - so `EKEvent(eventStore=s, title=t)` constructs and configures in one call"""
    try: return _sweep(objc.objc_class.__call__(cls, *args, **kwargs))
    except TypeError:
        if kwargs and not args:
            if (o := _swiftinit(cls, kwargs)) is not None: return _sweep(o)
            base = re.sub(r'^[A-Z]+(?=[A-Z])', '', cls.__name__)
            ks = list(kwargs)
            for n in range(len(ks), 0, -1):
                lead, rest = ks[:n], ks[n:]
                if not all(_settable(cls, k) for k in rest): continue
                if (o := _construct(cls, base, lead, [kwargs[k] for k in lead])) is None: continue
                _sweep(o)  # rest-property setters need the live class swept (cluster instances are private subclasses)
                for k in rest: setattr(o, k, kwargs[k])
                return o
            if all(_settable(cls, k) for k in ks):
                o = _sweep(objc.objc_class.__call__(cls))
                for k,v in kwargs.items(): setattr(o, k, v)
                return o
        raise


def _construct(cls, base, ks, vals):
    "An instance from a class factory or `initWith...` named by kwarg run `ks`, or None when neither exists"
    for head in (base[0].lower()+base[1:], base):
        if (m := getattr(cls.pyobjc_classMethods, _with_join(head, ks), None)) is not None: return m(*vals)
    init = _with_join('init', ks)
    if cls.instancesRespondToSelector_(init.replace('_', ':')): return getattr(cls.alloc(), init)(*vals)
    if cls.instancesRespondToSelector_(init.replace('_', ':') + 'error:'): return chk(getattr(cls.alloc(), init + 'error_')(*vals, None))
    return None


def _settable(cls, k):
    p = _mroprop(cls, k)
    return isinstance(p, property) and p.fset is not None


def _mroprop(cls, name): return first(p for k in cls.__mro__ if (p := k.__dict__.get(name)) is not None)


def _mkprop(p):
    g = p.get('getter', p['name'].encode()).decode()
    def fget(self): return topy(getattr(self.pyobjc_instanceMethods, g)())
    if p.get('readonly'): return property(fget)
    s = p.get('setter', f"set{p['name'][0].upper()}{p['name'][1:]}:".encode()).decode().replace(':', '_')
    def fset(self, v): getattr(self.pyobjc_instanceMethods, s)(v)
    return property(fget, fset)


_VALS = {'NSString', 'NSArray', 'NSDictionary', 'NSDate', 'NSData', 'NSNumber'}




def _init_skip():
    global _skip
    _skip = {p['name'] for p in objc.propertiesForClass(objc.lookUpClass('NSObject'))}


"""## Callbacks and camera capture

Use `Sig` to bridge a Cocoa completion block into `asyncio`, `wait_cb()` for the blocking equivalent on a worker thread, and `camera()` for a running capture session on the default camera.
"""

class Sig:
    "Await a Cocoa callback from the loop: pass `sig.set` (any thread or queue) and `await sig.wait(secs)`"
    def __init__(self): self.loop, self.evt = asyncio.get_running_loop(), asyncio.Event()
    def set(self):
        "Signal waiting coroutines from any thread or dispatch queue."
        self.loop.call_soon_threadsafe(self.evt.set)
    async def wait(self,
        secs:float # Seconds before TimeoutError
    ): await asyncio.wait_for(self.evt.wait(), secs)


def wait_cb(
    f, # Called as `f(*args, **kwargs)` with each `...` replaced by the completion callback
    *args, # Positional args for `f`; `...` marks the callback slot
    secs:float=10, # Seconds before TimeoutError
    **kwargs # Keyword args for `f`; `...` marks the callback slot
)->list: # Callback arguments converted through `topy`
    "Blocking twin of `Sig` for worker-thread bodies: call `f`, return the callback's args as Python values"
    got, evt = [], threading.Event()
    def cb(*a):
        got.extend(a)
        evt.set()
    if not any(v is ... for v in (*args, *kwargs.values())): raise ValueError('mark the callback slot with `...`')
    f(*(cb if v is ... else v for v in args), **{k: cb if v is ... else v for k,v in kwargs.items()})
    if not evt.wait(secs): raise TimeoutError('Cocoa callback did not arrive')
    return topy(got)


@contextmanager
def camera():
    "A running capture session on the default camera, yielding its photo output"
    from AVFoundation import AVCaptureDevice, AVCaptureDeviceInput, AVCapturePhotoOutput, AVCaptureSession, AVMediaTypeVideo
    dev = AVCaptureDevice.defaultDeviceWithMediaType_(AVMediaTypeVideo)
    if dev is None: raise RuntimeError('no camera')
    sess = AVCaptureSession.alloc().init()
    sess.addInput_(chk(AVCaptureDeviceInput.deviceInputWithDevice_error_(dev, None)))
    outp = AVCapturePhotoOutput.alloc().init()
    sess.addOutput_(outp)
    sess.startRunning()
    try: yield _sweep(outp)  # the session KVO-swizzles the output, so only the live type carries the ergonomics
    finally: sess.stopRunning()


"""## Browsing and searching the SDK

`fastcocoa` distills Apple's Swift symbol graphs and header comments into searchable Python tables. Search never triggers extraction silently; pass `frameworks=` to opt in.
"""

from .surface import sdksearch, sdkclass, sdkgroups, full_docs, sdkops
