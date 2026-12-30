// SPDX-License-Identifier: Apache-2.0
// SwarmCNS multi-role View for Herdr v2 (herdr-app GPUI-Kit runtime).
// Roles: "panel" (default 4-tab cockpit), "header" (window_drag bar), "pane" (branch/card/port), "overlay" (inspector).

import { View, div } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import {
  agents,
  checking,
  closeOverlay,
  hc,
  nextCommand,
  openOverlay,
  panes,
  props as readProps,
  run,
  setAgentOrder,
  spaces,
  terminals,
  theme,
  watchFolder,
  window as getWindow,
} from "herdr";
import {
  correlateFleet,
  getPrimarySpace,
  loadInspectorTarget,
  loadWorkspaceSnapshot,
  redactSecrets,
  truncateText,
} from "./data.js";
import {
  badge,
  palette,
  renderBoardTab,
  renderEpicsTab,
  renderFleetTab,
  renderHeaderRole,
  renderOverlayRole,
  renderPaneRole,
  renderRacesTab,
  renderTabBar,
} from "./ui.js";

const VALID_TABS = new Set(["epics", "races", "board", "fleet"]);
const REFRESH_STALE_MS = 15000;

function emptySnapshot() {
  return {
    root: "",
    spaceName: "SwarmCNS",
    loadedAt: 0,
    cnsAvailable: false,
    epics: [],
    races: [],
    board: { messages: [], total: 0, excludedPrivate: 0, skippedInvalid: 0 },
    boardPath: "",
    summary: {
      epics: 0,
      todo: 0,
      inProgress: 0,
      blocked: 0,
      done: 0,
      totalCards: 0,
      activeRaces: 0,
      totalRaces: 0,
      boardMessages: 0,
      boardAlerts: 0,
      fleetCount: 0,
      cnsBoundCount: 0,
    },
    privacy: {
      priv06Enforced: true,
      excludedEpics: 0,
      excludedCards: 0,
      excludedMessages: 0,
      excludedRaces: 0,
    },
    fleet: [],
    paneMetaById: {},
    cardToTerminal: {},
    agentOrder: [],
  };
}

function safeVisible() {
  try {
    const win = getWindow();
    if (!win || typeof win !== "object") return true;
    return win.visible !== false;
  } catch {
    return true;
  }
}

export default class SwarmCnsView extends View {
  init(initialProps, cx) {
    const p = initialProps || safeProps();
    this._role = String(p?.role || "panel").toLowerCase();
    this._overlayId = p?.overlay || null;
    this._activeTab = VALID_TABS.has(p?.tab) ? p.tab : "epics";
    this._snapshot = emptySnapshot();
    this._targetState = null;
    this._rawTarget = p?.target || null;
    this._source = p?.source || null;
    this._statusNotice = "";
    this._closed = false;
    this._pausedHidden = false;
    this._watches = [];
    this._watchedRoot = "";
    this._refreshPromise = null;
    this._lastAgentOrderKey = "";
    this._focusHandle = cx && typeof cx.focus_handle === "function" ? cx.focus_handle() : null;

    // Mandatory herdr-app check guard: zero side effects during `herdr-app check`.
    if (checking()) return;

    this._startCommandLoop(cx);
    this._startPeriodicTimer(cx);
    this._scheduleInitialLoad(cx);
  }

  _startCommandLoop(cx) {
    if (!cx || typeof cx.spawn !== "function" || typeof nextCommand !== "function") return;
    cx.spawn(async (spawnCx) => {
      while (!this._closed) {
        let cmd;
        try {
          cmd = await nextCommand();
        } catch {
          return;
        }
        if (this._closed || !cmd) return;
        this._handleModCommand(String(cmd), spawnCx);
      }
    });
  }

  _handleModCommand(cmd, cx) {
    const clean = cmd.replace(/^swarmcns\./, "");
    if (clean === "focus") {
      if (this._focusHandle && typeof this._focusHandle.focus === "function") {
        this._focusHandle.focus();
      }
      cx?.notify?.();
      return;
    }
    if (clean === "refresh") {
      this._spawnRefresh(cx);
      return;
    }
    if (clean === "toggle") {
      try {
        run("layout.toggle", { id: "swarmcns-panel" });
      } catch {
        // Ignore if layout does not define swarmcns-panel.
      }
      return;
    }
    if (clean === "tab_epics") this.selectTab("epics", cx);
    else if (clean === "tab_races") this.selectTab("races", cx);
    else if (clean === "tab_board") this.selectTab("board", cx);
    else if (clean === "tab_fleet") this.selectTab("fleet", cx);
  }

  _startPeriodicTimer(cx) {
    if (!cx || !cx.timer || typeof cx.timer.every !== "function") return;
    cx.timer.every(REFRESH_STALE_MS, (tickCx) => {
      if (this._closed) return;
      if (!safeVisible()) {
        this._pausedHidden = true;
        return;
      }
      this._spawnRefresh(tickCx);
    });
  }

  _spawnRefresh(cx) {
    if (this._closed) return;
    if (!safeVisible()) {
      this._pausedHidden = true;
      return;
    }
    this._pausedHidden = false;
    if (cx && typeof cx.spawn === "function") {
      cx.spawn(async (spawnCx) => {
        try {
          await this.refreshWorkspace(spawnCx);
        } catch {
          this._statusNotice = "Refresh failed; retry from toolbar.";
          spawnCx?.notify?.();
        }
      });
    } else {
      this.refreshWorkspace().catch(() => {
        this._statusNotice = "Refresh failed; retry from toolbar.";
      });
    }
  }

  _scheduleInitialLoad(cx) {
    this._spawnRefresh(cx);
  }

  _cancelWatches() {
    const active = this._watches;
    this._watches = [];
    this._watchedRoot = "";
    for (const handle of active) {
      try {
        if (handle && typeof handle.cancel === "function") {
          handle.cancel();
        }
      } catch {
        // Ignore already-settled watch handles.
      }
    }
  }

  _syncFolderWatches(rootDir, cx) {
    if (this._closed || this._role === "pane" || !rootDir) return;
    if (this._watchedRoot === rootDir && this._watches.length > 0) return;

    this._cancelWatches();
    this._watchedRoot = rootDir;

    const dirs = [
      `${rootDir}/specs`,
      `${rootDir}/.cns-board`,
      `${rootDir}/.cns-local/worktree_races`,
    ];

    for (const dir of dirs) {
      this._watchLoop(dir, rootDir, cx);
    }
  }

  _watchLoop(dir, expectedRoot, cx) {
    if (this._closed || this._watchedRoot !== expectedRoot) return;
    if (cx && typeof cx.spawn === "function") {
      cx.spawn(async (spawnCx) => {
        while (!this._closed && this._watchedRoot === expectedRoot) {
          let handle;
          try {
            handle = watchFolder(dir);
          } catch {
            return;
          }
          if (!handle || typeof handle.then !== "function") return;
          this._watches.push(handle);
          let changed = [];
          try {
            changed = await handle;
          } catch {
            return;
          } finally {
            const idx = this._watches.indexOf(handle);
            if (idx !== -1) this._watches.splice(idx, 1);
          }
          if (this._closed || this._watchedRoot !== expectedRoot) return;
          if (!safeVisible()) {
            this._pausedHidden = true;
            return;
          }
          if (Array.isArray(changed) && changed.length > 0) {
            await this.refreshWorkspace(spawnCx).catch(() => {});
          }
        }
      });
      return;
    }

    let handle;
    try {
      handle = watchFolder(dir);
    } catch {
      return;
    }
    if (!handle || typeof handle.then !== "function") return;
    this._watches.push(handle);

    handle
      .then((changed) => {
        const idx = this._watches.indexOf(handle);
        if (idx !== -1) this._watches.splice(idx, 1);
        if (this._closed || this._watchedRoot !== expectedRoot) return;
        if (!safeVisible()) {
          this._pausedHidden = true;
          return;
        }
        if (Array.isArray(changed) && changed.length > 0) {
          this.refreshWorkspace().catch(() => {});
        }
        this._watchLoop(dir, expectedRoot);
      })
      .catch(() => {
        const idx = this._watches.indexOf(handle);
        if (idx !== -1) this._watches.splice(idx, 1);
      });
  }

  _maybePublishAgentOrder(order) {
    if (this._role !== "panel" || !Array.isArray(order)) return;
    const key = order.join(",");
    if (key === this._lastAgentOrderKey) return;
    this._lastAgentOrderKey = key;
    try {
      setAgentOrder(order);
    } catch {
      // Host may not expose setAgentOrder in headless check or overlay contexts.
    }
  }

  _setNotice(text) {
    this._statusNotice = truncateText(text, 72);
  }

  async refreshWorkspace(cx) {
    if (this._closed) return;
    if (this._refreshPromise) return this._refreshPromise;
    if (!safeVisible()) {
      this._pausedHidden = true;
      return;
    }
    const task = (async () => {
      try {
        const p = safeProps();
        const activeSpace = getPrimarySpace();
        const rootDir = this._source?.cwd || p?.cwd || activeSpace?.cwd || activeSpace?.path || "";
        const snap = await loadWorkspaceSnapshot(rootDir, {
          on: this._source?.machine ?? activeSpace?.machine ?? null,
          includePrivate: false,
        });
        if (this._closed) return;
        this._snapshot = snap;
        this._maybePublishAgentOrder(snap.agentOrder);
        this._syncFolderWatches(snap.root, cx);

        if (this._role === "overlay") {
          this._targetState = await loadInspectorTarget(this._rawTarget, snap.root, {
            cwd: this._source?.cwd || snap.root,
            on: this._source?.machine ?? null,
          });
        }
        this._statusNotice = "";
      } finally {
        this._refreshPromise = null;
        this._requestRedraw(cx);
      }
    })();
    this._refreshPromise = task;
    return task;
  }

  _requestRedraw(cx) {
    if (cx && typeof cx.notify === "function") {
      try {
        cx.notify();
        return;
      } catch {
        // Fall through safely if cx is no longer valid.
      }
    }
    if (typeof this.notify === "function") {
      try {
        this.notify();
      } catch {
        // Safe no-op when runtime drives redraw externally.
      }
    }
  }

  async focusTerminal(addr) {
    if (!addr) return;
    try {
      const res = await hc(["focus", String(addr)]);
      if (res && res.code === 0) {
        this._setNotice(`Focused ${addr}`);
      } else {
        this._setNotice(`hc focus returned ${res?.code ?? "error"}`);
      }
    } catch {
      this._setNotice("Could not reach hc to focus terminal");
    }
    this._requestRedraw();
  }

  async relayBoardMessage(msg) {
    if (!msg) return;
    const targetTerm =
      (msg.card && this._snapshot.cardToTerminal?.[msg.card]) ||
      (this._snapshot.fleet?.[0]?.terminal || "");
    if (!targetTerm) {
      this._setNotice("No live terminal found for relay");
      this._requestRedraw();
      return;
    }
    const cleanBody = redactSecrets(truncateText(msg.message, 220));
    const line = `[cns-board ${msg.kind}] ${msg.fromAgent} -> ${msg.to}${msg.card ? ` (${msg.card})` : ""}: ${cleanBody}`;
    try {
      const res = await hc(["send", String(targetTerm), line]);
      if (res && res.code === 0) {
        this._setNotice(`Relayed to ${targetTerm}`);
      } else {
        this._setNotice(`hc send exited ${res?.code ?? "error"}`);
      }
    } catch {
      this._setNotice("Relay failed: hc unavailable");
    }
    this._requestRedraw();
  }

  async compareRace(race) {
    if (!race?.raceId) return;
    const cwd = this._snapshot.root || ".";
    try {
      const res = await hc([
        "run",
        "--keep",
        "--cwd",
        cwd,
        "--label",
        `cns.race=${race.raceId}`,
        "--",
        "cns",
        "worktree",
        "compare",
        race.raceId,
      ]);
      this._setNotice(res && res.code === 0 ? `Opened compare for ${race.raceId}` : `Compare exited ${res?.code ?? "error"}`);
    } catch {
      this._setNotice("Compare failed: hc unavailable");
    }
    this._requestRedraw();
  }

  async tagTerminal(item) {
    if (!item?.terminal) return;
    const cardLabel = item.cardId || this._snapshot.epics?.[0]?.cards?.[0]?.id || "";
    const epicLabel = item.epicId || this._snapshot.epics?.[0]?.id || "";
    const args = ["label", String(item.terminal)];
    if (epicLabel) args.push(`cns.epic=${epicLabel}`);
    if (cardLabel) args.push(`cns.card=${cardLabel}`);
    if (args.length === 2) {
      this._setNotice("No active card available to tag");
      this._requestRedraw();
      return;
    }
    try {
      const res = await hc(args);
      this._setNotice(res && res.code === 0 ? `Tagged ${item.terminal}` : `hc label exited ${res?.code ?? "error"}`);
      if (res && res.code === 0) {
        await this.refreshWorkspace();
      }
    } catch {
      this._setNotice("Tag failed: hc unavailable");
    }
    this._requestRedraw();
  }

  openInspector(target) {
    try {
      openOverlay({
        mod: "swarmcns",
        kind: "window",
        key: "swarmcns-inspector",
        width: 520,
        height: 420,
        props: {
          role: "overlay",
          target: target || null,
          source: {
            cwd: this._snapshot.root || "",
            machine: getPrimarySpace()?.machine || null,
          },
        },
      });
    } catch {
      this._setNotice("Could not open inspector overlay");
    }
  }

  closeSelfOverlay() {
    const id = this._overlayId || safeProps()?.overlay;
    if (!id) return;
    try {
      closeOverlay(String(id));
    } catch {
      // Safe no-op when overlay is already dismissed.
    }
  }

  selectTab(tabId, cx) {
    if (!VALID_TABS.has(tabId)) return;
    this._activeTab = tabId;
    this._requestRedraw(cx);
  }

  _handlers() {
    return {
      onRefresh: (_e, clickCx) => {
        this._spawnRefresh(clickCx);
      },
      onOpenInspector: () => this.openInspector(this._rawTarget),
      onInspectCard: (card) => this.openInspector({ kind: "card", card, path: card.path }),
      onInspectMessage: (message) => this.openInspector({ kind: "board_message", message }),
      onFocusTerminal: (term, _e, clickCx) => {
        this.focusTerminal(term).then(() => clickCx?.notify?.()).catch(() => {});
      },
      onRelayMessage: (msg, _e, clickCx) => {
        this.relayBoardMessage(msg).then(() => clickCx?.notify?.()).catch(() => {});
      },
      onCompareRace: (race, _e, clickCx) => {
        this.compareRace(race).then(() => clickCx?.notify?.()).catch(() => {});
      },
      onTagTerminal: (item, _e, clickCx) => {
        this.tagTerminal(item).then(() => clickCx?.notify?.()).catch(() => {});
      },
      onClose: () => this.closeSelfOverlay(),
    };
  }

  render(cx) {
    const p = safeProps();
    const role = String(p?.role || this._role || "panel").toLowerCase();
    this._role = role;
    const c = palette(safeTheme());
    const handlers = this._handlers();

    // Resume watching cleanly when the window becomes visible again.
    if (!checking() && this._pausedHidden && safeVisible() && !this._closed) {
      this._pausedHidden = false;
      this._spawnRefresh(cx);
    } else if (
      !checking() &&
      safeVisible() &&
      !this._closed &&
      this._snapshot.loadedAt > 0 &&
      Date.now() - this._snapshot.loadedAt > REFRESH_STALE_MS &&
      !this._refreshPromise &&
      role === "panel"
    ) {
      this._spawnRefresh(cx);
    }

    if (role === "header") {
      return renderHeaderRole(this._snapshot, c, handlers);
    }

    if (role === "pane") {
      const liveCorrelated = correlateFleet(
        safeList(spaces),
        safeList(agents),
        safeList(panes),
        safeList(terminals),
        this._snapshot.epics,
        this._snapshot.races,
      );
      const paneKey = String(p?.pane || p?.terminal || "");
      const meta = paneKey ? liveCorrelated.paneMetaById[paneKey] : liveCorrelated.fleet[0] || null;
      return renderPaneRole(meta, c);
    }

    if (role === "overlay") {
      return renderOverlayRole(this._targetState, this._snapshot, c, handlers);
    }

    // Default "panel" cockpit role.
    let bodyContent;
    if (this._activeTab === "races") {
      bodyContent = renderRacesTab(this._snapshot, c, handlers);
    } else if (this._activeTab === "board") {
      bodyContent = renderBoardTab(this._snapshot, c, handlers);
    } else if (this._activeTab === "fleet") {
      bodyContent = renderFleetTab(this._snapshot, c, handlers);
    } else {
      bodyContent = renderEpicsTab(this._snapshot, c, handlers);
    }

    return v_flex()
      .w_full()
      .h_full()
      .bg(c.background)
      .border_l_1()
      .border_color(c.border)
      .child(
        h_flex()
          .items_center()
          .justify_between()
          .px(10)
          .py(8)
          .bg(c.chrome)
          .border_b_1()
          .border_color(c.border)
          .child(
            h_flex()
              .items_center()
              .gap(6)
              .child(div().text_sm().text_color(c.foreground).child("SwarmCNS"))
              .child(
                badge(
                  this._snapshot.summary.blocked > 0
                    ? `${this._snapshot.summary.blocked} blocked`
                    : `${this._snapshot.summary.done}/${this._snapshot.summary.totalCards}`,
                  this._snapshot.summary.blocked > 0 ? c.blocked : c.accent,
                  c.raised,
                  c.border,
                ),
              ),
          )
          .child(
            h_flex()
              .items_center()
              .gap(4)
              .child(
                div()
                  .px(6)
                  .py(2)
                  .rounded(4)
                  .bg(c.raised)
                  .border_1()
                  .border_color(c.border)
                  .text_xs()
                  .text_color(c.foreground)
                  .cursor_pointer()
                  .hover((s) => s.bg(c.hover))
                  .on_click(handlers.onRefresh)
                  .child("↻"),
              )
              .child(
                div()
                  .px(6)
                  .py(2)
                  .rounded(4)
                  .bg(c.raised)
                  .border_1()
                  .border_color(c.border)
                  .text_xs()
                  .text_color(c.foreground)
                  .cursor_pointer()
                  .hover((s) => s.bg(c.hover))
                  .on_click(handlers.onOpenInspector)
                  .child("↗"),
              ),
          ),
      )
      .child(renderTabBar(this._activeTab, this._snapshot.summary, (tab, clickCx) => this.selectTab(tab, clickCx), c))
      .child(v_flex().flex_1().p(8).gap(8).child(bodyContent))
      .child(
        h_flex()
          .items_center()
          .justify_between()
          .px(10)
          .py(5)
          .bg(c.chrome)
          .border_t_1()
          .border_color(c.border)
          .child(
            div()
              .text_xs()
              .text_color(c.dim)
              .child(this._statusNotice || this._snapshot.spaceName || "standalone"),
          )
          .child(
            div()
              .text_xs()
              .text_color(c.dim)
              .child(this._snapshot.privacy.priv06Enforced ? "PRIV-06" : "local"),
          ),
      );
  }

  async close() {
    this._closed = true;
    // Cancel all active FolderWatch handles synchronously without awaiting settlement
    // so close() always completes well within Herdr's 250ms cleanup budget.
    this._cancelWatches();
  }
}

function safeProps() {
  try {
    return readProps() || {};
  } catch {
    return {};
  }
}

function safeTheme() {
  try {
    return theme() || {};
  } catch {
    return {};
  }
}

function safeList(fn) {
  try {
    const out = fn();
    return Array.isArray(out) ? out : [];
  } catch {
    return [];
  }
}
