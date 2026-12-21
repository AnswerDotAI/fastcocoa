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

import asyncio, sys, threading
from functools import cache
from contextlib import contextmanager
from datetime import datetime

import objc
from fastcore.utils import *
from Foundation import NSObject, NSArray, NSData, NSDate, NSDictionary, NSNumber, NSSortDescriptor, NSURL

from .sdk import _tables, enumns, sdktable, _swiftkey, _methods

__all__ = ['pythonify', 'modattr', 'chk', 'topy', 'sortd', 'nsurl', 'nsdate', 'pydate', 'Sig', 'wait_cb', 'camera']

_INTS = b'cCsSiIlLqQB'
objc.registerListType(L)  # so an `L` (which every bridged list return is) passes back into Cocoa as NSArray

"""## Framework stubs and pythonify"""

def _install_properties(cls, mod):
    for base in reversed(cls.__mro__):
        if base is NSObject or not issubclass(base, NSObject): continue
        for p in objc.propertiesForClass(base):
            if p['name'] in _skip: continue
            setattr(cls, p['name'], _mkprop(p))
            name = p.get('classname')
            if not name or name in _VALS: continue
            try: pythonify(objc.lookUpClass(name), mod=mod)
            except objc.error: pass  # Private classes need not be reachable by name.


def _install_sequence(cls):
    cls.__len__ = objc.python_method(lambda self: self.pyobjc_instanceMethods.count())
    cls.__getitem__ = objc.python_method(lambda self, i: topy(self.pyobjc_instanceMethods.objectAtIndex_(i)))
    cls.__iter__ = objc.python_method(lambda self: (self[i] for i in range(len(self))))
    if not any(cls.instancesRespondToSelector_(s) for s in ('map','map:')):
        cls.map = objc.python_method(lambda self, f, *args, **kw: L(self).map(f, *args, **kw))


def pythonify(
    *classes, # Objective-C classes to patch in place
    mod=None, # Framework module (e.g. `EventKit`), for resolving string enum names in calls
): # The single class when one is passed, else the tuple of classes
    """Give Cocoa classes Swift-grade Python ergonomics, in place.

    Declared properties become converted Python descriptors, keyword calls like `o.saveEvent(ev, span=x)` assemble `saveEvent:span:error:` (raising on trailing error out-params), and `EKEvent(eventStore=s)` reaches class factories and settable properties. Ancestry properties are attached directly on each leaf class so they win pyobjc's selector cache, and classes reached through object properties are swept too. Idempotent; untouched pyobjc classes are unaffected.
    """
    for cls in classes:
        if cls is NSObject or cls in _mods: continue
        _mods[cls] = mod
        _install_properties(cls, mod)
        if cls.instancesRespondToSelector_('objectAtIndex:') and cls.instancesRespondToSelector_('count'):
            _install_sequence(cls)
        cls.__getattr__ = objc.python_method(_fc_getattr)
        type(cls).__call__ = _fc_call
        type(cls).__getattr__ = _fc_mgetattr
        type(cls).__dir__ = _fc_mdir
        cls.__dir__ = objc.python_method(_fc_dir)  # completion shows the Swift heads beside the ObjC spellings
    return classes[0] if len(classes) == 1 else classes


def modattr(mod, n: str):
    "Framework stub `__getattr__`: classes arrive pythonified, and Objective-C enum type names arrive as case namespaces."
    try: return enumns(mod, n)
    except AttributeError: pass
    v = getattr(mod, n)
    if isinstance(v, objc.objc_class): pythonify(v, mod=mod)
    return v


"""## Value conversion and errors

Swept properties and method return values convert Cocoa primitives (`NSString`, `NSDate`, `NSData`, `NSNumber`, containers) to Python equivalents automatically and raise on trailing `error:` out-parameters. Call these functions when converting values explicitly or unpacking raw `pyobjc` results.
"""

def chk(res: tuple):
    "Unpack a Cocoa `(value, error)` or `(ok, error)` out-param pair, raising `RuntimeError` on failure."
    v, err = res
    if err is not None or v is False: raise RuntimeError(str(err) if err is not None else 'call failed')
    return v


def topy(o):
    "Convert a Cocoa value to its Python equivalent recursively (`str`, `datetime`, `bytes`, `bool`/`int`/`float`, `dict`, `L`); other Cocoa objects pass through with their live class swept."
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


def nsurl(path: str | Path):
    "Convert a filesystem path (expanding `~`) to a file `NSURL`."
    return NSURL.fileURLWithPath_(str(Path(path).expanduser()))


def nsdate(dt: datetime):
    "Convert a Python `datetime` to an `NSDate`."
    return NSDate.dateWithTimeIntervalSince1970_(dt.timestamp())


def pydate(d) -> datetime | None:
    """Convert an `NSDate` (or `None`) to a local Python `datetime`.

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
    if isinstance(o, objc.objc_object) and type(o) not in _mods: pythonify(type(o), mod=_findmod(type(o)))
    return o


_mods, _dirs = {}, {}
_skip = {p['name'] for p in objc.propertiesForClass(NSObject)}


def _enum(mod, s):
    "The unique constant in `mod` whose name ends with `s` capitalized, so `'thisEvent'` finds `EKSpanThisEvent`"
    if mod is None: raise ValueError(f'cannot resolve {s!r}: pass `mod=` to `pythonify` for enum name lookup')
    if mod.__name__ not in _dirs: _dirs[mod.__name__] = dir(mod)
    names = _dirs[mod.__name__]
    suf = s[0].upper()+s[1:]
    cands = [n for n in names if n.endswith(suf)]
    if len(cands) != 1: raise ValueError(f'{s!r} matches {cands or "no constants"} in {mod.__name__}')
    return getattr(mod, cands[0])


def _findmod(cls):
    "The framework module for `cls`: a pythonified ancestor's, else the loaded table whose classes its runtime ancestry hits"
    for base in cls.__mro__:
        if (mod := _mods.get(base)) is not None: return mod
    names = {c.__name__ for c in cls.__mro__}
    mn = first(mn for mn, t in _tables.items() if names & t.get('classes', {}).keys())
    return sys.modules.get(mn) if mn else None


@cache
def _headindex(name):
    idx = {}
    for head,e in _methods(sdktable(name)): idx.setdefault(head, []).append(e)
    return idx


class _Selectors:
    "Resolve the live receiver's framework once per lookup, including private classes without a public superclass."
    def __init__(self, cls, side):
        self.cls, self.side, self.mod = cls, side, _findmod(cls)
        self.names = [c.__name__ for c in self.cls.__mro__]
        self.classes = sdktable(self.mod.__name__).get('classes', {}) if self.mod else {}

    def entries(self, head):
        for name in self.names:
            if es := self.classes.get(name, {}).get(head): return [e for e in es if not self.side or e['side']==self.side]
        if not self.classes: return []
        es = _headindex(self.mod.__name__).get(head, ())
        return [e for e in es if (not self.side or e['side']==self.side) and _responds(self.cls, e)]

    def heads(self):
        if not self.classes: return set()
        hs = {head for n in self.names for head,es in self.classes.get(n, {}).items() if any(e['side']==self.side for e in es)}
        for head,es in _headindex(self.mod.__name__).items():
            if head not in hs and any(e['side']==self.side and _responds(self.cls, e) for e in es): hs.add(head)
        return hs

    def match(self, head, args, kwargs):
        "The Swift-name entry matching this call shape, with values ordered per its labels; an omitted labeled param may be fused from leftover kwargs"
        ks = {_swiftkey(k): v for k, v in kwargs.items()}
        for e in self.entries(head):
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

    def invoke(self, e, method, values):
        vals = _enumvals(method, values, self.mod)
        if e.get('async'): return _acall(method, vals, e.get('throws'))
        if e.get('throws') and e['sel'].endswith('error:'): return chk(method(*vals, None))
        return method(*vals)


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


def _fuse(e, i, extra):
    "Construct entry `e`'s param `i` from leftover kwargs, when its class exists and they are all settable properties of it"
    if (tn := e['ptypes'][i]) is None: return None
    try: cls = objc.lookUpClass(tn)
    except objc.error: return None
    pythonify(cls, mod=_findmod(cls))
    if not all(_settable(cls, k) for k in extra): return None
    return cls(**extra)


def _enumvals(m, vals, mod):
    "String args destined for integer-typed slots resolved to enum constants, via `m`'s metadata"
    md = m.__metadata__()['arguments']
    return [_enum(mod, v) if isinstance(v, str) and md[i+2]['type'][:1] in _INTS else v for i, v in enumerate(vals)]


async def _acall(m, vals, throws):
    "An awaitable for an importer-generated async twin: call `m` with a completion callback, resolve with its converted args"
    loop = asyncio.get_running_loop()
    fut = loop.create_future()
    def cb(*a): loop.call_soon_threadsafe(_finish, fut, a, throws)
    m(*vals, cb)
    return await fut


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
    lookup = _Selectors(cls, None)
    e,vals = lookup.match('init', (), kwargs)
    if e is None: return None
    ms = cls.pyobjc_classMethods if e['side']=='cm' else cls.alloc()
    m = getattr(ms, e['sel'].replace(':', '_'), None)
    if m is not None: return lookup.invoke(e, m, vals)


def _with_join(name, ks): return f"{name}With{ks[0][0].upper()}{ks[0][1:]}_" + ''.join(f'{k}_' for k in ks[1:])


class _Caller:
    # A pending kwarg-selector call from `pythonify`'s `__getattr__`: `o.saveEvent(ev, span=x)` shapes.
    # The class comment lives here because `__doc__` below is the instance's own documentation.
    def __init__(self, o, name, pin=None): self.o, self.name, self.pin = o, name, pin  # `pin`: an `SdkOp` fixing which overload documents this caller (dispatch is unaffected)
    def __repr__(self): return f'<fastcocoa caller {self.name!r} of {self.o!r}>'

    def _selectors(self):
        return _Selectors(self.o, 'cm') if isinstance(self.o, objc.objc_class) else _Selectors(type(self.o), 'im')

    def _docs(self):
        if self.pin is not None: return self.pin
        lookup = self._selectors()
        rows = lookup.entries(self.name)
        if rows: return sdkops(lookup.mod.__name__, self.name, rows)[0]

    @property
    def __signature__(self):
        if op := self._docs(): return op.__signature__
        raise AttributeError('__signature__')  # inspect falls back to the generic shape

    @property
    def __doc__(self):
        if op := self._docs(): return op.__doc__

    def __call__(self, *args, **kwargs):
        lookup = self._selectors()
        ms = self.o.pyobjc_classMethods if lookup.side=='cm' else self.o.pyobjc_instanceMethods
        e,vals = lookup.match(self.name, args, kwargs)
        if e is not None:
            if lookup.side=='im' and e['cls'] not in lookup.names: _healmeta(lookup.cls, e)
            if (m := getattr(ms, e['sel'].replace(':', '_'), None)) is not None:
                return topy(lookup.invoke(e, m, vals))
        ks = list(kwargs)
        if len(args)==1: sel = '_'.join([self.name, *ks]) + '_'
        elif not args and ks: sel = _with_join(self.name, ks)
        else: raise TypeError(f'{self.name}: pass at most one positional argument; label the rest')
        m = getattr(ms, sel, None)
        autoerr = m is None
        if autoerr: m = getattr(ms, sel+'error_', None)
        if m is None: raise AttributeError(f"{lookup.cls.__name__} has no selector like {sel}")
        vals = _enumvals(m, [*args, *kwargs.values()], lookup.mod)
        return topy(chk(m(*vals, None)) if autoerr else m(*vals))


@cache
def _headset(klass, side):
    "Raw pyobjc names plus Swift selector heads, for tab completion and call validation."
    sels = dir(klass.pyobjc_classMethods) if side=="cm" else objc.objc_class.__dir__(klass)
    names = {s.partition('_')[0] for s in sels}
    return names | {s.partition('With')[0] for s in names} | _Selectors(klass, side).heads()


def _fc_dir(self): return [*objc.objc_object.__dir__(self), *_headset(type(self), 'im')]


def _fc_mdir(cls): return [*objc.objc_class.__dir__(cls), *_headset(cls, 'im'), *_headset(cls, 'cm')]


def _fc_getattr(self, name):
    if name.startswith('_'): raise AttributeError(name)
    if name not in _headset(type(self), 'im'): raise AttributeError(f'{type(self).__name__} has no property or selector family {name!r}')
    return _Caller(self, name)


def _fc_mgetattr(cls, name):
    if name.startswith('_') or name.startswith('pyobjc'): raise AttributeError(name)
    if name not in _headset(cls, 'cm'): raise AttributeError(f'{cls.__name__} has no property or selector family {name!r}')
    return _Caller(cls, name)


def _fc_call(cls, *args, **kwargs):
    """Metaclass `__call__`: pyobjc's init handling first; then the longest leading kwarg run that names a class factory or `initWith...` (with or without a trailing `error:`), with every remaining kwarg assigned as a settable property - so `EKEvent(eventStore=s, title=t)` constructs and configures in one call"""
    try: return _sweep(objc.objc_class.__call__(cls, *args, **kwargs))
    except TypeError:
        if args or not kwargs: raise
        if (o := _swiftinit(cls, kwargs)) is not None: return _sweep(o)
        base = re.sub(r'^[A-Z]+(?=[A-Z])', '', cls.__name__)
        ks = list(kwargs)
        for n in range(len(ks), -1, -1):
            lead,rest = ks[:n],ks[n:]
            if not all(_settable(cls, k) for k in rest): continue
            o = _construct(cls, base, lead, [kwargs[k] for k in lead]) if n else objc.objc_class.__call__(cls)
            if o is None: continue
            _sweep(o)  # class clusters put the property setters on the live leaf
            for k in rest: setattr(o, k, kwargs[k])
            return o
        raise


def _construct(cls, base, ks, vals):
    "An instance from a class factory or `initWith...` named by kwarg run `ks`, or None when neither exists"
    for head in (base[0].lower()+base[1:], base):
        if (m := getattr(cls.pyobjc_classMethods, _with_join(head, ks), None)) is not None: return m(*vals)
    init = _with_join('init', ks)
    sel = init.replace('_', ':')
    if cls.instancesRespondToSelector_(sel): return getattr(cls.alloc(), init)(*vals)
    if cls.instancesRespondToSelector_(sel + 'error:'): return chk(getattr(cls.alloc(), init + 'error_')(*vals, None))


def _settable(cls, name):
    prop = first(p for base in cls.__mro__ if (p := base.__dict__.get(name)) is not None)
    return isinstance(prop, property) and prop.fset is not None


def _mkprop(p):
    g = p.get('getter', p['name'].encode()).decode()
    def fget(self): return topy(getattr(self.pyobjc_instanceMethods, g)())
    if p.get('readonly'): return property(fget)
    s = p.get('setter', f"set{p['name'][0].upper()}{p['name'][1:]}:".encode()).decode().replace(':', '_')
    def fset(self, v): getattr(self.pyobjc_instanceMethods, s)(v)
    return property(fget, fset)


_VALS = {'NSString', 'NSArray', 'NSDictionary', 'NSDate', 'NSData', 'NSNumber'}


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

from . import surface
from .surface import *
__all__ += surface.__all__
