"""Self-contained HTML/CSS/JS Project State Dashboard (MCP App + Standalone Web UI)."""

from __future__ import annotations


DASHBOARD_HTML = r"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>AgentBridge — Project State Dashboard</title>
<style>
  :root {
    --bg-1: var(--color-background-primary, #09090b);
    --bg-2: var(--color-background-secondary, #111114);
    --bg-3: var(--color-background-tertiary, #18181d);
    --bg-hover: rgba(255, 255, 255, 0.035);
    --text-1: var(--color-text-primary, #f4f4f5);
    --text-2: var(--color-text-secondary, #a1a1aa);
    --text-3: var(--color-text-tertiary, #71717a);
    --border-1: var(--color-border-primary, rgba(255, 255, 255, 0.085));
    --border-2: var(--color-border-secondary, rgba(255, 255, 255, 0.15));
    --accent: var(--color-ring-primary, #3b82f6);
    --accent-hover: #2563eb;
    --accent-soft: rgba(59, 130, 246, 0.13);
    --accent-border: rgba(59, 130, 246, 0.28);
    --success: #22c55e;
    --success-soft: rgba(34, 197, 94, 0.12);
    --warn: #eab308;
    --warn-soft: rgba(234, 179, 8, 0.12);
    --danger: #ef4444;
    --danger-soft: rgba(239, 68, 68, 0.12);
    --unknown: #a1a1aa;
    --unknown-soft: rgba(161, 161, 170, 0.12);
    --font: var(--font-sans, "Inter", -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif);
    --mono: ui-monospace, SFMono-Regular, Menlo, Monaco, Consolas, monospace;
    --radius: 10px;
    --radius-sm: 6px;
    --shadow-sm: 0 1px 2px rgba(0, 0, 0, 0.28);
  }

  [data-theme="light"] {
    --bg-1: var(--color-background-primary, #fafafa);
    --bg-2: var(--color-background-secondary, #ffffff);
    --bg-3: var(--color-background-tertiary, #f4f4f5);
    --bg-hover: rgba(9, 9, 11, 0.03);
    --text-1: var(--color-text-primary, #09090b);
    --text-2: var(--color-text-secondary, #52525b);
    --text-3: var(--color-text-tertiary, #71717a);
    --border-1: var(--color-border-primary, rgba(9, 9, 11, 0.09));
    --border-2: var(--color-border-secondary, rgba(9, 9, 11, 0.16));
    --accent: var(--color-ring-primary, #2563eb);
    --accent-hover: #1d4ed8;
    --accent-soft: rgba(37, 99, 235, 0.09);
    --accent-border: rgba(37, 99, 235, 0.24);
    --success: #16a34a;
    --success-soft: rgba(22, 163, 74, 0.10);
    --warn: #ca8a04;
    --warn-soft: rgba(202, 138, 4, 0.10);
    --danger: #dc2626;
    --danger-soft: rgba(220, 38, 38, 0.10);
    --unknown: #52525b;
    --unknown-soft: rgba(82, 82, 91, 0.09);
    --shadow-sm: 0 1px 2px rgba(9, 9, 11, 0.05);
  }

  * { box-sizing: border-box; }
  html, body { max-width: 100%; overflow-x: hidden; }
  body {
    margin: 0;
    padding: 18px 20px 28px;
    background: var(--bg-1);
    color: var(--text-1);
    font-family: var(--font);
    font-size: 13px;
    line-height: 1.5;
    -webkit-font-smoothing: antialiased;
  }
  #app { max-width: 1260px; margin: 0 auto; min-width: 0; }

  /* Header */
  .header {
    background: var(--bg-2);
    border: 1px solid var(--border-1);
    border-radius: var(--radius);
    box-shadow: var(--shadow-sm);
    padding: 14px 16px;
    margin-bottom: 14px;
  }
  .header-top {
    display: flex;
    flex-wrap: wrap;
    align-items: flex-start;
    justify-content: space-between;
    gap: 12px 16px;
  }
  .title-wrap {
    display: flex;
    flex-direction: column;
    gap: 4px;
    min-width: 0;
    flex: 1 1 320px;
  }
  .title-row {
    display: flex;
    align-items: center;
    gap: 8px;
    flex-wrap: wrap;
    min-width: 0;
  }
  .brand-mark {
    width: 24px;
    height: 24px;
    border-radius: var(--radius-sm);
    background: var(--accent-soft);
    border: 1px solid var(--accent-border);
    color: var(--accent);
    display: inline-flex;
    align-items: center;
    justify-content: center;
    flex-shrink: 0;
  }
  .brand-icon { width: 14px; height: 14px; }
  .project-name {
    font-size: 17px;
    font-weight: 600;
    letter-spacing: -0.02em;
    line-height: 1.25;
    margin: 0;
    overflow-wrap: anywhere;
  }
  .path-bar {
    font-family: var(--mono);
    font-size: 11.5px;
    color: var(--text-3);
    overflow-wrap: anywhere;
    word-break: break-word;
    line-height: 1.4;
    padding-left: 32px;
  }
  .header-meta {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px 16px;
    margin-top: 12px;
    padding-top: 10px;
    border-top: 1px solid var(--border-1);
  }
  .meta-kv-row {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    gap: 6px 14px;
    min-width: 0;
  }
  .meta-kv {
    display: inline-flex;
    align-items: center;
    gap: 5px;
    font-size: 11.5px;
    color: var(--text-2);
    min-width: 0;
  }
  .meta-k {
    color: var(--text-3);
    font-weight: 500;
  }
  .subtitle {
    font-size: 11.5px;
    color: var(--text-2);
    overflow-wrap: anywhere;
  }
  .dot { width: 6px; height: 6px; border-radius: 50%; background: currentColor; display: inline-block; flex-shrink: 0; }

  /* Restrained Status Badges */
  .badge {
    display: inline-flex;
    align-items: center;
    gap: 4px;
    padding: 1px 7px;
    height: 20px;
    border-radius: 5px;
    font-size: 10.5px;
    font-weight: 500;
    line-height: 1;
    background: var(--bg-3);
    color: var(--text-2);
    border: 1px solid var(--border-1);
    letter-spacing: 0.01em;
    white-space: nowrap;
  }
  .badge.accent { background: var(--accent-soft); color: var(--accent); border-color: var(--accent-border); }
  .badge.success { background: var(--success-soft); color: var(--success); border-color: transparent; }
  .badge.warn { background: var(--warn-soft); color: var(--warn); border-color: transparent; }
  .badge.danger { background: var(--danger-soft); color: var(--danger); border-color: transparent; }
  .badge.unknown { background: var(--unknown-soft); color: var(--unknown); border-color: transparent; }

  /* Action Bar */
  .actions {
    display: flex;
    flex-wrap: wrap;
    gap: 6px;
    align-items: center;
    justify-content: flex-end;
    flex: 0 1 auto;
  }
  select, button, input[type="text"] {
    border: 1px solid var(--border-2);
    background: var(--bg-1);
    color: var(--text-1);
    border-radius: var(--radius-sm);
    height: 30px;
    padding: 0 10px;
    font-size: 12px;
    font-weight: 500;
    font-family: inherit;
    transition: border-color 0.12s ease, background-color 0.12s ease, color 0.12s ease;
  }
  button {
    display: inline-flex;
    align-items: center;
    gap: 6px;
  }
  .btn-icon { width: 13px; height: 13px; flex-shrink: 0; opacity: 0.85; }
  select, button { cursor: pointer; }
  select {
    display: inline-block;
    width: 220px;
    max-width: 100%;
    min-width: 140px;
    line-height: 28px;
    white-space: nowrap;
    overflow: hidden;
    text-overflow: ellipsis;
  }
  input[type="text"] { display: block; line-height: 28px; }
  button:hover:not(:disabled), select:hover { background: var(--bg-3); border-color: var(--border-2); }
  button:focus-visible, select:focus-visible, input:focus-visible {
    outline: 2px solid var(--accent);
    outline-offset: 1px;
  }
  button.primary {
    background: var(--accent);
    color: #ffffff;
    border-color: var(--accent);
  }
  button.primary:hover:not(:disabled) {
    background: var(--accent-hover);
    border-color: var(--accent-hover);
  }
  button.copy-accent:hover:not(:disabled) {
    border-color: var(--accent-border);
    color: var(--accent);
    background: var(--accent-soft);
  }
  button:disabled { opacity: 0.42; cursor: not-allowed; }

  /* Workspace Register & Picker */
  .register-bar {
    display: flex;
    flex-wrap: wrap;
    gap: 8px;
    align-items: center;
    background: var(--bg-2);
    border: 1px solid var(--border-1);
    border-radius: var(--radius);
    padding: 10px 12px;
    margin-bottom: 14px;
  }
  .register-bar input[type="text"] {
    flex: 1 1 240px;
    min-width: 0;
    font-family: var(--mono);
    font-size: 12px;
  }
  .picker-card {
    background: var(--bg-2);
    border: 1px solid var(--border-1);
    border-radius: var(--radius);
    padding: 18px;
    margin-bottom: 14px;
    box-shadow: var(--shadow-sm);
  }
  .picker-card h2 { margin: 0 0 6px 0; font-size: 15px; font-weight: 600; letter-spacing: -0.01em; }
  .picker-card p { margin: 0 0 14px 0; color: var(--text-2); font-size: 12.5px; }
  .picker-card .register-bar { background: var(--bg-1); padding: 8px 10px; }

  .alert-banner {
    background: var(--warn-soft);
    border: 1px solid rgba(234, 179, 8, 0.35);
    color: var(--text-1);
    border-radius: 8px;
    padding: 9px 12px;
    margin-bottom: 14px;
    font-size: 12px;
    line-height: 1.45;
    overflow-wrap: anywhere;
  }

  /* 5 Metric Cards */
  .meta-strip {
    display: grid;
    grid-template-columns: repeat(5, minmax(0, 1fr));
    gap: 10px;
    margin-bottom: 14px;
  }
  .stat-card {
    background: var(--bg-2);
    border: 1px solid var(--border-1);
    border-radius: var(--radius);
    padding: 12px 14px;
    min-width: 0;
    display: flex;
    flex-direction: column;
    justify-content: space-between;
    gap: 6px;
    box-shadow: var(--shadow-sm);
  }
  .stat-label {
    font-size: 11px;
    font-weight: 500;
    color: var(--text-2);
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 6px;
  }
  .stat-value {
    font-size: 17px;
    font-weight: 600;
    letter-spacing: -0.02em;
    line-height: 1.25;
    color: var(--text-1);
    font-variant-numeric: tabular-nums;
    overflow-wrap: anywhere;
  }
  .stat-value.mono { font-size: 14px; }
  .stat-sub {
    font-size: 11.5px;
    color: var(--text-3);
    line-height: 1.35;
    overflow-wrap: anywhere;
  }
  .progress-bar-bg {
    width: 100%;
    height: 4px;
    background: var(--bg-3);
    border-radius: 999px;
    overflow: hidden;
  }
  .progress-bar-fill {
    height: 100%;
    background: var(--accent);
    border-radius: 999px;
    transition: width 0.2s ease;
  }

  /* Tabs */
  .tabs {
    display: flex;
    gap: 4px;
    border-bottom: 1px solid var(--border-1);
    margin-bottom: 14px;
    overflow-x: auto;
    scrollbar-width: none;
  }
  .tabs::-webkit-scrollbar { display: none; }
  .tab {
    height: auto;
    border: none;
    background: transparent;
    padding: 8px 12px 9px;
    border-radius: 6px 6px 0 0;
    color: var(--text-2);
    font-size: 12.5px;
    font-weight: 500;
    border-bottom: 2px solid transparent;
    white-space: nowrap;
  }
  .tab:hover { background: var(--bg-hover); color: var(--text-1); }
  .tab.active {
    color: var(--text-1);
    font-weight: 600;
    border-bottom-color: var(--accent);
    background: transparent;
  }

  /* Overview & Panels */
  .overview-card {
    background: var(--bg-2);
    border: 1px solid var(--border-1);
    border-radius: var(--radius);
    padding: 12px 14px;
    margin-bottom: 12px;
    box-shadow: var(--shadow-sm);
  }
  .overview-head {
    display: flex;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    font-size: 12px;
    font-weight: 600;
    color: var(--text-1);
    margin-bottom: 6px;
  }
  .overview-head-badges { display: inline-flex; align-items: center; gap: 6px; flex-wrap: wrap; }
  .overview-text {
    color: var(--text-2);
    font-size: 12.5px;
    line-height: 1.55;
    overflow-wrap: anywhere;
  }

  .grid-2 {
    display: grid;
    grid-template-columns: repeat(2, minmax(0, 1fr));
    gap: 12px;
  }
  .panel {
    background: var(--bg-2);
    border: 1px solid var(--border-1);
    border-radius: var(--radius);
    overflow: hidden;
    min-width: 0;
    box-shadow: var(--shadow-sm);
  }
  .panel h3 {
    margin: 0;
    padding: 10px 14px;
    border-bottom: 1px solid var(--border-1);
    font-size: 12px;
    font-weight: 600;
    color: var(--text-1);
    display: flex;
    justify-content: space-between;
    align-items: center;
    gap: 8px;
  }
  .panel-strip {
    padding: 7px 14px;
    background: var(--bg-3);
    border-bottom: 1px solid var(--border-1);
    font-size: 11px;
    color: var(--text-2);
  }
  .section-subhead {
    font-size: 11px;
    font-weight: 600;
    color: var(--text-2);
    padding: 9px 14px 7px;
    border-top: 1px solid var(--border-1);
    border-bottom: 1px solid var(--border-1);
    background: var(--bg-3);
  }

  .list { display: flex; flex-direction: column; margin: 0; padding: 0; list-style: none; }
  .list-item {
    padding: 9px 14px;
    border-bottom: 1px solid var(--border-1);
    transition: background-color 0.12s ease;
    min-width: 0;
  }
  .list-item:last-child { border-bottom: none; }
  .list-item.clickable { cursor: pointer; }
  .list-item.clickable:hover { background: var(--bg-hover); }
  .item-title {
    font-weight: 500;
    color: var(--text-1);
    display: flex;
    align-items: flex-start;
    justify-content: space-between;
    gap: 8px;
    flex-wrap: wrap;
    min-width: 0;
  }
  .item-title > span:first-child { overflow-wrap: anywhere; word-break: break-word; min-width: 0; flex: 1 1 160px; }
  .item-badges { display: inline-flex; align-items: center; gap: 4px; flex-wrap: wrap; flex-shrink: 0; }
  .item-meta {
    font-size: 11.5px;
    color: var(--text-2);
    margin-top: 3px;
    line-height: 1.45;
    overflow-wrap: anywhere;
    word-break: break-word;
  }
  .mono { font-family: var(--mono); font-size: 11.5px; }
  code { font-family: var(--mono); font-size: 11px; background: var(--bg-3); padding: 1px 5px; border-radius: 4px; }

  /* Handoff Document */
  .handoff-toolbar {
    display: flex;
    flex-wrap: wrap;
    align-items: center;
    justify-content: space-between;
    gap: 8px;
    background: var(--bg-2);
    border: 1px solid var(--border-1);
    border-radius: var(--radius) var(--radius) 0 0;
    border-bottom: none;
    padding: 10px 14px;
  }
  .handoff-toolbar-meta { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
  .handoff-pre {
    background: var(--bg-2);
    border: 1px solid var(--border-1);
    border-radius: 0 0 var(--radius) var(--radius);
    padding: 14px 16px;
    font-family: var(--mono);
    font-size: 12px;
    line-height: 1.55;
    color: var(--text-1);
    white-space: pre-wrap;
    overflow-wrap: anywhere;
    word-break: break-word;
    max-height: 560px;
    overflow: auto;
    margin: 0;
  }

  .toast {
    position: fixed;
    bottom: 16px;
    right: 16px;
    background: var(--text-1);
    color: var(--bg-1);
    padding: 7px 13px;
    border-radius: 8px;
    font-size: 12px;
    font-weight: 500;
    box-shadow: 0 4px 14px rgba(0, 0, 0, 0.25);
    opacity: 0;
    pointer-events: none;
    transition: opacity 0.16s ease;
    z-index: 99;
    max-width: calc(100vw - 32px);
  }
  .toast.show { opacity: 1; }
  .hidden { display: none !important; }
  .empty {
    color: var(--text-3);
    font-size: 12px;
    padding: 18px 14px;
    line-height: 1.45;
  }

  /* Responsive */
  @media (max-width: 1080px) {
    .meta-strip { grid-template-columns: repeat(auto-fit, minmax(190px, 1fr)); }
  }
  @media (max-width: 780px) {
    body { padding: 12px 12px 24px; }
    .grid-2 { grid-template-columns: 1fr; }
    .actions { width: 100%; justify-content: flex-start; }
    select { max-width: 100%; flex: 1 1 200px; }
    .path-bar { padding-left: 0; }
  }
  @media (max-width: 600px) {
    .tabs { flex-wrap: wrap; overflow-x: visible; }
    .tab { padding: 6px 10px 7px; font-size: 12px; }
  }
  @media (max-width: 500px) {
    .meta-strip { grid-template-columns: 1fr; }
    select { width: 100%; }
    .actions button { flex: 1 1 auto; justify-content: center; }
  }
</style>
</head>
<body>
  <div id="app">
    <div class="header">
      <div class="header-top">
        <div class="title-wrap">
          <div class="title-row">
            <span class="brand-mark" aria-hidden="true">
              <svg class="brand-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">
                <circle cx="12" cy="12" r="9"></circle>
                <polyline points="12 7 12 12 15.5 14"></polyline>
              </svg>
            </span>
            <h1 class="project-name" id="proj-name">AgentBridge</h1>
            <span class="badge success hidden" id="active-pill"><span class="dot"></span>ACTIVE</span>
            <span class="badge accent" id="source-badge">unselected</span>
          </div>
          <div class="path-bar" id="proj-path-bar">No workspace selected</div>
        </div>
        <div class="actions">
          <select id="project-select" onchange="switchProject(this.value)" title="Select tracked project"></select>
          <button id="btn-toggle-reg" onclick="toggleRegisterBar()">+ Open Workspace</button>
          <button id="btn-sync" onclick="syncNow()" disabled>
            <svg class="btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M21 12a9 9 0 0 1-9 9m9-9a9 9 0 0 0-9-9m9 9H3"/></svg>
            Sync
          </button>
          <button id="btn-checkpoint" class="primary" onclick="createCheckpoint()" disabled>
            <svg class="btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><path d="M19 21H5a2 2 0 0 1-2-2V5a2 2 0 0 1 2-2h11l5 5v11a2 2 0 0 1-2 2z"/><polyline points="17 21 17 13 7 13 7 21"/></svg>
            Checkpoint
          </button>
          <button id="btn-copy" class="copy-accent" onclick="copyHandoff()" disabled>
            <svg class="btn-icon" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" aria-hidden="true"><rect x="9" y="9" width="13" height="13" rx="2"/><path d="M5 15H4a2 2 0 0 1-2-2V4a2 2 0 0 1 2-2h9a2 2 0 0 1 2 2v1"/></svg>
            Copy Handoff
          </button>
          <button id="btn-context" class="hidden" onclick="attachHandoffContext()">Attach to Prompt</button>
        </div>
      </div>

      <div class="header-meta">
        <div class="meta-kv-row">
          <span class="meta-kv"><span class="meta-k">Stage</span><span class="badge" id="stage-badge">—</span></span>
          <span class="meta-kv"><span class="meta-k">Completion</span><span class="badge unknown" id="hdr-completion">UNKNOWN</span></span>
          <span class="meta-kv"><span class="meta-k">Agent</span><span class="badge" id="model-badge">agent: unknown</span></span>
          <span class="meta-kv"><span class="meta-k">Git</span><span class="badge" id="git-badge">git: unknown</span></span>
          <span class="meta-kv"><span class="meta-k">Checkpoint</span><span class="badge mono" id="hdr-checkpoint">None</span></span>
        </div>
        <div class="subtitle" id="proj-activity">Select a tracked project or register a workspace folder below.</div>
      </div>
    </div>

    <div id="register-bar" class="register-bar hidden">
      <input id="manual-ws-input" type="text" placeholder="Enter full workspace path (e.g. D:\Projects\my-app)" />
      <button class="primary" onclick="registerManualWorkspace()">Track &amp; Open</button>
      <button onclick="toggleRegisterBar(false)">Cancel</button>
    </div>

    <div id="selection-view" class="hidden">
      <div class="picker-card">
        <h2>Select a Project Workspace to Track</h2>
        <p id="selection-reason">
          Antigravity's global sidebar/pane did not automatically pass the currently focused window's workspace path.
          Choose a previously registered project below or enter a workspace folder path manually.
        </p>
        <div class="register-bar">
          <input id="picker-ws-input" type="text" placeholder="Enter full workspace path (e.g. D:\Courses\My-Journey\Projects\NEXA)" />
          <button class="primary" onclick="registerManualWorkspace('picker-ws-input')">Register &amp; Track</button>
        </div>
        <ul class="list" id="picker-project-list"></ul>
      </div>
    </div>

    <div id="dashboard-body" class="hidden">
      <div id="interrupt-banner" class="alert-banner hidden"></div>

      <div class="meta-strip">
        <div class="stat-card">
          <div class="stat-label"><span>Task Queue Progress</span><span class="badge unknown" id="prog-prov">unknown</span></div>
          <div class="stat-value" id="progress-val">No tasks recorded</div>
          <div class="progress-bar-bg"><div class="progress-bar-fill" id="progress-bar" style="width:0%"></div></div>
          <div class="stat-sub" id="progress-sub">0 tasks in queue</div>
        </div>
        <div class="stat-card">
          <div class="stat-label"><span>Overall Project Completion</span><span class="badge unknown" id="overall-prov">unknown</span></div>
          <div class="stat-value" id="overall-val">UNKNOWN</div>
          <div class="progress-bar-bg"><div class="progress-bar-fill" id="overall-bar" style="width:0%;background:var(--success)"></div></div>
          <div class="stat-sub" id="overall-sub">Not derived from task queue</div>
        </div>
        <div class="stat-card">
          <div class="stat-label"><span>Current Task</span><span class="badge unknown" id="task-prov">unknown</span></div>
          <div class="stat-value" id="current-task-val">None active</div>
          <div class="stat-sub" id="current-task-sub">No active task assigned</div>
        </div>
        <div class="stat-card">
          <div class="stat-label"><span>Latest Checkpoint</span><span class="badge success">verified</span></div>
          <div class="stat-value mono" id="checkpoint-val">None</div>
          <div class="stat-sub" id="checkpoint-sub">No snapshot yet</div>
        </div>
        <div class="stat-card">
          <div class="stat-label"><span>Last Synchronized</span><span class="badge accent">external</span></div>
          <div class="stat-value mono" id="sync-val">—</div>
          <div class="stat-sub" id="files-sub">0 files tracked</div>
        </div>
      </div>

      <div class="tabs">
        <button class="tab active" data-tab="overview" onclick="switchTab('overview')">Overview</button>
        <button class="tab" data-tab="handoff" onclick="switchTab('handoff')">Handoff Document</button>
        <button class="tab" data-tab="structure" onclick="switchTab('structure')">Structure, Git &amp; Stack</button>
        <button class="tab" data-tab="activity" onclick="switchTab('activity')">Activity &amp; Decisions</button>
      </div>

      <div id="tab-overview">
        <div class="overview-card">
          <div class="overview-head">
            <span>Project Overview</span>
            <span class="overview-head-badges" id="proj-overview-meta"></span>
          </div>
          <div class="overview-text" id="proj-overview-text">No overview loaded.</div>
        </div>
        <div class="grid-2">
          <div class="panel">
            <h3><span>Current &amp; Pending Tasks</span><span class="badge" id="pending-count">0</span></h3>
            <div class="panel-strip" id="tasks-cat-summary">Development: 0 · Testing: 0 · Maintenance: 0 · Unclassified: 0</div>
            <ul class="list" id="tasks-active-list"></ul>
          </div>
          <div class="panel">
            <h3><span>Completed Tasks</span><span class="badge success" id="completed-count">0</span></h3>
            <ul class="list" id="tasks-completed-list"></ul>
          </div>
          <div class="panel">
            <h3><span>Recently Modified Files</span><span class="badge" id="recent-files-count">0</span></h3>
            <ul class="list" id="recent-files-list"></ul>
          </div>
          <div class="panel">
            <h3><span>Next Steps &amp; Blockers</span><span class="badge warn" id="issues-count">0 open</span></h3>
            <ul class="list" id="next-steps-list"></ul>
          </div>
          <div class="panel">
            <h3><span>Recent Decisions &amp; Issues</span><span class="badge" id="decisions-count">0 decisions</span></h3>
            <ul class="list" id="overview-decisions-list"></ul>
          </div>
          <div class="panel">
            <h3><span>Project Statistics</span><span class="badge accent" id="stats-projects-count">0 projects</span></h3>
            <ul class="list" id="overview-stats-list"></ul>
          </div>
        </div>
      </div>

      <div id="tab-handoff" class="hidden">
        <div class="handoff-toolbar">
          <div class="handoff-toolbar-meta">
            <strong>Complete Agent Handoff Document</strong>
            <span class="badge" id="handoff-stats">0 lines · 0 chars</span>
            <span class="badge success hidden" id="copy-status-pill">Copied</span>
          </div>
          <button id="btn-copy-tab" class="primary" onclick="copyHandoff()">Copy Complete Handoff</button>
        </div>
        <pre class="handoff-pre" id="handoff-text">Loading handoff document...</pre>
      </div>

      <div id="tab-structure" class="hidden">
        <div class="grid-2">
          <div class="panel">
            <h3><span>Stack, Commands &amp; Git</span></h3>
            <div id="tech-stack-body"></div>
          </div>
          <div class="panel">
            <h3><span>Key Source Files &amp; Folders</span></h3>
            <div id="key-files-wrap"></div>
            <div class="section-subhead">Folders &amp; Component Roles</div>
            <ul class="list" id="dirs-list"></ul>
          </div>
        </div>
      </div>

      <div id="tab-activity" class="hidden">
        <div class="grid-2">
          <div class="panel">
            <h3><span>Recent Agent &amp; Watcher Activity</span></h3>
            <ul class="list" id="activity-list"></ul>
          </div>
          <div class="panel">
            <h3><span>Technical Decisions &amp; Limitations</span></h3>
            <ul class="list" id="decisions-list"></ul>
          </div>
        </div>
      </div>
    </div>
  </div>
  <div class="toast" id="toast"></div>

<script>
(function() {
  const isIframe = window.parent && window.parent !== window;
  let stateData = null;
  let activeWorkspacePath = null;
  let hostCapabilities = {};
  let rpcNextId = 1;
  let pollInFlight = false;
  let lastRenderedSig = "";
  const pendingRpc = new Map();

  function computeStateSig(d) {
    if (!d) return "";
    const p = d.project || {};
    const s = d.agent_session || {};
    const cp = d.latest_checkpoint || {};
    const st = d.structure_stats || {};
    const t = d.tasks || {};
    const regLen = (d.projects_registry || []).length;
    return [
      d.needs_workspace_selection ? "1" : "0",
      p.id || "",
      s.last_sync_at || "",
      s.operations_completed || 0,
      cp.id || "",
      st.total_files || 0,
      t.current ? (t.current.title || "") : "",
      (t.completed || []).length,
      (t.pending || []).length,
      (d.errors_and_issues || []).length,
      (d.interrupted_operations || []).length,
      (d.decisions || []).length,
      (d.next_steps || []).length,
      (d.handoff_markdown || "").length,
      regLen
    ].join("|");
  }

  function esc(str) {
    return String(str ?? "").replace(/[&<>"']/g, c => ({
      "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;"
    }[c]));
  }

  function provBadge(prov) {
    const p = (prov || "unknown").toLowerCase();
    const cls = p === "verified" ? "success" : (p === "inferred" ? "warn" : "unknown");
    return `<span class="badge ${cls}">${esc(p)}</span>`;
  }

  function provClass(prov) {
    const p = (prov || "unknown").toLowerCase();
    return p === "verified" ? "success" : (p === "inferred" ? "warn" : "unknown");
  }

  function sourceLabel(src) {
    const map = {
      selected_project: "selected project",
      explicit_argument: "agent workspace",
      explicit_env: "workspace env",
      unselected: "no workspace selected"
    };
    return map[src] || src || "unknown";
  }

  function fmtTime(iso) {
    if (!iso) return "—";
    try {
      const d = new Date(iso);
      if (isNaN(d.getTime())) return iso;
      return d.toLocaleString(undefined, { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit", second: "2-digit" });
    } catch { return iso; }
  }

  let toastTimer = null;
  function showToast(msg, durationMs) {
    const el = document.getElementById("toast");
    el.textContent = msg;
    el.classList.add("show");
    if (toastTimer) clearTimeout(toastTimer);
    toastTimer = setTimeout(() => el.classList.remove("show"), durationMs || 2400);
  }

  function applyTheme(ctx) {
    if (!ctx) return;
    if (ctx.theme) document.documentElement.setAttribute("data-theme", ctx.theme);
    if (ctx.styles && ctx.styles.variables) {
      const root = document.documentElement.style;
      for (const [k, v] of Object.entries(ctx.styles.variables)) {
        if (typeof v === "string") root.setProperty(k, v);
      }
    }
  }

  function sendRpcRequest(method, params) {
    return new Promise((resolve, reject) => {
      const id = rpcNextId++;
      pendingRpc.set(id, { resolve, reject });
      window.parent.postMessage({ jsonrpc: "2.0", id, method, params: params || {} }, "*");
      setTimeout(() => {
        if (pendingRpc.has(id)) {
          pendingRpc.delete(id);
          reject(new Error("RPC timeout: " + method));
        }
      }, 15000);
    });
  }

  function sendRpcNotification(method, params) {
    window.parent.postMessage({ jsonrpc: "2.0", method, params: params || {} }, "*");
  }

  if (isIframe) {
    window.addEventListener("message", (ev) => {
      const msg = ev.data;
      if (!msg || typeof msg !== "object" || msg.jsonrpc !== "2.0") return;

      if (msg.id !== undefined && (msg.result !== undefined || msg.error !== undefined)) {
        const entry = pendingRpc.get(msg.id);
        if (entry) {
          pendingRpc.delete(msg.id);
          if (msg.error) entry.reject(msg.error);
          else entry.resolve(msg.result);
        }
        return;
      }

      if (msg.id !== undefined && msg.method === "ping") {
        window.parent.postMessage({ jsonrpc: "2.0", id: msg.id, result: {} }, "*");
        return;
      }

      if (msg.method === "ui/notifications/tool-result") {
        const sc = msg.params && msg.params.structuredContent;
        if (sc) renderState(sc);
      } else if (msg.method === "ui/notifications/host-context-changed") {
        applyTheme(msg.params);
      }
    });

    sendRpcRequest("ui/initialize", {
      appInfo: { name: "AgentBridge", version: "2.2.0" },
      appCapabilities: {},
      protocolVersion: "2026-01-26"
    }).then((res) => {
      hostCapabilities = (res && res.hostCapabilities) || {};
      applyTheme(res && res.hostContext);
      sendRpcNotification("ui/notifications/initialized", {});
      if (hostCapabilities.updateModelContext) {
        document.getElementById("btn-context").classList.remove("hidden");
      }
      return callServerOrHttp("app_get_dashboard_data", {});
    }).then((res) => {
      if (res && res.structuredContent) {
        lastRenderedSig = computeStateSig(res.structuredContent);
        renderState(res.structuredContent);
      }
    }).catch(() => {});

    setInterval(() => {
      if (pollInFlight) return;
      if (typeof document.visibilityState === "string" && document.visibilityState !== "visible") return;
      pollInFlight = true;
      callServerOrHttp("app_get_dashboard_data", {}).then((res) => {
        const sc = res && res.structuredContent;
        if (sc) {
          const sig = computeStateSig(sc);
          if (sig !== lastRenderedSig) {
            lastRenderedSig = sig;
            renderState(sc);
          }
        }
      }).catch(() => {}).finally(() => {
        pollInFlight = false;
      });
    }, 4000);

    const ro = new ResizeObserver(() => {
      const h = Math.min(820, Math.max(240, document.body.scrollHeight + 24));
      sendRpcNotification("ui/notifications/size-changed", { height: h });
    });
    ro.observe(document.body);
  } else {
    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: light)").matches) {
      document.documentElement.setAttribute("data-theme", "light");
    }
    fetch("/api/state").then(r => r.json()).then(d => window.renderState(d)).catch(() => {});
    setInterval(() => {
      const q = activeWorkspacePath ? `?workspace=${encodeURIComponent(activeWorkspacePath)}` : "";
      fetch("/api/state" + q).then(r => r.json()).then(d => window.renderState(d)).catch(() => {});
    }, 4000);
  }

  async function callServerOrHttp(toolName, args) {
    const payloadArgs = { ...(args || {}) };
    if (
      activeWorkspacePath &&
      !payloadArgs.workspace_path &&
      toolName !== "app_select_project" &&
      toolName !== "app_register_project"
    ) {
      payloadArgs.workspace_path = activeWorkspacePath;
    }
    if (isIframe) {
      return await sendRpcRequest("tools/call", { name: toolName, arguments: payloadArgs });
    }
    const resp = await fetch("/api/action", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({ tool: toolName, arguments: payloadArgs })
    });
    return { structuredContent: await resp.json() };
  }

  window.toggleRegisterBar = function(force) {
    const bar = document.getElementById("register-bar");
    const show = force !== undefined ? force : bar.classList.contains("hidden");
    bar.classList.toggle("hidden", !show);
    if (show) document.getElementById("manual-ws-input").focus();
  };

  window.registerManualWorkspace = async function(inputId) {
    const el = document.getElementById(inputId || "manual-ws-input");
    const rawPath = (el.value || "").trim();
    if (!rawPath) {
      showToast("Enter a workspace directory path");
      return;
    }
    try {
      const res = await callServerOrHttp("app_register_project", { workspace_path: rawPath });
      const sc = res && res.structuredContent;
      if (sc && sc.selection_error) {
        showToast(sc.selection_error);
        return;
      }
      if (sc && sc.project) {
        el.value = "";
        toggleRegisterBar(false);
        renderState(sc);
        showToast("Tracking workspace: " + sc.project.name);
      } else {
        showToast("Could not register workspace path");
      }
    } catch { showToast("Invalid or inaccessible workspace path"); }
  };

  window.switchProject = async function(wsPath) {
    if (!wsPath) return;
    try {
      const res = await callServerOrHttp("app_select_project", { workspace_path: wsPath });
      if (res && res.structuredContent) {
        renderState(res.structuredContent);
        if (res.structuredContent.project) {
          showToast("Switched to " + res.structuredContent.project.name);
        }
      }
    } catch { showToast("Could not switch project"); }
  };

  window.switchTab = function(name) {
    document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.tab === name));
    ["overview", "handoff", "structure", "activity"].forEach(id => {
      document.getElementById("tab-" + id).classList.toggle("hidden", id !== name);
    });
  };

  window.syncNow = async function() {
    if (!activeWorkspacePath) {
      showToast("Select or register a workspace first");
      return;
    }
    try {
      const res = await callServerOrHttp("app_trigger_sync", { workspace_path: activeWorkspacePath });
      if (res && res.structuredContent) renderState(res.structuredContent);
      showToast("Incremental sync complete");
    } catch { showToast("Sync failed"); }
  };

  window.createCheckpoint = async function() {
    if (!activeWorkspacePath) {
      showToast("Select or register a workspace first");
      return;
    }
    try {
      const res = await callServerOrHttp("app_create_checkpoint", {
        workspace_path: activeWorkspacePath,
        label: "Manual Dashboard Checkpoint"
      });
      if (res && res.structuredContent) renderState(res.structuredContent);
      showToast("Checkpoint saved externally & HANDOFF.md updated");
    } catch { showToast("Checkpoint failed"); }
  };

  function tryExecCommandCopy(text) {
    if (!document || typeof document.createElement !== "function" || typeof document.execCommand !== "function") {
      return false;
    }
    const ta = document.createElement("textarea");
    ta.value = text;
    ta.setAttribute("readonly", "");
    ta.style.position = "fixed";
    ta.style.left = "-9999px";
    ta.style.top = "0";
    ta.style.opacity = "0";
    document.body.appendChild(ta);
    try {
      if (typeof ta.focus === "function") ta.focus();
      if (typeof ta.select === "function") ta.select();
      if (typeof ta.setSelectionRange === "function") ta.setSelectionRange(0, text.length);
      return Boolean(document.execCommand("copy"));
    } catch {
      return false;
    } finally {
      if (ta.parentNode && typeof ta.parentNode.removeChild === "function") {
        ta.parentNode.removeChild(ta);
      } else if (typeof ta.remove === "function") {
        ta.remove();
      }
    }
  }

  function revealAndSelectHandoff(text) {
    const bodyEl = document.getElementById("dashboard-body");
    if (bodyEl) bodyEl.classList.remove("hidden");
    window.switchTab("handoff");
    const preEl = document.getElementById("handoff-text");
    if (!preEl) return false;
    if (preEl.textContent !== text) {
      preEl.textContent = text;
    }
    if (typeof preEl.scrollIntoView === "function") {
      preEl.scrollIntoView({ block: "nearest" });
    }
    try {
      if (typeof window.getSelection === "function" && typeof document.createRange === "function") {
        const range = document.createRange();
        range.selectNodeContents(preEl);
        const sel = window.getSelection();
        if (sel) {
          sel.removeAllRanges();
          sel.addRange(range);
          return true;
        }
      }
    } catch {}
    return false;
  }

  function setCopyStatus(text, isSuccess) {
    const pill = document.getElementById("copy-status-pill");
    if (!pill) return;
    pill.textContent = text;
    pill.className = "badge " + (isSuccess ? "success" : "warn");
    pill.classList.remove("hidden");
  }

  window.copyHandoff = async function() {
    const md = String((stateData && stateData.handoff_markdown) || "");
    if (!md.trim()) {
      setCopyStatus("Empty handoff", false);
      showToast("No handoff content available to copy");
      return false;
    }

    try {
      if (navigator && navigator.clipboard && typeof navigator.clipboard.writeText === "function") {
        await navigator.clipboard.writeText(md);
        setCopyStatus(`Copied (${md.length} chars)`, true);
        showToast("HANDOFF.md copied to clipboard");
        return true;
      }
    } catch {}

    if (tryExecCommandCopy(md)) {
      setCopyStatus(`Copied (${md.length} chars)`, true);
      showToast("HANDOFF.md copied to clipboard");
      return true;
    }

    revealAndSelectHandoff(md);
    setCopyStatus("Selected for Ctrl+C", false);
    showToast("Auto-copy blocked — Handoff selected below, press Ctrl+C to copy", 4000);
    return false;
  };

  window.attachHandoffContext = async function() {
    if (!isIframe || !stateData) return;
    try {
      await sendRpcRequest("ui/update-model-context", {
        content: [{ type: "text", text: stateData.handoff_markdown || "" }]
      });
      showToast("Handoff attached to your next prompt");
    } catch { showToast("Could not attach context on this surface"); }
  };

  function renderProjectDropdown(regList, currentRoot) {
    const sel = document.getElementById("project-select");
    const placeholder = `<option value="" ${!currentRoot ? "selected" : ""}>-- Select tracked project (${regList.length}) --</option>`;
    const options = regList.map(p =>
      `<option value="${esc(p.root_path)}" ${p.root_path === currentRoot ? "selected" : ""}>${esc(p.name)} — ${esc(p.root_path)}</option>`
    ).join("");
    sel.innerHTML = placeholder + options;
  }

  window.renderState = function(data) {
    if (!data) return;
    stateData = data;
    const regList = data.projects_registry || [];
    const proj = data.project || null;

    if (data.needs_workspace_selection || !proj) {
      activeWorkspacePath = null;
      renderProjectDropdown(regList, null);
      document.getElementById("proj-name").textContent = "AgentBridge";
      const activePill = document.getElementById("active-pill");
      if (activePill) activePill.classList.add("hidden");
      document.getElementById("source-badge").textContent = "unselected";
      document.getElementById("source-badge").className = "badge warn";
      document.getElementById("stage-badge").textContent = "—";
      document.getElementById("stage-badge").className = "badge unknown";
      const hdrCompEl = document.getElementById("hdr-completion");
      if (hdrCompEl) {
        hdrCompEl.textContent = "UNKNOWN";
        hdrCompEl.className = "badge unknown";
      }
      document.getElementById("model-badge").textContent = "agent: unknown";
      document.getElementById("git-badge").textContent = "git: unknown";
      document.getElementById("git-badge").className = "badge unknown";
      const hdrCpEl = document.getElementById("hdr-checkpoint");
      if (hdrCpEl) hdrCpEl.textContent = "None";
      document.getElementById("proj-path-bar").textContent = "No workspace selected";
      document.getElementById("proj-activity").textContent =
        data.selection_error || "Select a tracked project or register a workspace folder below.";

      document.getElementById("btn-sync").disabled = true;
      document.getElementById("btn-checkpoint").disabled = true;
      document.getElementById("btn-copy").disabled = true;
      document.getElementById("dashboard-body").classList.add("hidden");
      document.getElementById("selection-view").classList.remove("hidden");

      const pickerList = document.getElementById("picker-project-list");
      pickerList.innerHTML = regList.length
        ? regList.map(p => `
            <li class="list-item clickable" onclick="switchProject('${esc(p.root_path).replace(/'/g, "\\'")}')">
              <div class="item-title"><span>${esc(p.name)}</span><span class="item-badges"><span class="badge accent">Open</span></span></div>
              <div class="item-meta mono">${esc(p.root_path)} · Last active: ${fmtTime(p.last_active_at)}</div>
            </li>`).join("")
        : `<li class="empty">No projects registered yet. Enter a folder path above to start tracking.</li>`;
      return;
    }

    activeWorkspacePath = proj.root_path || null;
    document.getElementById("selection-view").classList.add("hidden");
    document.getElementById("dashboard-body").classList.remove("hidden");
    document.getElementById("btn-sync").disabled = false;
    document.getElementById("btn-checkpoint").disabled = false;
    document.getElementById("btn-copy").disabled = false;
    const btnCopyTab = document.getElementById("btn-copy-tab");
    if (btnCopyTab) btnCopyTab.disabled = false;
    const activePill = document.getElementById("active-pill");
    if (activePill) activePill.classList.remove("hidden");

    renderProjectDropdown(regList, proj.root_path);

    const prog = data.progress || { percent: 0, completed: 0, in_progress: 0, pending: 0, total: 0, provenance: "unknown" };
    const tasks = data.tasks || {};
    const session = data.agent_session || {};
    const cp = data.latest_checkpoint;
    const stats = data.structure_stats || {};
    const git = data.git || {};

    document.getElementById("proj-name").textContent = proj.name || "Untitled Project";
    const srcBadge = document.getElementById("source-badge");
    srcBadge.textContent = sourceLabel(data.workspace_source);
    srcBadge.className = "badge accent";

    const stageEl = document.getElementById("stage-badge");
    const stageProv = (data.development_stage_provenance || "unknown").toLowerCase();
    stageEl.textContent = `${data.development_stage || "UNKNOWN"} (${stageProv})`;
    stageEl.className = "badge " + provClass(stageProv);

    document.getElementById("model-badge").textContent = session.current_model || "unknown";

    const gitBadge = document.getElementById("git-badge");
    if (git.available) {
      const cliNote = git.cli_available ? "" : " (no CLI)";
      gitBadge.textContent = `${git.branch || "detected"}${cliNote}`;
      gitBadge.className = git.cli_available
        ? (git.working_tree_status === "dirty" ? "badge warn" : "badge success")
        : "badge accent";
    } else {
      gitBadge.textContent = "none";
      gitBadge.className = "badge unknown";
    }

    const hdrCpEl = document.getElementById("hdr-checkpoint");
    if (hdrCpEl) hdrCpEl.textContent = cp ? cp.id : "None";

    document.getElementById("proj-path-bar").textContent = proj.root_path || "Unknown";
    document.getElementById("proj-activity").textContent =
      (session.last_activity_summary || "Idle") +
      (session.last_termination_reason ? " · Last stop: " + session.last_termination_reason : "");

    const interrupted = data.interrupted_operations || [];
    const banner = document.getElementById("interrupt-banner");
    if (interrupted.length) {
      const latest = interrupted[interrupted.length - 1];
      const st = latest.status || "";
      const heading = st === "command_still_running"
        ? "Background Command Active:"
        : (st === "session_ended_command_unverified"
          ? "Session Interrupted (Command Status Unverified):"
          : (st === "command_completed_after_session_end"
            ? "Completed After Session Exit:"
            : (st === "command_failed"
              ? "Command Failed After Session Exit:"
              : "Interrupted Operation Recovered:")));
      banner.classList.remove("hidden");
      banner.innerHTML = `<strong>${heading}</strong> <code>${esc(latest.command || latest.tool_name)}</code> ${latest.target_file ? `on <code>${esc(latest.target_file)}</code>` : ""} — ${esc(latest.recovery_note)}`;
    } else {
      banner.classList.add("hidden");
    }

    const hasTasks = Boolean(prog.has_tasks);
    document.getElementById("progress-val").textContent = hasTasks ? (prog.percent + "%") : "No tasks recorded";
    const progProvEl = document.getElementById("prog-prov");
    progProvEl.textContent = prog.provenance || "unknown";
    progProvEl.className = "badge " + provClass(prog.provenance);
    document.getElementById("progress-bar").style.width = (hasTasks && prog.percent != null ? prog.percent : 0) + "%";
    document.getElementById("progress-sub").textContent = hasTasks
      ? `${prog.completed} done · ${prog.in_progress} active · ${prog.pending} pending`
      : `${stats.total_files || 0} files indexed · task backlog empty`;

    const overallEl = document.getElementById("overall-val");
    const overallProvEl = document.getElementById("overall-prov");
    const overallBarEl = document.getElementById("overall-bar");
    const overallSubEl = document.getElementById("overall-sub");
    const hasOverall = prog.overall_project_percent != null;
    const overallText = hasOverall ? (prog.overall_project_percent + "%") : "UNKNOWN";
    const overallProv = prog.overall_project_provenance || "unknown";
    if (overallEl) overallEl.textContent = overallText;
    if (overallProvEl) {
      overallProvEl.textContent = overallProv;
      overallProvEl.className = "badge " + (overallProv === "verified" ? "success" : (overallProv === "inferred" ? "accent" : "unknown"));
    }
    const hdrCompEl = document.getElementById("hdr-completion");
    if (hdrCompEl) {
      hdrCompEl.textContent = `${overallText} (${overallProv})`;
      hdrCompEl.className = "badge " + (overallProv === "verified" ? "success" : (overallProv === "inferred" ? "accent" : "unknown"));
    }
    if (overallBarEl) overallBarEl.style.width = (hasOverall ? prog.overall_project_percent : 0) + "%";
    if (overallSubEl) {
      overallSubEl.textContent = hasOverall
        ? `${prog.completed_objectives || 0}/${prog.total_objectives || 0} objectives supported by evidence`
        : ((prog.total_objectives || 0) > 0
          ? `${prog.total_objectives} objective(s) · awaiting verified evidence`
          : "Not derived from task queue");
    }

    function taskCatBadge(rawCat) {
      const c = String(rawCat || "").trim().toLowerCase();
      if (c === "development") return '<span class="badge accent">Development</span>';
      if (c === "testing") return '<span class="badge success">Testing</span>';
      if (c === "maintenance") return '<span class="badge warn">Maintenance</span>';
      return '<span class="badge">Unclassified</span>';
    }

    const ovText = proj.overview || "No README or manifest description found; project overview is unknown.";
    const ovSrc = proj.overview_source && proj.overview_source !== "none"
      ? `<span class="badge">source: ${esc(proj.overview_source)}</span>`
      : "";
    const ovMetaEl = document.getElementById("proj-overview-meta");
    if (ovMetaEl) ovMetaEl.innerHTML = `${ovSrc} ${provBadge(proj.overview_provenance)}`;
    const ovTextEl = document.getElementById("proj-overview-text");
    if (ovTextEl) ovTextEl.textContent = ovText;

    const cur = tasks.current;
    document.getElementById("current-task-val").textContent = cur ? cur.title : "None active";
    const taskProvEl = document.getElementById("task-prov");
    taskProvEl.textContent = cur ? (cur.provenance || "verified") : "unknown";
    taskProvEl.className = "badge " + provClass(cur ? (cur.provenance || "verified") : "unknown");
    document.getElementById("current-task-sub").textContent = cur
      ? (cur.notes || cur.objective || `${(cur.files_touched || []).length} files linked`)
      : "No explicit active task";

    document.getElementById("checkpoint-val").textContent = cp ? cp.id : "None";
    document.getElementById("checkpoint-sub").textContent = cp ? `${cp.label} · ${fmtTime(cp.timestamp)}` : "No snapshot yet";

    document.getElementById("sync-val").textContent = fmtTime(session.last_sync_at);
    document.getElementById("files-sub").textContent = `${stats.total_files || 0} files · ${stats.total_lines || 0} lines`;

    const catCounts = prog.category_counts || {};
    const catSummaryEl = document.getElementById("tasks-cat-summary");
    if (catSummaryEl) {
      catSummaryEl.textContent =
        `Development: ${catCounts.development || 0} · Testing: ${catCounts.testing || 0} · ` +
        `Maintenance: ${catCounts.maintenance || 0} · Unclassified: ${catCounts.unclassified || 0}`;
    }

    const activeList = document.getElementById("tasks-active-list");
    const pending = tasks.pending || [];
    document.getElementById("pending-count").textContent = (cur ? 1 : 0) + pending.length;
    const activeItems = [];
    if (cur) {
      activeItems.push(`<li class="list-item"><div class="item-title"><span>${esc(cur.title)}</span><span class="item-badges">${taskCatBadge(cur.category)} <span class="badge accent">IN PROGRESS</span></span></div><div class="item-meta">${esc(cur.objective || cur.notes || "")}</div></li>`);
    }
    for (const p of pending.slice(0, 10)) {
      activeItems.push(`<li class="list-item"><div class="item-title"><span>${esc(p.title)}</span><span class="item-badges">${taskCatBadge(p.category)} <span class="badge">${esc(p.priority || "medium")}</span></span></div>${p.details ? `<div class="item-meta">${esc(p.details)}</div>` : ""}</li>`);
    }
    activeList.innerHTML = activeItems.length ? activeItems.join("") : `<li class="empty">No active or pending tasks recorded.</li>`;

    const completed = tasks.completed || [];
    document.getElementById("completed-count").textContent = completed.length;
    document.getElementById("tasks-completed-list").innerHTML = completed.length
      ? [...completed].reverse().slice(0, 10).map(t => `<li class="list-item"><div class="item-title"><span>${esc(t.title)}</span><span class="item-badges">${taskCatBadge(t.category)} <span class="badge success">DONE</span></span></div><div class="item-meta">${esc(t.summary || "")} · ${fmtTime(t.completed_at)}</div></li>`).join("")
      : `<li class="empty">No completed tasks recorded yet.</li>`;

    const recentFiles = data.recent_files || [];
    document.getElementById("recent-files-count").textContent = recentFiles.length;
    document.getElementById("recent-files-list").innerHTML = recentFiles.length
      ? recentFiles.slice(0, 10).map(f => `<li class="list-item"><div class="item-title"><span class="mono">${esc(f.path)}</span><span class="item-badges"><span class="badge">${esc(f.action)}</span> ${provBadge(f.provenance)}</span></div><div class="item-meta">${esc(f.summary || "")} · ${esc(f.source || "sync")} · ${fmtTime(f.timestamp)}</div></li>`).join("")
      : `<li class="empty">No modified files tracked yet.</li>`;

    const openIssues = (data.errors_and_issues || []).filter(i => i.status !== "resolved" && i.category !== "external_limit" && i.category !== "external_integration");
    document.getElementById("issues-count").textContent = `${openIssues.length} open`;
    document.getElementById("issues-count").className = "badge " + (openIssues.length ? "danger" : "success");
    const nsItems = [];
    for (const iss of openIssues.slice(0, 5)) {
      nsItems.push(`<li class="list-item"><div class="item-title"><span>${esc(iss.title)}</span><span class="item-badges"><span class="badge danger">BLOCKER</span></span></div><div class="item-meta">${esc(iss.details || "")}</div></li>`);
    }
    for (const [idx, ns] of (data.next_steps || []).slice(0, 6).entries()) {
      nsItems.push(`<li class="list-item"><div class="item-title"><span>${idx + 1}. ${esc(ns.step)}</span><span class="item-badges">${provBadge(ns.provenance)}</span></div>${ns.rationale ? `<div class="item-meta">${esc(ns.rationale)}</div>` : ""}</li>`);
    }
    document.getElementById("next-steps-list").innerHTML = nsItems.length ? nsItems.join("") : `<li class="empty">No open blockers or queued next steps.</li>`;

    const mdText = data.handoff_markdown || "";
    document.getElementById("handoff-text").textContent = mdText;
    const hsEl = document.getElementById("handoff-stats");
    if (hsEl) {
      const lnCount = mdText ? mdText.split(/\r?\n/).length : 0;
      hsEl.textContent = `${lnCount} lines · ${mdText.length} chars`;
    }

    const decsList = data.decisions || [];
    const allIssues = data.errors_and_issues || [];
    const decCountEl = document.getElementById("decisions-count");
    if (decCountEl) decCountEl.textContent = `${decsList.length} decisions · ${openIssues.length} open`;
    const ovDecEl = document.getElementById("overview-decisions-list");
    if (ovDecEl) {
      const ovDecItems = [];
      for (const iss of allIssues.slice(-3).reverse()) {
        const isRes = iss.status === "resolved";
        const isExt = !isRes && iss.category === "external_limit";
        const isInteg = !isRes && iss.category === "external_integration";
        const badgeCls = isRes ? "success" : ((isExt || isInteg) ? "warn" : "danger");
        const badgeTxt = isRes ? "RESOLVED" : (isExt ? "LIMIT" : (isInteg ? "EXT INFRA" : "ISSUE"));
        ovDecItems.push(`<li class="list-item"><div class="item-title"><span>${esc(iss.title)}</span><span class="item-badges"><span class="badge ${badgeCls}">${badgeTxt}</span></span></div><div class="item-meta">${esc(isRes ? (iss.resolution || iss.details || "") : (iss.details || ""))}</div></li>`);
      }
      for (const d of [...decsList].reverse().slice(0, 4)) {
        ovDecItems.push(`<li class="list-item"><div class="item-title"><span>${esc(d.title)}</span><span class="item-badges">${provBadge("verified")}</span></div><div class="item-meta">${esc(d.rationale || "")}</div></li>`);
      }
      ovDecEl.innerHTML = ovDecItems.length ? ovDecItems.join("") : `<li class="empty">No technical decisions or issues recorded yet.</li>`;
    }

    const spCountEl = document.getElementById("stats-projects-count");
    if (spCountEl) spCountEl.textContent = `${regList.length} tracked project${regList.length === 1 ? "" : "s"}`;
    const ovStatsEl = document.getElementById("overview-stats-list");
    if (ovStatsEl) {
      const byLang = Object.entries(stats.by_language || {}).slice(0, 4).map(([k, v]) => `${k}: ${v}`).join(" · ");
      const sessionOps = session.operations_completed || 0;
      const otherProjects = regList.filter(p => p.root_path !== proj.root_path).slice(0, 3);
      ovStatsEl.innerHTML = `
        <li class="list-item"><div class="item-title"><span>Indexed Footprint</span><span class="item-badges">${provBadge("verified")}</span></div><div class="item-meta">${stats.total_files || 0} files · ${stats.total_dirs || 0} folders · ${stats.total_lines || 0} lines</div>${byLang ? `<div class="item-meta">${esc(byLang)}</div>` : ""}</li>
        <li class="list-item"><div class="item-title"><span>Session Operations</span><span class="item-badges">${provBadge("verified")}</span></div><div class="item-meta">${sessionOps} recorded events · ${(data.objectives || []).length} explicit objectives</div></li>
        ${otherProjects.length ? `<li class="list-item"><div class="item-title"><span>Other Registered Workspaces</span><span class="item-badges"><span class="badge">${regList.length} total</span></span></div><div class="item-meta">${otherProjects.map(p => `<span class="mono">${esc(p.name)}</span>`).join(", ")}</div></li>` : ""}`;
    }

    const ts = data.tech_stack || {};
    let gitHtml = "";
    if (git.available) {
      const wtBadge = provBadge(git.working_tree_provenance || (git.cli_available ? "verified" : "unknown"));
      const wtText = git.cli_available
        ? `${esc(git.working_tree_status || "clean")} (staged: ${(git.staged_files || []).length}, modified: ${(git.modified_files || []).length}, untracked: ${(git.untracked_files || []).length})`
        : esc(git.working_tree_reason || "Unknown without Git CLI");
      const nestMeta = git.is_nested ? ` · Subpath: <code>${esc(git.project_rel_path)}</code>` : "";
      const commitMeta = git.head_commit ? ` @ <code>${esc(git.head_commit)}</code>` : "";
      gitHtml = `
        <div class="list-item"><div class="item-title"><span>Git Repository</span><span class="item-badges">${provBadge("verified")}</span></div>
          <div class="item-meta">Root: <span class="mono">${esc(git.repo_root || "")}</span>${nestMeta}</div>
          <div class="item-meta">Branch: <code>${esc(git.branch || "unknown")}</code>${commitMeta} · CLI: ${git.cli_available ? "available" : "unavailable"}</div>
        </div>
        <div class="list-item"><div class="item-title"><span>Working-Tree Status</span><span class="item-badges">${wtBadge}</span></div>
          <div class="item-meta">${wtText}</div>
        </div>`;
    } else {
      gitHtml = `<div class="list-item"><div class="item-title"><span>Git Repository</span><span class="item-badges">${provBadge("unknown")}</span></div><div class="item-meta">${esc(git.reason || "No Git repository detected")}</div></div>`;
    }
    const cmds = data.discovered_commands || [];
    const deps = data.discovered_dependencies || [];
    const cmdsHtml = cmds.length
      ? cmds.slice(0, 6).map(c => `<code>${esc(c.command)}</code> <span class="badge">${esc(c.category || "run")}</span>`).join(" · ")
      : "None documented";
    const depsHtml = deps.length
      ? deps.slice(0, 12).map(d => `<code>${esc(d.name)}</code>`).join(", ")
      : "None detected";
    document.getElementById("tech-stack-body").innerHTML = `
      <div class="list">
        ${gitHtml}
        <div class="list-item"><div class="item-title"><span>Languages</span><span class="item-badges">${provBadge(ts.provenance)}</span></div><div class="item-meta">${esc((ts.languages || []).join(", ") || "None detected")}</div></div>
        <div class="list-item"><div class="item-title"><span>Frameworks &amp; Tools</span><span class="item-badges">${provBadge(ts.provenance)}</span></div><div class="item-meta">${esc([...(ts.frameworks || []), ...(ts.tools || []), ...(ts.package_managers || [])].join(", ") || "None detected")}</div></div>
        <div class="list-item"><div class="item-title"><span>Dependencies</span><span class="item-badges">${provBadge(deps.length ? "verified" : "unknown")}</span></div><div class="item-meta">${depsHtml}</div></div>
        <div class="list-item"><div class="item-title"><span>Documented Commands</span><span class="item-badges">${provBadge(cmds.length ? "verified" : "unknown")}</span></div><div class="item-meta">${cmdsHtml}</div></div>
      </div>`;

    const keyFiles = data.key_files || [];
    const entries = data.entry_points || [];
    const kfHtml = keyFiles.length
      ? `<ul class="list">${keyFiles.slice(0, 10).map(kf => `<li class="list-item"><div class="item-title"><span class="mono">${esc(kf.path)}</span><span class="item-badges"><span class="badge accent">${esc(kf.role || "core")}</span> ${provBadge(kf.provenance)}</span></div><div class="item-meta">${esc(kf.language || "")} · ${kf.line_count || 0} lines${(kf.symbols || []).length ? " · symbols: " + esc(kf.symbols.slice(0, 3).join(", ")) : ""}</div></li>`).join("")}</ul>`
      : (entries.length
          ? `<ul class="list">${entries.slice(0, 8).map(ep => `<li class="list-item"><div class="item-title"><span class="mono">${esc(ep)}</span><span class="item-badges"><span class="badge accent">entry_point</span></span></div></li>`).join("")}</ul>`
          : `<div class="empty">No key source files indexed yet.</div>`);
    const kfWrapEl = document.getElementById("key-files-wrap");
    if (kfWrapEl) kfWrapEl.innerHTML = kfHtml;

    const dirs = Object.entries(data.directories || {});
    document.getElementById("dirs-list").innerHTML = dirs.length
      ? dirs.slice(0, 18).map(([d, info]) => {
          const samples = (info.sample_files || []).slice(0, 4);
          const sampleLine = samples.length ? ` · Files: ${samples.map(s => `<code>${esc(s)}</code>`).join(", ")}` : "";
          return `<li class="list-item"><div class="item-title"><span class="mono">${esc(d)}/</span><span class="item-badges"><span class="badge">${info.file_count} files</span></span></div><div class="item-meta">Roles: ${esc((info.roles || []).join(", "))}${sampleLine}</div></li>`;
        }).join("")
      : `<li class="empty">No folders indexed yet.</li>`;

    const acts = data.recent_activities || [];
    document.getElementById("activity-list").innerHTML = acts.length
      ? acts.slice(0, 15).map(a => `<li class="list-item"><div class="item-title"><span>${esc(a.summary)}</span><span class="item-badges"><span class="badge">${esc(a.event_type)}</span> ${provBadge(a.provenance)}</span></div><div class="item-meta">${fmtTime(a.timestamp)} · ${esc(a.agent_model || "")}</div></li>`).join("")
      : `<li class="empty">No activity logged yet.</li>`;

    const decs = data.decisions || [];
    const lims = data.known_limitations || [];
    const decHtml = decs.length
      ? [...decs].reverse().slice(0, 8).map(d => `<li class="list-item"><div class="item-title"><span>${esc(d.title)}</span><span class="item-badges">${provBadge("verified")}</span></div><div class="item-meta">${esc(d.rationale || "")}</div></li>`).join("")
      : `<li class="empty">No technical decisions logged yet.</li>`;
    const limHtml = lims.map(l => `<li class="list-item"><div class="item-title"><span>Limitation</span><span class="item-badges">${provBadge("unknown")}</span></div><div class="item-meta">${esc(l)}</div></li>`).join("");
    document.getElementById("decisions-list").innerHTML = decHtml + limHtml;
  };
})();
</script>
</body>
</html>
"""
