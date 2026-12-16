"""Tests for Copy Handoff button behavior and multi-stage clipboard fallback."""

from __future__ import annotations

import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import unittest

SRC_DIR = Path(__file__).resolve().parents[1] / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from adapters.antigravity.dashboard_html import DASHBOARD_HTML


def _find_node_executable() -> str | None:
    node = shutil.which("node")
    if node:
        return node
    if os.name == "nt":
        agy_node = Path(os.environ.get("APPDATA", "")) / "Antigravity" / "bin" / "agy-node.cmd"
        if agy_node.exists():
            return str(agy_node)
    return None


def _extract_dashboard_script() -> str:
    match = re.search(r"<script>\s*(.*?)\s*</script>", DASHBOARD_HTML, re.DOTALL)
    if not match:
        raise AssertionError("Could not locate <script> block in DASHBOARD_HTML")
    return match.group(1)


class TestCopyHandoff(unittest.TestCase):
    def test_dashboard_html_contains_expected_copy_stages(self) -> None:
        self.assertIn("navigator.clipboard.writeText", DASHBOARD_HTML)
        self.assertIn('document.execCommand("copy")', DASHBOARD_HTML)
        self.assertIn('switchTab("handoff")', DASHBOARD_HTML)
        self.assertIn("selectNodeContents", DASHBOARD_HTML)
        self.assertIn("No handoff content available to copy", DASHBOARD_HTML)

    def test_copy_handoff_runtime_all_cases(self) -> None:
        node_bin = _find_node_executable()
        self.assertIsNotNone(node_bin, "Expected node or agy-node.cmd for JS runtime verification")

        script_src = _extract_dashboard_script()
        harness = r"""
const vm = require("vm");
const scriptSrc = process.env.DASHBOARD_SCRIPT;

function makeClassList(initial = []) {
  const set = new Set(initial);
  return {
    add: (...cls) => cls.forEach(c => set.add(c)),
    remove: (...cls) => cls.forEach(c => set.delete(c)),
    toggle: (c, force) => {
      if (force === undefined) {
        if (set.has(c)) { set.delete(c); return false; }
        set.add(c); return true;
      }
      if (force) set.add(c); else set.delete(c);
      return Boolean(force);
    },
    contains: (c) => set.has(c),
  };
}

function makeElement(tag, id = "", initialClasses = [], dataset = {}) {
  const el = {
    tagName: tag.toUpperCase(),
    id,
    dataset,
    classList: makeClassList(initialClasses),
    style: {},
    attributes: {},
    children: [],
    parentNode: null,
    textContent: "",
    innerHTML: "",
    value: "",
    disabled: false,
    focused: false,
    selected: false,
    selectionRange: null,
    scrolled: false,
    setAttribute: (k, v) => { el.attributes[k] = v; },
    appendChild: (child) => {
      child.parentNode = el;
      el.children.push(child);
      return child;
    },
    removeChild: (child) => {
      el.children = el.children.filter(c => c !== child);
      child.parentNode = null;
    },
    focus: () => { el.focused = true; },
    select: () => { el.selected = true; },
    setSelectionRange: (a, b) => { el.selectionRange = [a, b]; },
    scrollIntoView: () => { el.scrolled = true; },
  };
  return el;
}

function buildEnv(mode) {
  const tabButtons = [
    makeElement("button", "", ["tab", "active"], { tab: "overview" }),
    makeElement("button", "", ["tab"], { tab: "handoff" }),
    makeElement("button", "", ["tab"], { tab: "structure" }),
    makeElement("button", "", ["tab"], { tab: "activity" }),
  ];

  const elements = {
    "app": makeElement("div", "app"),
    "toast": makeElement("div", "toast"),
    "proj-name": makeElement("h1", "proj-name"),
    "source-badge": makeElement("span", "source-badge"),
    "stage-badge": makeElement("span", "stage-badge"),
    "model-badge": makeElement("span", "model-badge"),
    "git-badge": makeElement("span", "git-badge"),
    "proj-path-bar": makeElement("div", "proj-path-bar"),
    "proj-activity": makeElement("div", "proj-activity"),
    "project-select": makeElement("select", "project-select"),
    "register-bar": makeElement("div", "register-bar", ["hidden"]),
    "manual-ws-input": makeElement("input", "manual-ws-input"),
    "picker-ws-input": makeElement("input", "picker-ws-input"),
    "selection-view": makeElement("div", "selection-view", ["hidden"]),
    "picker-project-list": makeElement("ul", "picker-project-list"),
    "dashboard-body": makeElement("div", "dashboard-body", ["hidden"]),
    "btn-sync": makeElement("button", "btn-sync"),
    "btn-checkpoint": makeElement("button", "btn-checkpoint"),
    "btn-copy": makeElement("button", "btn-copy"),
    "btn-context": makeElement("button", "btn-context", ["hidden"]),
    "interrupt-banner": makeElement("div", "interrupt-banner", ["hidden"]),
    "progress-val": makeElement("div", "progress-val"),
    "prog-prov": makeElement("span", "prog-prov"),
    "progress-bar": makeElement("div", "progress-bar"),
    "progress-sub": makeElement("div", "progress-sub"),
    "current-task-val": makeElement("div", "current-task-val"),
    "task-prov": makeElement("span", "task-prov"),
    "current-task-sub": makeElement("div", "current-task-sub"),
    "checkpoint-val": makeElement("div", "checkpoint-val"),
    "checkpoint-sub": makeElement("div", "checkpoint-sub"),
    "sync-val": makeElement("div", "sync-val"),
    "files-sub": makeElement("div", "files-sub"),
    "pending-count": makeElement("span", "pending-count"),
    "tasks-active-list": makeElement("ul", "tasks-active-list"),
    "completed-count": makeElement("span", "completed-count"),
    "tasks-completed-list": makeElement("ul", "tasks-completed-list"),
    "recent-files-count": makeElement("span", "recent-files-count"),
    "recent-files-list": makeElement("ul", "recent-files-list"),
    "issues-count": makeElement("span", "issues-count"),
    "next-steps-list": makeElement("ul", "next-steps-list"),
    "tab-overview": makeElement("div", "tab-overview"),
    "tab-handoff": makeElement("div", "tab-handoff", ["hidden"]),
    "tab-structure": makeElement("div", "tab-structure", ["hidden"]),
    "tab-activity": makeElement("div", "tab-activity", ["hidden"]),
    "handoff-text": makeElement("pre", "handoff-text"),
    "tech-stack-body": makeElement("div", "tech-stack-body"),
    "dirs-list": makeElement("ul", "dirs-list"),
    "activity-list": makeElement("ul", "activity-list"),
    "decisions-list": makeElement("ul", "decisions-list"),
  };
  elements["handoff-text"].textContent = "Loading handoff document...";

  const body = makeElement("body", "body");
  const createdTextareas = [];
  const execCalls = [];
  const clipboardWrites = [];
  const selectedNodes = [];

  const documentObj = {
    body,
    documentElement: { setAttribute: () => {}, style: { setProperty: () => {} } },
    getElementById: (id) => elements[id] || null,
    querySelectorAll: (sel) => (sel === ".tab" ? tabButtons : []),
    createElement: (tag) => {
      const el = makeElement(tag);
      if (tag.toLowerCase() === "textarea") createdTextareas.push(el);
      return el;
    },
    execCommand: (cmd) => {
      execCalls.push(cmd);
      if (mode === "exec_fallback") return true;
      if (mode === "all_fail_throw") throw new Error("execCommand blocked");
      return false;
    },
    createRange: () => {
      const r = {
        node: null,
        selectNodeContents: (node) => { r.node = node; },
      };
      return r;
    },
  };

  const selectionObj = {
    removeAllRanges: () => { selectedNodes.length = 0; },
    addRange: (range) => { selectedNodes.push(range.node); },
  };

  const windowObj = {
    parent: null,
    matchMedia: () => ({ matches: false }),
    addEventListener: () => {},
    getSelection: () => selectionObj,
  };
  windowObj.parent = windowObj;

  const navigatorObj = {
    clipboard: mode === "no_clipboard" ? undefined : {
      writeText: async (txt) => {
        clipboardWrites.push(txt);
        if (mode !== "clipboard_ok") {
          throw new Error("NotAllowedError: Clipboard permission denied");
        }
      },
    },
  };

  const ctx = {
    window: windowObj,
    document: documentObj,
    navigator: navigatorObj,
    fetch: async () => ({ json: async () => null }),
    setTimeout: () => 1,
    clearTimeout: () => {},
    setInterval: () => 1,
    ResizeObserver: class { observe() {} },
    encodeURIComponent,
    Date,
    Map,
    Error,
    Promise,
    String,
    Object,
  };
  vm.createContext(ctx);
  vm.runInContext(scriptSrc, ctx);

  return { windowObj, elements, body, tabButtons, createdTextareas, execCalls, clipboardWrites, selectedNodes };
}

async function run() {
  const samplePayload = {
    needs_workspace_selection: false,
    workspace_source: "selected_project",
    project: { name: "Demo", root_path: "/tmp/demo" },
    projects_registry: [],
    progress: { percent: 50, completed: 1, in_progress: 1, pending: 0, total: 2, provenance: "verified" },
    tasks: { completed: [], current: null, pending: [] },
    recent_files: [],
    decisions: [],
    errors_and_issues: [],
    next_steps: [],
    git: { available: false, reason: "n/a" },
    agent_session: {},
    structure_stats: { total_files: 3, total_lines: 10 },
    directories: {},
    recent_activities: [],
    known_limitations: [],
    handoff_markdown: "# Handoff\n\nExact handoff content.",
  };

  // Case 1: navigator.clipboard.writeText succeeds
  const c1 = buildEnv("clipboard_ok");
  c1.windowObj.renderState(samplePayload);
  const ok1 = await c1.windowObj.copyHandoff();

  // Case 2: writeText fails, textarea + execCommand("copy") succeeds
  const c2 = buildEnv("exec_fallback");
  c2.windowObj.renderState(samplePayload);
  const ok2 = await c2.windowObj.copyHandoff();

  // Case 3: both writeText and execCommand("copy") fail -> reveal tab + select text + clear message
  const c3 = buildEnv("all_fail_false");
  c3.windowObj.renderState(samplePayload);
  const ok3 = await c3.windowObj.copyHandoff();

  // Case 4: empty handoff content
  const c4 = buildEnv("clipboard_ok");
  c4.windowObj.renderState({ ...samplePayload, handoff_markdown: "   " });
  const ok4 = await c4.windowObj.copyHandoff();

  // Case 5: long non-truncated handoff, computeStateSig sensitivity when last_sync_at unchanged, and stale DOM overwrite on reveal
  const longHandoff = "# Handoff\\n\\n" + "line-entry\\n".repeat(400) + "## EndSentinel";
  const c5 = buildEnv("all_fail_false");
  c5.windowObj.renderState(samplePayload);
  // Keep last_sync_at / operations_completed / project.id identical; only handoff_markdown & decisions change
  c5.elements["handoff-text"].textContent = "STALE PRIOR DOM TEXT";
  c5.windowObj.renderState({
    ...samplePayload,
    decisions: [{ id: "d1", title: "WAL mode", rationale: "Lock safety" }],
    handoff_markdown: longHandoff,
  });
  const domUpdatedByRenderState = c5.elements["handoff-text"].textContent === longHandoff;
  // Also ensure revealAndSelectHandoff overwrites stale DOM text on fallback copy
  c5.elements["handoff-text"].textContent = "STALE PRIOR DOM TEXT 2";
  const ok5 = await c5.windowObj.copyHandoff();

  console.log(JSON.stringify({
    case1: {
      ok: ok1,
      writes: c1.clipboardWrites,
      execCalls: c1.execCalls,
      toast: c1.elements.toast.textContent,
      handoffHidden: c1.elements["tab-handoff"].classList.contains("hidden"),
    },
    case2: {
      ok: ok2,
      writes: c2.clipboardWrites,
      execCalls: c2.execCalls,
      taCount: c2.createdTextareas.length,
      taValue: c2.createdTextareas[0]?.value,
      taReadonly: c2.createdTextareas[0]?.attributes?.readonly,
      taSelected: c2.createdTextareas[0]?.selected,
      taRemovedFromBody: c2.body.children.length === 0,
      toast: c2.elements.toast.textContent,
    },
    case3: {
      ok: ok3,
      execCalls: c3.execCalls,
      overviewHidden: c3.elements["tab-overview"].classList.contains("hidden"),
      handoffHidden: c3.elements["tab-handoff"].classList.contains("hidden"),
      handoffTabActive: c3.tabButtons[1].classList.contains("active"),
      handoffText: c3.elements["handoff-text"].textContent,
      selectedHandoffPre: c3.selectedNodes.length === 1 && c3.selectedNodes[0] === c3.elements["handoff-text"],
      toast: c3.elements.toast.textContent,
    },
    case4: {
      ok: ok4,
      writes: c4.clipboardWrites,
      execCalls: c4.execCalls,
      toast: c4.elements.toast.textContent,
    },
    case5: {
      ok: ok5,
      domUpdatedByRenderState,
      domMatchesFull: c5.elements["handoff-text"].textContent === longHandoff,
      endsWithSentinel: c5.elements["handoff-text"].textContent.endsWith("## EndSentinel"),
      selectedMatchesFull: c5.selectedNodes.length === 1 && c5.selectedNodes[0].textContent === longHandoff,
    },
  }));
}

run().catch((err) => { console.error(err); process.exit(1); });
"""
        env = {**os.environ, "DASHBOARD_SCRIPT": script_src}
        with tempfile.TemporaryDirectory() as tmpdir:
            harness_path = Path(tmpdir) / "harness.js"
            harness_path.write_text(harness, encoding="utf-8")
            proc = subprocess.run(
                [node_bin, str(harness_path)],
                capture_output=True,
                text=True,
                env=env,
                timeout=25,
            )
        self.assertEqual(proc.returncode, 0, f"Node harness failed: {proc.stderr}\n{proc.stdout}")
        res = json.loads(proc.stdout.strip())

        # Case 1 assertions
        c1 = res["case1"]
        self.assertTrue(c1["ok"])
        self.assertEqual(c1["writes"], ["# Handoff\n\nExact handoff content."])
        self.assertEqual(c1["execCalls"], [])
        self.assertEqual(c1["toast"], "HANDOFF.md copied to clipboard")
        self.assertTrue(c1["handoffHidden"])

        # Case 2 assertions
        c2 = res["case2"]
        self.assertTrue(c2["ok"])
        self.assertEqual(c2["writes"], ["# Handoff\n\nExact handoff content."])
        self.assertEqual(c2["execCalls"], ["copy"])
        self.assertEqual(c2["taCount"], 1)
        self.assertEqual(c2["taValue"], "# Handoff\n\nExact handoff content.")
        self.assertEqual(c2["taReadonly"], "")
        self.assertTrue(c2["taSelected"])
        self.assertTrue(c2["taRemovedFromBody"])
        self.assertEqual(c2["toast"], "HANDOFF.md copied to clipboard")

        # Case 3 assertions
        c3 = res["case3"]
        self.assertFalse(c3["ok"])
        self.assertEqual(c3["execCalls"], ["copy"])
        self.assertTrue(c3["overviewHidden"])
        self.assertFalse(c3["handoffHidden"])
        self.assertTrue(c3["handoffTabActive"])
        self.assertEqual(c3["handoffText"], "# Handoff\n\nExact handoff content.")
        self.assertTrue(c3["selectedHandoffPre"])
        self.assertIn("Ctrl+C", c3["toast"])

        # Case 4 assertions
        c4 = res["case4"]
        self.assertFalse(c4["ok"])
        self.assertEqual(c4["writes"], [])
        self.assertEqual(c4["execCalls"], [])
        self.assertIn("No handoff content", c4["toast"])

        # Case 5 assertions
        c5 = res["case5"]
        self.assertFalse(c5["ok"])
        self.assertTrue(c5["domUpdatedByRenderState"])
        self.assertTrue(c5["domMatchesFull"])
        self.assertTrue(c5["endsWithSentinel"])
        self.assertTrue(c5["selectedMatchesFull"])


if __name__ == "__main__":
    unittest.main()
