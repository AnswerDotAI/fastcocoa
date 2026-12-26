"""The bridge ergonomics against real Foundation objects: generated properties with value conversion, kwarg selector calls with auto-raising errors, factory construction, and the plumbing helpers."""
import asyncio
from datetime import datetime
from types import SimpleNamespace

import pytest
from Foundation import (NSArray, NSAttributedString, NSCalendar, NSCountedSet, NSDateFormatter, NSDictionary,
    NSMutableDictionary, NSNumber, NSOrderedSet, NSProgress, NSString)

import fastcocoa
from fastcocoa import chk, full_docs, nsdate, nsurl, pythonify, sdkclass, sdkgroups, sdkops, sdksearch, sdktable, topy, wait_cb
from fastcore.utils import L, first

import Foundation
pythonify(NSCalendar, NSCountedSet, NSDateFormatter, NSDictionary, NSMutableDictionary, NSOrderedSet, NSProgress, NSString,
    mod=Foundation)


def test_chk():
    "chk unpacks (val, err) and (ok, err), raising only on a reported error"
    assert chk(('v', None)) == 'v'
    assert chk((True, None)) is True
    with pytest.raises(RuntimeError, match='boom'): chk(('v', 'boom'))
    with pytest.raises(RuntimeError): chk((False, None))
    assert chk((0, None)) == 0  # falsy values that aren't False pass through


def test_sortd():
    "A compact spec becomes NSSortDescriptors, `-` meaning descending"
    a, b = fastcocoa.sortd('-creationDate,title')
    assert a.key() == 'creationDate' and not a.ascending()
    assert b.key() == 'title' and b.ascending()


def test_stub_modules():
    "Importing a class from a framework stub sweeps it; constants pass through untouched"
    from fastcocoa.foundation import NSCalendarUnitDay, NSProgress
    p = NSProgress(totalUnitCount=5)
    assert p.totalUnitCount == 5
    assert isinstance(NSCalendarUnitDay, int)


def test_properties():
    "Declared properties are real attributes, both directions, with custom getters honored"
    f = NSDateFormatter()
    f.dateFormat = 'yyyy'
    assert f.dateFormat == 'yyyy' and type(f.dateFormat) is str
    f.lenient = True  # declared getter is isLenient
    assert f.lenient is True


def test_conversion():
    "Values convert on read: NSDate to datetime through a property-bearing call chain"
    f = NSDateFormatter(dateFormat='yyyy')
    d = f.dateFromString('2024')
    assert isinstance(d, datetime) and d.year == 2024


def test_kwarg_selectors():
    "One positional plus labels assembles the selector"
    d = NSMutableDictionary()
    d.setObject('v', forKey='k')
    assert d.objectForKey('k') == 'v'
    with pytest.raises(TypeError): d.setObject('v', 'k')  # unlabeled second argument
    with pytest.raises(AttributeError): d.noSuchFamily  # unknown head fails at access, not call
    assert NSMutableDictionary().dictionaryWithValuesForKeys([]) == {}  # instance side stays intact


def test_auto_error():
    "A trailing error: out-param is appended when needed, and raises instead of returning"
    with pytest.raises(RuntimeError): NSString.alloc().initWithContentsOfFile('/nonexistent', encoding=4)
    s = NSString.alloc().initWithString_('ok')
    assert s == 'ok'


def test_factory_call():
    "Constructor kwargs reach factories, inits, or settable properties, Swift-style"
    assert NSNumber(int=5) == 5
    assert NSAttributedString(string='hi').string == 'hi'  # pyobjc's own initWith path, plus sweep-on-return properties
    assert str(NSDateFormatter()) is not None  # bare call still allocs+inits
    assert NSDateFormatter(dateFormat='MM').dateFormat == 'MM'  # third tier: init plus property kwargs
    assert NSCountedSet(array=[1, 1, 2]).countForObject_(1) == 2  # fourth tier: derived initWith


def test_class_side_with_join():
    "A class-method call with no positional joins the head and first label with `With`"
    c = NSCalendar.calendar(identifier='gregorian')
    assert c.calendarIdentifier == 'gregorian'  # sweep-on-return: the private cluster subclass carries the property
    with pytest.raises(TypeError): NSDictionary.dictionary(object='v', forKey='k')  # `+dictionary` exists bare, so the head is taken


def test_enum_resolution():
    "A string where Cocoa wants an integer resolves by unique suffix against the framework module"
    mod = SimpleNamespace(__name__='fake', EKSpanThisEvent=0, EKSpanFutureEvents=1)
    assert fastcocoa._enum(mod, 'thisEvent') == 0
    with pytest.raises(ValueError): fastcocoa._enum(mod, 'nope')
    with pytest.raises(ValueError): fastcocoa._enum(mod, 'vents')  # would need to match a whole name

def test_topy():
    "Cocoa containers and numbers come back as Python ones"
    assert topy(NSNumber.numberWithBool_(True)) is True
    assert topy(NSNumber.numberWithInt_(3)) == 3 and type(topy(NSNumber.numberWithInt_(3))) is int
    assert topy(NSNumber.numberWithDouble_(1.5)) == 1.5
    r = topy(NSArray.arrayWithArray_([1, 2]))
    assert isinstance(r, L) and r == [1, 2]
    d = topy(NSDictionary.dictionaryWithObject_forKey_([1], 'k'))
    assert isinstance(d['k'], L)


def test_iteration():
    "A pythonified indexed collection (count/objectAtIndex:) iterates, lens, and indexes like a sequence"
    o = NSOrderedSet(array=['a', 'b', 'c'])
    assert len(o) == 3 and o[1] == 'b' and list(o) == ['a', 'b', 'c']
    assert first(o) == 'a'
    r = o.map(str.upper)
    assert isinstance(r, L) and r == ['A', 'B', 'C']


def test_constructor_props():
    "Constructor kwargs split: a leading run reaches a factory or init, the rest must be settable properties"
    f = NSDateFormatter(dateFormat='yyyy', lenient=True)  # pure property kwargs
    assert f.dateFormat == 'yyyy' and f.lenient is True
    p = NSProgress(totalUnitCount=5, completedUnitCount=2)  # factory run + trailing property kwarg
    assert p.totalUnitCount == 5 and p.completedUnitCount == 2


def test_sweep_on_return():
    "An object returned through the bridge arrives with its live class swept: property reads just work"
    c = NSCalendar.calendar(identifier='gregorian')
    assert c.calendarIdentifier == 'gregorian'  # was a selector read before sweep-on-return


def test_wait_cb():
    "wait_cb fills each `...` slot with its callback and returns the args topy'd"
    def f(x, done, tag): done(NSArray.arrayWithArray_([x, tag]), NSNumber.numberWithInt_(7))
    r = wait_cb(f, 'a', done=..., tag='t')
    assert isinstance(r, L)
    got, n = r
    assert isinstance(got, L) and got == ['a', 't'] and n == 7
    with pytest.raises(ValueError): wait_cb(f, 'a', tag='t')  # no `...` slot marked


def test_sdktable():
    "The distilled table carries Swift names, labels, throws/async flags, param classes, and enum cases"
    t = sdktable('EventKit')
    saves = t['classes']['EKEventStore']['save']
    e = first(o for o in saves if o['labels'] == ['_', 'span'])
    assert e['sel'] == 'saveEvent:span:error:' and e['throws'] and e['ptypes'][0] == 'EKEvent'
    reqs = t['classes']['EKEventStore']['requestFullAccessToEvents']
    assert any(o.get('async') for o in reqs) and any(not o.get('async') for o in reqs)
    assert t['enums']['EKSpan'] == {'thisEvent': 'EKSpanThisEvent', 'futureEvents': 'EKSpanFutureEvents'}


def test_swift_names():
    "Methods answer to their curated Swift names, keyword labels spelled with a trailing underscore"
    from fastcocoa.foundation import NSDateFormatter
    f = NSDateFormatter(dateFormat='yyyy')
    d = nsdate(datetime(2026, 1, 31))
    assert f.string(from_=d) == '2026'  # stringFromDate: under its Swift name string(from:)
    assert f.stringFromDate(d) == '2026'  # the ObjC-shaped spelling still works


def test_swift_init():
    "Constructors reach Swift `init(...)` rows: factories and initWith selectors by exact label match"
    from fastcocoa.foundation import NSMutableURLRequest, NSURLSession, NSURLSessionConfiguration
    cfg = NSURLSessionConfiguration.ephemeralSessionConfiguration()
    s = NSURLSession(configuration=cfg)  # sessionWithConfiguration: via init(configuration:)
    assert s.configuration.allowsCellularAccess is not None
    req = NSMutableURLRequest(url=nsurl('/etc/hosts'), HTTPMethod='POST')
    assert req.URL.path == '/etc/hosts' and req.HTTPMethod == 'POST'


def test_enum_namespace():
    "ObjC enum type names import as case namespaces, alongside the string form"
    from fastcocoa.eventkit import EKSpan
    from fastcocoa.foundation import NSComparisonResult
    assert EKSpan.thisEvent == 0 and EKSpan.futureEvents == 1
    assert NSComparisonResult.orderedAscending == -1


def test_options_fusion():
    "Leftover kwargs build an omitted labeled param when they are settable properties of its class"
    from fastcocoa.foundation import NSURLSession
    dt = NSURLSession.sharedSession().dataTask(URL=nsurl('/etc/hosts'))  # dataTask(with:) fused from NSURLRequest(URL=)
    assert str(dt.originalRequest.URL.path) == '/etc/hosts'


def test_async_wrapper():
    "An importer-generated async twin awaits: the completion callback resolves (or raises) the future"
    from fastcocoa.foundation import NSError, NSURLSession
    async def go():
        s = NSURLSession.sharedSession()
        assert await s.reset() is None  # resetWithCompletionHandler:, zero-arg async twin
        dt = s.downloadTask(URL=nsurl('/etc/hosts'))
        assert await dt.cancelByProducingResumeData() is None  # one-arg completion: never started, so nil resume data
        fut = asyncio.get_running_loop().create_future()
        fastcocoa._finish(fut, ('v', NSError.errorWithDomain_code_userInfo_('d', 1, None)), throws=1)
        with pytest.raises(RuntimeError): fut.result()  # a throws twin surfaces its completion error
    asyncio.run(go())


def test_table_docs():
    "Extract docs from the SDK even when the on-disk table is warm."
    from fastcocoa.sdk import _distill, _headerdocs, symbolgraph
    t = _distill(symbolgraph('EventKit'), _headerdocs('EventKit'))
    e = first(x for x in t['classes']['EKEventStore']['save'] if x['sel'] == 'saveEvent:span:error:')
    assert e['doc'].startswith('Saves changes to an event')
    assert e['pnames'] == ['event', 'span'] and e['pdocs'][0] == 'The event to save.'
    assert 'EKEventStore' in t['classdocs']


def test_sdkop():
    "A table entry renders as a documented op record: Swift labels kept verbatim, keywords suffixed, docs URL derived"
    t = sdktable('EventKit')
    alarm = first(o for o in t['classes']['EKAlarm']['init'] if o['sel']=='alarmWithAbsoluteDate:')
    op = first(sdkops('EventKit', 'init', [alarm]))
    assert list(op.__signature__.parameters) == ['absoluteDate'] and 'datetime.datetime' in str(op.__signature__)
    assert alarm['pnames'] == ['date'] and alarm['pdocs'][0]
    st = first(sdkops('EventKit', 'authorizationStatus', t['classes']['EKEventStore']['authorizationStatus']))
    assert 'for_' in st.__signature__.parameters  # keyword label grows the underscore `swiftkey` strips
    assert op.docs_url == 'https://developer.apple.com/documentation/eventkit/ekalarm/init(absolutedate:)'


def test_caller_docs():
    "A pending call is self-documenting: real `__signature__` and a docstring from the table"
    import inspect
    f = NSDateFormatter()
    assert sdkclass(f).name == 'NSDateFormatter'
    c = f.string
    assert str(inspect.signature(c)) == '(from_: datetime.datetime)'  # a bridged Date param annotates as the Python type it accepts
    assert 'Docs: https://developer.apple.com/documentation/foundation/nsdateformatter/string(from:)' in c.__doc__
    assert 'string' in dir(f) and 'string' in dir(NSDateFormatter)  # Swift heads join completion on both sides


def test_enum_repr():
    "An enum namespace displays as its case table"
    from fastcocoa.eventkit import EKSpan
    assert 'thisEvent = 0' in repr(EKSpan) and 'futureEvents = 1' in repr(EKSpan)


def test_sdkclass():
    "One class as a browsable reference: abstract, method bullets, and overload stacking"
    g = sdkclass('EKEventStore', framework='EventKit')
    assert 'save' in g.__doc__ and 'calendar events and reminders' in g.__doc__
    assert repr(g).startswith('## EKEventStore')
    assert 'Overloads:' in g.save.__doc__  # save(_:span:) stacks its variants


def test_sdkgroups():
    "A framework tree chains by real class names, and `full_docs` is one markdown reference"
    gs = sdkgroups('EventKit')
    root = gs['EventKit']
    assert 'EKEventStore.save' in root.EKEventStore.__doc__  # Cocoa casing, not snake_case
    ref = full_docs(gs)
    assert ref.startswith('## EventKit') and '### EventKit.EKAlarm' in ref


def test_sdksearch():
    "Search matches names, labels, param classes, and doc text; enums by case; never extracts silently"
    hits = sdksearch('remove.*reminder', frameworks='EventKit')
    assert any(h.cls == 'EKEventStore' and h.op.name == 'remove' for h in hits)
    spans = sdksearch('thisEvent', frameworks='EventKit', kind='enum')
    assert any('EKSpan.thisEvent' in repr(h) for h in spans)
    byparam = sdksearch('EKReminder', frameworks='EventKit', kind='im')
    assert all(h.kind == 'im' for h in byparam) and len(byparam) > 0
    rules = sdksearch(r'\bBYMONTH\b', frameworks='EventKit', kind='init')
    assert any('BYMONTH' in h.op.param_docs.get('monthsOfTheYear', '') for h in rules)
    assert sdksearch('zzz_no_such').unsearched is not None  # default scope reports unextracted stubs
    from fastcocoa.surface import SdkHits
    sliced = SdkHits([1, 2, 3], unsearched=['Speech'])[:2]  # `_new` carries whole-collection state, per L's subclass contract
    assert type(sliced) is SdkHits and sliced.unsearched == ['Speech']
    fastcocoa.sdk._tables.pop('EventKit')  # new process: only the on-disk table is available
    props = sdksearch('eventStoreIdentifier')  # properties are in the default scope, straight from the table
    assert any(h.kind == 'property' and 'EKEventStore.eventStoreIdentifier' in repr(h) for h in props)
    assert all(h.kind == 'property' for h in sdksearch('identifier', frameworks='EventKit', kind='property'))


def test_hit_caller():
    "A hit's caller is documented as that exact overload; an init hit returns the class itself"
    import inspect
    from fastcocoa.eventkit import EKAlarm, EKEventStore
    h = first(sdksearch('remove.*reminder', frameworks='EventKit'))
    c = h.caller(EKEventStore())
    assert 'reminder' in str(inspect.signature(c))  # the reminder overload, not the head's first
    assert c.__doc__.startswith('Removes a reminder')
    ih = first(o for o in sdksearch('absolute trigger', frameworks='EventKit') if o.op.name == 'init')
    assert ih.caller(EKAlarm) is EKAlarm  # an init hit: the class call is the constructor


def test_value_typed_params():
    "Value typedef params carry their spelling into signatures via `ptexts`"
    t = sdktable('AVFoundation')
    e = first(x for x in t['classes']['AVCaptureScreenInput']['init'] if x['sel'] == 'initWithDisplayID:')
    assert e['ptexts'] == ['CGDirectDisplayID']
    op = first(sdkops('AVFoundation', 'init', [e]))
    assert 'CGDirectDisplayID' in str(op.__signature__)
    assert any(h.cls=='AVCaptureScreenInput' for h in sdksearch('CGDirectDisplayID', frameworks='AVFoundation', kind='init'))


def test_struct_properties():
    "Property types come from the graph, with bridged value types shown as Python types"
    g = sdkclass('AVCaptureScreenInput', framework='AVFoundation')
    assert '- cropRect (CGRect)' in g.__doc__
    assert '- minFrameDuration (CMTime)' in g.__doc__  # the runtime erased CMTime's name; the graph's `proptypes` restores it


def test_protocols():
    "Protocol entries are flagged, listed with a marker, filterable, and documented from `@protocol` blocks"
    t = sdktable('AVFoundation')
    e = first(t['classes']['AVCaptureSessionControlsDelegate']['sessionControlsWillEnterFullscreenAppearance'])
    assert e['proto'] == 1 and e['doc'].startswith('Called when the controls')
    hits = sdksearch('windowDidEnterFullScreen', frameworks='AppKit')
    assert hits and all(h.kind == 'protocol' and '[protocol]' in repr(h) for h in hits)
    assert not sdksearch('windowDidEnterFullScreen', frameworks='AppKit', kind='im')  # im excludes protocol rows


def test_installer(tmp_path):
    "Installer accepts a per-user package with a welcome page and a title containing XML punctuation."
    from fastcocoa.swifttool import mk_pkg
    from fastcore.utils import run
    from xml.etree import ElementTree
    script = tmp_path/'prepare'
    script.write_text('#!/bin/sh\nexit 0\n')
    pkg = mk_pkg(tmp_path/'demo.pkg', 'com.example.demo', scripts=script, title='A & B', welcome='Welcome', identity=False)
    run('pkgutil', '--expand', pkg, tmp_path/'unpacked')
    dist = ElementTree.parse(tmp_path/'unpacked/Distribution')
    assert dist.findtext('title')=='A & B' and dist.find('domains').get('enable_currentUserHome')=='true'
    assert (tmp_path/'unpacked/Resources'/dist.find('welcome').get('file')).is_file()
