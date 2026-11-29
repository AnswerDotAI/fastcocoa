"""Swift build, bundle, and code-signing helpers, so macOS app work happens in Python instead of one-off shell calls.

Wraps `swift`, `codesign`, `ditto`, and `swift-symbolgraph-extract` via `fastcore.utils.run`, which raises on non-zero exit codes.
"""
# - order: 2
# - title: Swift Build and Signing

from fastcore.utils import *
import re, json, platform, plistlib, shutil, tempfile

__all__ = ['build_app', 'swift_build', 'mk_app', 'sign', 'verify_sig', 'codesign_req', 'signing_ids',
    'zip_app', 'unzip_app', 'symbolgraph', 'sdk_path', 'swift_version']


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
    **plist # Extra Info.plist entries
)->tuple[Path, Path]: # `(app_path, zip_path)`
    "Build, sign, and archive a Swift package, always as `build/<Name>.app` and `dist/<Name>.app.zip`, so the two cannot drift from the source or each other"
    path = Path(path).expanduser()
    exe = swift_build(path)
    app = mk_app(exe, path/f'build/{exe.name}.app', bundle_id, app_icon=app_icon, deployment_target=deployment_target, **plist)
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
    **plist # Extra Info.plist entries
)->Path: # Path to the assembled `.app` bundle
    "Assemble a macOS app bundle around `exe`, optionally compiling an Icon Composer document"
    exe,dest = Path(exe),Path(dest)
    if dest.exists(): shutil.rmtree(dest)
    macos = dest/'Contents/MacOS'
    macos.mkdir(parents=True)
    shutil.copy2(exe, macos/exe.name)
    info = dict(CFBundleIdentifier=bundle_id, CFBundleExecutable=exe.name, CFBundleName=exe.name,
        CFBundlePackageType='APPL', LSUIElement=True, **plist)  # LSUIElement, not LSBackgroundOnly: no Dock icon, but a window can still come to the front
    if app_icon:
        from iconmage import compile_icon  # optional dep: only icon compilation needs it
        info.update(compile_icon(app_icon, dest/'Contents/Resources', deployment_target))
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


def signing_ids()->dict[str, str]: # Keychain code-signing identities as `{name: sha1}`
    "Code-signing identities in the keychain, as `{name: sha1}`"
    out = run('security', 'find-identity', '-v', '-p', 'codesigning')
    return {nm:h for h,nm in re.findall(r'\)\s+(\w+)\s+"([^"]+)"', out)}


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


def sdk_path()->Path: # Active macOS SDK directory
    "The active macOS SDK root"
    return Path(run('xcrun --show-sdk-path'))










def swift_version()->str: # Active Swift toolchain version banner
    "The active Swift toolchain's version banner"
    return run('swift --version')






