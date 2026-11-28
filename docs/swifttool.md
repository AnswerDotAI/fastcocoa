---
title: Swift Build and Signing
description: Build Swift packages into signed macOS app bundles and extract Swift symbol graphs
order: 2
module: fastcocoa.swifttool
---

`fastcocoa.swifttool` wraps `swift`, `codesign`, `ditto`, and `swift-symbolgraph-extract` for building signed macOS bundles and extracting SDK metadata from Python.

## Building app bundles

Use `build_app()` for the full release pipeline (compile, assemble `.app`, sign, and zip to `dist/<Name>.app.zip`), or call `swift_build()` and `mk_app()` separately.

{{< doc build_app >}}

{{< doc swift_build >}}

{{< doc mk_app >}}

## Signing and archiving

Always archive signed macOS bundles with `zip_app()` (`ditto`) rather than `zipfile` or `tar` so code signatures remain valid after extraction.

{{< doc sign >}}

{{< doc verify_sig >}}

{{< doc codesign_req >}}

{{< doc signing_ids >}}

{{< doc zip_app >}}

{{< doc unzip_app >}}

## SDK symbol graphs and toolchain

{{< doc symbolgraph >}}

{{< doc sdk_path >}}

{{< doc swift_version >}}
