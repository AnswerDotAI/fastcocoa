# fastcocoa

> Cocoa that reads like Swift: properties, kwarg selectors, and value bridging on top of pyobjc

pyobjc carries twenty years of irreplaceable metadata - C function signatures, `(value, error)` out-param tupling, block signatures - but Cocoa code written with it reads as ceremony: `f.setDateFormat_('yyyy')`, `str(e.title())`, `saveEvent_span_error_`. Swift's niceness over the same APIs is a finite list of mechanical transforms, and fastcocoa applies them to pyobjc classes in place, so this:

```python
ev = EKEvent(eventStore=s)
ev.title = title
ev.startDate = start
s.saveEvent(ev, span='thisEvent')
```

is real pyobjc underneath: the same objects, delegates, and framework coverage, with real Python `property` descriptors generated from the ObjC runtime's own declared-property metadata, keyword arguments assembled into selectors, trailing `error:` out-params raised as exceptions, and value types (NSString, NSDate, NSNumber) bridged to Python on read.

## Development

```bash
pip install -e .[dev]
```

## Versioning

Version lives in `fastcocoa/__init__.py` as `__version__`.
Bump it with:

```bash
ship-bump --part 2   # patch
ship-bump --part 1   # minor
ship-bump --part 0   # major
```

## Release

1) Ensure your GitHub issues are labeled (`bug`, `enhancement`, `breaking`).
2) Run:

```bash
ship-release
```
