# Antigravity Desktop Application — Architecture Analysis

> Phase 0 structural inspection of `C:\Users\abhishek .G.Walikar\AppData\Local\Programs\antigravity` (`v2.35.1`).
> **Method & Boundaries**: Read-only inspection of directory structure, unpacked resource manifests, `package.json`, ASAR file index, and bundled non-secret module layout. No proprietary business code, tokens, keys, or assets were copied or extracted. Confirmed observations are explicitly separated from architectural inferences.

---

## 1. Confirmed Observed Structure & Package Metadata

- **Runtime Shell**: Electron desktop application (`Antigravity.exe`, `resources/app.asar`, `resources/app.asar.unpacked`, `resources/bin/`).
- **Declared Manifest (`package.json`, v2.35.1)**:
  - Entrypoint: `dist/main.js`
  - Dependencies:
    - `@bufbuild/protobuf` (`^2.11.0`)
    - `@connectrpc/connect` (`^2.1.2`), `@connectrpc/connect-node` (`^2.2.0`)
    - `chrome-devtools-mcp` (`^1.12.0`)
    - `electron-log` (`^5.4.3`), `electron-updater` (`^6.8.9`), `js-yaml` (`^4.3.2`)
- **Sidecar Binary (`resources/bin/`)**:
  - `language_server.exe` shipped as an independent executable sidecar alongside Electron.

## 2. Confirmed Architectural Modules (From Observed `dist/` Layout)

1. **Process Supervision & Sidecar Bridge**:
   - `dist/languageServer.js`, `dist/lsDefaults.js`: Manages lifecycle/arguments for `language_server.exe`.
   - `dist/proto/*_pb.js` (`actuator_pb.js`, `browser_viewer_pb.js`, `computer_payload_pb.js`, `computer_viewer_pb.js`, `host_bridge_pb.js`) + `dist/hostBridgeServer.js` + `dist/actuator/` (`mainClient.js`, `nodeTransport.js`, `pinnedLsCert.js`): Uses typed Protobuf/ConnectRPC channels between Electron host services and agent/language-server processes, including pinned TLS certs for local RPC.
2. **Electron Multi-Window, Preload & Security Boundaries**:
   - `dist/main.js`, `dist/preload.js`, `dist/ipcHandlers.js`, `dist/hubWindows.js`, `dist/windowState.js`, `dist/customScheme.js`.
   - Explicit isolation and sanitization modules for untrusted guest/webview content:
     - `dist/scriptJail.js`, `dist/scriptJailPreload.js`, `dist/isolatedWorldExec.js`
     - `dist/guestFramePolicy.js`, `dist/guestNetworkController.js`, `dist/guestNetworkSanitizer.js`, `dist/guestPermissionPolicy.js`, `dist/guestCrossSiteCredentials.js`
     - `dist/webviewUploadValidation.js`, `dist/webviewDownloadRouting.js`, `dist/webviewPopupSecurity.js`
3. **Browser Engine & MCP Integration**:
   - `dist/wcvBrowserRegistry.js`, `dist/wcvIpcHandlers.js`, `dist/wcvZOrderController.js`, `dist/webviewBrowser.js`: Uses Electron `WebContentsView` ("wcv") with explicit z-order management inside the desktop window.
   - `dist/browserEngine/` (`browserEngine.js`, `cdpPipe.js`, `chromeDiscovery.js`) & `dist/browserStream/` (`browserViewerHandler.js`, `capturePage.js`, `browserViewerUrlPolicy.js`): Connects via Chrome DevTools Protocol (CDP) pipe, enforces URL policies, and streams tab state/captures.
   - Unpacked `chrome-devtools-mcp`: Exposes DevTools automation/inspector tools (`BrowserManager.js`, `McpContext.js`, `McpWorker.js`, `ToolHandler.js`).
4. **Computer-Use & Isolated Script Actuator**:
   - `dist/computer/` (`gate.js`, `overlay.js`, `idleProbe.js`, `permissions.js`, `screenLock.js`, `previewViewers.js`): Dedicated gating, screen lock/takeover protection, idle probing, and preview controls before OS GUI actuation.
   - `dist/computerActuator/` (`scriptMediator.js`, `scriptRunner.js`, `computerOps.js`) & `dist/desktopHost/` (`takeovers.js`, `pairing.js`, `activityThrottle.js`): Separates planning/orchestration from action execution with takeover hooks and activity throttling.
5. **Remote / WSL Execution Separation**:
   - `dist/remote/` (`sshBridge.js`, `remoteManager.js`, `remoteSidecars.js`, `remoteWindowSecurity.js`, `bootstrapProtocol.js`) & `dist/wsl.js`: Keeps UI local while bootstrapping sidecar agents over SSH/WSL cleanly.

## 3. Architectural Inferences (Clearly Marked as Inferred Design Patterns)

- **Inferred Pattern 1 — Sidecar Brain Separation**: Shipping `language_server.exe` + `hostBridgeServer` strongly indicates keeping heavy indexing, LLM/agent state machines, and file tools in an isolated runtime process communicating over typed RPC (`ConnectRPC`/IPC) rather than blocking Electron's UI or main event loop.
- **Inferred Pattern 2 — Policy-Enforced Actuation**: Separate `scriptJail`, `guestPermissionPolicy`, `browserViewerUrlPolicy`, and `computer/gate` modules suggest strict policy enforcement layers sit *between* model/agent outputs and browser/OS execution.
- **Inferred Pattern 3 — First-Class Human Takeover**: Modules like `desktopHost/takeovers.js`, `computer/overlay.js`, and `idleProbe.js` point to built-in human-in-the-loop takeover & visual gating during automated browser/GUI workflows.

## 4. Design Lessons Adopted Independently for Fox AI IDE

Fox AI IDE will implement original, documented TypeScript equivalents under MIT/clean-room design:
1. **Strict Process Split**: Electron Main (window/OS/security policy) <-> `contextIsolation: true` Preload (`ipcRenderer` allowlist) <-> Vite/React/Monaco Renderer <-> Node.js TypeScript `agent-runtime` & isolated `execution-worker` child/worker processes.
2. **Typed Zod Contracts Everywhere**: Replace ad-hoc JSON IPC with strict Zod-validated IPC & runtime RPC envelopes.
3. **Policy Gates Outside LLM Context**: Dedicated `permission-engine` and URL/path validators gating filesystem, PTY terminal, Git, Playwright browser, and computer-use actions.
4. **Integrated Workbench + MCP Extensibility**: Native Monaco Editor, `node-pty` multi-terminal, Playwright/CDP browser panel, and extensible MCP client registry.
