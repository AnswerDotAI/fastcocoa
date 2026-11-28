---
title: Bridge and SDK Search
description: Pythonify pyobjc classes, convert Cocoa values, await callbacks, and search Apple SDK tables
order: 1
module: fastcocoa
---

`fastcocoa` patches `pyobjc` classes in place so Cocoa properties, keyword selectors, Swift method names, and value conversions work without boilerplate.

## Framework stubs and pythonify

Import classes through a framework stub (`fastcocoa.foundation`, `fastcocoa.appkit`, `fastcocoa.eventkit`, `fastcocoa.contacts`, `fastcocoa.photos`, `fastcocoa.avfoundation`, or `fastcocoa.speech`) to pythonify them on import. Use named imports only (`import *` sweeps nothing). For any other Cocoa framework, call `pythonify()` directly.

```python
from fastcocoa.eventkit import EKEvent, EKEventStore, EKSpan

store = EKEventStore()
ev = EKEvent(eventStore=store, title='Standup', startDate=start)
store.save(ev, span=EKSpan.thisEvent)
```

{{< doc pythonify >}}

{{< doc modattr >}}

## Value conversion and errors

Swept properties and method return values convert Cocoa primitives (`NSString`, `NSDate`, `NSData`, `NSNumber`, containers) to Python equivalents automatically and raise on trailing `error:` out-parameters. Call these functions when converting values explicitly or unpacking raw `pyobjc` results.

{{< doc chk >}}

{{< doc topy >}}

{{< doc sortd >}}

{{< doc nsurl >}}

{{< doc nsdate >}}

{{< doc pydate >}}

## Callbacks and camera capture

Use `Sig` to bridge a Cocoa completion block into `asyncio`, `wait_cb()` for the blocking equivalent on a worker thread, and `camera()` for a running capture session on the default camera.

{{< doc Sig >}}

{{< doc wait_cb >}}

{{< doc camera >}}

## Browsing and searching the SDK

`fastcocoa` distills Apple's Swift symbol graphs and header comments into searchable Python tables. Search never triggers extraction silently; pass `frameworks=` to opt in.

```python
hits = sdksearch('remove.*reminder', frameworks=['EventKit'])
print(hits[1])
```

{{< doc sdksearch >}}

{{< doc sdkclass >}}

{{< doc sdkgroups >}}

{{< doc full_docs >}}
