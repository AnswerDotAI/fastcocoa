"""Swift build, bundle, and code-signing helpers, so macOS app work happens in Python instead of one-off shell calls.

Wraps `swift`, `codesign`, `ditto`, `pkgbuild`, `productbuild`, `notarytool`, and `swift-symbolgraph-extract` via `fastcore.utils.run`, which raises on non-zero exit codes.
"""
# - order: 2
# - title: Swift Build and Signing

from fastcore.utils import *
import html, json, platform, plistlib, re, shutil, tempfile

__all__ = ['build_app', 'swift_build', 'mk_app', 'sign', 'verify_sig', 'codesign_req', 'signing_ids', 'installer_ids',
    'zip_app', 'unzip_app', 'mk_pkg', 'notarize', 'symbolgraph', 'sdk_path', 'swift_version']


"""## Building app bundles

Use `build_app()` for the full release pipeline (compile, assemble `.app`, sign, and zip to `dist/<Name>.app.zip`), or call `swift_build()` and `mk_app()` separately.
"""

def build_app(
    path, # Swift package directory
    bundle_id:str, # CFBundleIdentifier, which TCC grants attach to
    identity:str=None, # Signing identity; the sole Developer ID one if None
    hardened:bool=True, # Enable the hardened runtime, which requires an entitlement per protected resource
    app_icon=None, # Optional Icon Composer `.icon` document
    deployment_target:str=None, # Minimum macOS version; required with `app_icon`
    resources:dict=None, # Optional `{dest_rel: src_path}` files or dirs copied into `Contents/Resources/`
    **plist # Extra Info.plist entries
)->tuple[Path, Path]: # `(app_path, zip_path)`
    "Build, sign, and archive a Swift package, always as `build/<Name>.app` and `dist/<Name>.app.zip`, so the two cannot drift from the source or each other"
    path = Path(path).expanduser()
    exe = swift_build(path)
    app = mk_app(exe, path/f'build/{exe.name}.app', bundle_id, app_icon=app_icon, deployment_target=deployment_target, resources=resources, **plist)
    sign(app, identity, hardened)
    return app, zip_app(app, path/f'dist/{exe.name}.app.zip')


def swift_build(
    path, # Package directory
    config:str='release' # Build configuration
)->Path: # Built executable path
    "Build the Swift package at `path`, returning the built executable"
    path = Path(path)
    run('swift', 'build', '--package-path', path, '-c', config)
    bindir = run('swift', 'build', '--package-path', path, '-c', config, '--show-bin-path')
    exe = [o for o in Path(bindir).ls() if o.is_file() and os.access(o, os.X_OK)]
    return exe[0]


def mk_app(
    exe, # Built executable to install as the bundle's binary
    dest, # Path of the `.app` to create, replacing any existing one
    bundle_id:str, # CFBundleIdentifier, which TCC grants attach to
    app_icon=None, # Optional Icon Composer `.icon` document
    deployment_target:str=None, # Minimum macOS version; required with `app_icon`
    resources:dict=None, # Optional `{dest_rel: src_path}` files or dirs copied into `Contents/Resources/`
    **plist # Extra Info.plist entries
)->Path: # Path to the assembled `.app` bundle
    "Assemble a macOS app bundle around `exe`, copying sibling SwiftPM `.bundle` dirs into `Contents/Resources/`"
    exe,dest = Path(exe).expanduser(),Path(dest).expanduser()
    if dest.exists(): shutil.rmtree(dest)
    macos = dest/'Contents/MacOS'
    macos.mkdir(parents=True)
    shutil.copy2(exe, macos/exe.name)
    info = dict(CFBundleIdentifier=bundle_id, CFBundleExecutable=exe.name, CFBundleName=exe.name,
        CFBundlePackageType='APPL', LSUIElement=True, **plist)  # LSUIElement, not LSBackgroundOnly: no Dock icon, but a window can still come to the front
    if app_icon:
        from iconmage import compile_icon  # optional dep: only icon compilation needs it
        info.update(compile_icon(app_icon, dest/'Contents/Resources', deployment_target))
    bundles = {b.name: b for b in sorted(exe.parent.glob('*.bundle')) if b.is_dir()}
    for rel,src in (bundles | (resources or {})).items():
        src,dst = Path(src).expanduser(),dest/'Contents/Resources'/rel
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir(): shutil.copytree(src, dst, dirs_exist_ok=True)
        else: shutil.copy2(src, dst)
    (dest/'Contents/Info.plist').write_bytes(plistlib.dumps(info))
    return dest

"""## Signing and archiving

Always archive signed macOS bundles with `zip_app()` (`ditto`) rather than `zipfile` or `tar` so code signatures remain valid after extraction.
"""

def sign(
    path, # Bundle or binary to sign
    identity:str=None, # Signing identity; the sole Developer ID one if None
    hardened:bool=True # Enable the hardened runtime, which requires an entitlement per protected resource
)->str: # Signing identity used
    "Code-sign `path`, replacing any existing signature"
    if identity is None: identity = first(o for o in signing_ids() if o.startswith('Developer ID'))
    opts = ['--options', 'runtime'] if hardened else []
    run('codesign', '--force', '--sign', identity, *opts, path)
    return identity


def verify_sig(
    path # Bundle or binary to check
)->bool: # `True` when `codesign --verify --strict` exits 0
    "Whether `path`'s signature is intact, checked strictly"
    return run('codesign', '--verify', '--strict', path, ignore_ex=True)[0] == 0


def codesign_req(
    path # Bundle or binary to inspect
)->str: # Designated requirement output from `codesign`
    "The designated requirement `path`'s signature is keyed to, which is what TCC grants match against"
    return run('codesign', '-d', '-r-', path)


def _find_ids(policy):
    out = run('security', 'find-identity', '-v', '-p', policy)
    return {nm:h for h,nm in re.findall(r'\)\s+(\w+)\s+"([^"]+)"', out)}


def signing_ids() -> dict[str, str]:
    "Code-signing identities in the keychain, as `{name: sha1}`"
    return _find_ids('codesigning')


def installer_ids() -> dict[str, str]:
    "Developer ID Installer identities in the keychain, as `{name: sha1}`"
    return {k:v for k,v in _find_ids('basic').items() if k.startswith('Developer ID Installer')}


def zip_app(
    app, # `.app` bundle to archive
    dest # Zip file to write
)->Path: # Written `.zip` archive path
    "Archive `app` with `ditto`, the only archiver that keeps a bundle's signature intact"
    app,dest = Path(app),Path(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    run('ditto', '-c', '-k', '--keepParent', app, dest)
    return dest


def unzip_app(
    src, # Zip file made by `zip_app`
    dest # Directory to extract into
)->Path: # Extracted `.app` bundle path
    "Extract a `zip_app` archive, preserving the signature"
    run('ditto', '-x', '-k', src, dest)
    return Path(dest)/Path(src).name.replace('.zip','')

"""## Packages and notarization"""


def _html_doc(s:str) -> str:
    t = s.lstrip()
    if t.lower().startswith(('<!doctype', '<html')): return s
    body = s if t.startswith('<') else f'<p>{html.escape(s)}</p>'
    return f'<!DOCTYPE html><html><body style="font-family:-apple-system,sans-serif;font-size:13px;line-height:1.5">{body}</body></html>'


def mk_pkg(
    dest, # Path of the `.pkg` to write
    bundle_id:str, # Reverse-DNS package identifier
    version:str='1.0', # Package version
    root=None, # Payload directory (`--nopayload` when None)
    scripts=None, # Scripts directory, or a single script path installed as `postinstall`
    install_location:str=None, # Optional `--install-location` for payload packages
    title:str=None, # Installer window title (defaults to `dest.stem`)
    welcome:str=None, # Optional HTML or text shown on the welcome screen
    conclusion:str=None, # Optional HTML or text shown on the final screen
    user_home:bool=True, # Install into `$HOME` without an admin password (`enable_currentUserHome`)
    identity:str=None, # Developer ID Installer identity; auto-detected if None (False to skip signing)
    host_architectures:str='arm64,x86_64' # Comma-separated `hostArchitectures` in `distribution.xml` so Installer runs natively without Rosetta 2
)->Path: # Written `.pkg` path
    "Build and sign a macOS installer `.pkg` via `pkgbuild` and `productbuild`"
    dest = Path(dest).expanduser()
    dest.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory() as td:
        tmp = Path(td)
        cmd = ['pkgbuild', '--identifier', bundle_id, '--version', version]
        if root:
            cmd += ['--root', root]
            if install_location: cmd += ['--install-location', install_location]
        else: cmd += ['--nopayload']
        if scripts:
            sp = Path(scripts).expanduser()
            if sp.is_file():
                sdir = tmp/'scripts'
                sdir.mkdir()
                shutil.copy2(sp, sdir/'postinstall')
                (sdir/'postinstall').chmod(0o755)
                sp = sdir
            cmd += ['--scripts', sp]
        run(*cmd, tmp/'component.pkg')
        dom = 'enable_currentUserHome="true" enable_localSystem="false"' if user_home else 'enable_currentUserHome="false" enable_localSystem="true"'
        res,tags = tmp/'res',[]
        for kind,body in [('welcome', welcome), ('conclusion', conclusion)]:
            if not body: continue
            res.mkdir(exist_ok=True)
            (res/f'{kind}.html').write_text(_html_doc(body))
            tags.append(f'    <{kind} file="{kind}.html" mime-type="text/html"/>')
        t,bid,ver = (html.escape(str(x), quote=True) for x in (title or dest.stem, bundle_id, version))
        arch = f' hostArchitectures="{html.escape(host_architectures, quote=True)}"' if host_architectures else ''
        dist = '\n'.join([
            '<?xml version="1.0" encoding="utf-8"?>',
            '<installer-gui-script minSpecVersion="2">',
            f'    <title>{t}</title>',
            f'    <domains enable_anywhere="false" {dom}/>',
            f'    <options customize="never" require-scripts="false" rootVolumeOnly="false"{arch}/>',
            *tags,
            '    <choices-outline><line choice="default"/></choices-outline>',
            f'    <choice id="default" title="{t}"><pkg-ref id="{bid}"/></choice>',
            f'    <pkg-ref id="{bid}" version="{ver}" onConclusion="none">component.pkg</pkg-ref>',
            '</installer-gui-script>',
        ])
        (tmp/'distribution.xml').write_text(dist)
        pcmd = ['productbuild', '--distribution', tmp/'distribution.xml', '--package-path', tmp]
        if tags: pcmd += ['--resources', res]
        if identity is None:
            identity = first(installer_ids())
            if not identity: raise RuntimeError('No Developer ID Installer identity found')
        if identity: pcmd += ['--sign', identity]
        run(*pcmd, dest)
    return dest


def notarize(
    path, # `.pkg`, `.dmg`, or `.zip` to submit to Apple's notary service
    profile:str=None, # Keychain profile saved with `xcrun notarytool store-credentials`; defaults to `$NOTARY_PROFILE`
    staple:bool=None # Staple the ticket onto `path`; defaults to True except for `.zip`
)->Path: # Notarized `path`
    "Submit `path` to `xcrun notarytool` and optionally staple the notarization ticket"
    path = Path(path).expanduser()
    if profile is None: profile = os.environ['NOTARY_PROFILE']
    if staple is None: staple = path.suffix.lower() != '.zip'
    out = run('xcrun', 'notarytool', 'submit', path, '--keychain-profile', profile, '--wait', '--output-format', 'json')
    if json.loads(out).get('status') != 'Accepted': raise RuntimeError(out)
    if staple: run('xcrun', 'stapler', 'staple', path)
    return path


"""## SDK symbol graphs and toolchain"""

def symbolgraph(
    module, # Framework/module name, e.g. 'EventKit'
    out=None, # Directory for the JSON files; a per-SDK cache dir if None
    min_access:str='public', # Minimum symbol access level to include
    refresh:bool=False # Re-extract even if the cached JSON exists
)->dict: # Parsed main-module symbol graph JSON
    "Extract `module`'s Swift symbol graph (Apple's own ObjC->Swift importer output), returning the parsed main-module JSON"
    sdk = sdk_path()
    if out is None: out = Path(tempfile.gettempdir())/f'symbolgraphs-{sdk.resolve().name}'
    out = Path(out)
    f = out/f'{module}.symbols.json'
    if refresh or not f.exists():
        out.mkdir(parents=True, exist_ok=True)
        tgt = f'{platform.machine()}-apple-macos{platform.mac_ver()[0]}'
        run('xcrun', 'swift-symbolgraph-extract', '-module-name', module, '-target', tgt, '-sdk', sdk,
            '-minimum-access-level', min_access, '-output-dir', out)
    return json.loads(f.read_text())


def sdk_path() -> Path:
    "The active macOS SDK root"
    return Path(run('xcrun --show-sdk-path'))


def swift_version() -> str:
    "The active Swift toolchain's version banner"
    return run('swift --version')
