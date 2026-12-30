// SPDX-License-Identifier: Apache-2.0
// Pure GPUI-Kit UI rendering primitives for the SwarmCNS Herdr v2 mod.
// Zero DOM, zero HTML/CSS strings, zero Node APIs; theme()-driven for light & dark themes.

import { div, svg } from "gpui-kit";
import { h_flex, v_flex } from "gpui-base";
import { truncateText } from "./data.js";

const DEFAULT_THEME = {
  background: "#0f1419",
  surface: "#151b22",
  chrome: "#11161c",
  raised: "#1c242d",
  hover: "#24303c",
  selected: "#1d3540",
  border: "#2a3542",
  foreground: "#e6edf3",
  muted: "#8b98a5",
  dim: "#62707d",
  accent: "#2dd4bf",
  accent_foreground: "#0b1416",
  solid: "#2dd4bf",
  solid_foreground: "#0b1416",
  working: "#38bdf8",
  blocked: "#f59e0b",
  done: "#34d399",
  idle: "#64748b",
};

export function palette(rawTheme) {
  const src = rawTheme && typeof rawTheme === "object" ? rawTheme : {};
  const out = {};
  for (const key of Object.keys(DEFAULT_THEME)) {
    out[key] = typeof src[key] === "string" && src[key] ? src[key] : DEFAULT_THEME[key];
  }
  return out;
}

export function statusColor(status, c) {
  const s = String(status || "").toLowerCase();
  if (s === "done" || s === "verified" || s === "complete" || s === "landed") return c.done;
  if (s === "working" || s === "in_progress" || s === "running" || s === "active") return c.working;
  if (s === "blocked" || s === "error" || s === "failed" || s === "stale" || s === "urgent" || s === "high") return c.blocked;
  return c.idle;
}

function statusDot(color, size = 8) {
  return div()
    .w(size)
    .h(size)
    .rounded_full()
    .bg(color)
    .flex_shrink_0();
}

export function badge(label, fg, bg, borderColor) {
  let el = div()
    .px(6)
    .py(1)
    .rounded(4)
    .bg(bg)
    .text_xs()
    .text_color(fg)
    .flex_shrink_0();
  if (borderColor) {
    el = el.border_1().border_color(borderColor);
  }
  return el.child(String(label));
}

function actionButton(label, onClick, c, variant = "subtle") {
  const bg = variant === "primary" ? c.solid : variant === "ghost" ? "transparent" : c.raised;
  const fg = variant === "primary" ? c.solid_foreground : c.foreground;
  let btn = h_flex()
    .items_center()
    .justify_center()
    .px(8)
    .py(3)
    .rounded(5)
    .bg(bg)
    .text_xs()
    .text_color(fg)
    .cursor_pointer()
    .hover((s) => s.bg(c.hover));
  if (variant !== "primary") {
    btn = btn.border_1().border_color(c.border);
  }
  if (typeof btn.on_mouse_down === "function") {
    btn = btn.on_mouse_down("left", (_e, cx) => {
      if (cx && typeof cx.stop_propagation === "function") cx.stop_propagation();
    });
  }
  if (typeof onClick === "function") {
    btn = btn.on_click(onClick);
  }
  return btn.child(String(label));
}

function sectionHeader(title, rightText, c) {
  return h_flex()
    .items_center()
    .justify_between()
    .px(2)
    .py(2)
    .child(div().text_xs().text_color(c.muted).child(String(title).toUpperCase()))
    .child(div().text_xs().text_color(c.dim).child(String(rightText || "")));
}

function emptyState(title, detail, c) {
  return v_flex()
    .gap(4)
    .p(12)
    .rounded(6)
    .bg(c.raised)
    .border_1()
    .border_color(c.border)
    .child(div().text_sm().text_color(c.foreground).child(title))
    .child(div().text_xs().text_color(c.muted).child(detail));
}

function progressBar(done, total, c) {
  const pct = total > 0 ? Math.max(0, Math.min(100, Math.round((done / total) * 100))) : 0;
  return div()
    .w_full()
    .h(4)
    .rounded_full()
    .bg(c.border)
    .child(
      div()
        .h(4)
        .rounded_full()
        .bg(pct === 100 ? c.done : c.accent)
        .w(`${pct}%`),
    );
}

export function renderTabBar(activeTab, summary, onSelect, c) {
  const tabs = [
    { id: "epics", label: "Epics", count: summary.totalCards || 0 },
    { id: "races", label: "Races", count: summary.totalRaces || 0 },
    { id: "board", label: "Board", count: summary.boardMessages || 0 },
    { id: "fleet", label: "Fleet", count: summary.fleetCount || 0 },
  ];

  return h_flex()
    .gap(4)
    .px(8)
    .py(6)
    .bg(c.chrome)
    .border_b_1()
    .border_color(c.border)
    .children(
      tabs.map((tab) => {
        const active = activeTab === tab.id;
        return h_flex()
          .flex_1()
          .items_center()
          .justify_center()
          .gap(4)
          .px(6)
          .py(4)
          .rounded(5)
          .bg(active ? c.selected : "transparent")
          .border_1()
          .border_color(active ? c.accent : "transparent")
          .text_xs()
          .text_color(active ? c.foreground : c.muted)
          .cursor_pointer()
          .hover((s) => s.bg(active ? c.selected : c.hover))
          .on_click((_e, clickCx) => onSelect(tab.id, clickCx))
          .child(div().child(tab.label))
          .child(div().text_color(active ? c.accent : c.dim).child(String(tab.count)));
      }),
    );
}

export function renderEpicsTab(snapshot, c, handlers) {
  const epics = snapshot.epics || [];
  if (epics.length === 0) {
    return v_flex()
      .gap(8)
      .child(
        emptyState(
          "No active epics found",
          snapshot.root
            ? `Checked ${snapshot.root}/specs/EPIC_*/_cns (and legacy _eos).`
            : "Open a repository space to inspect SwarmCNS epics and cards.",
          c,
        ),
      );
  }

  const children = [];
  if (snapshot.privacy?.excludedEpics > 0 || snapshot.privacy?.excludedCards > 0) {
    children.push(
      h_flex()
        .items_center()
        .justify_between()
        .px(8)
        .py(4)
        .rounded(5)
        .bg(c.raised)
        .border_1()
        .border_color(c.border)
        .child(div().text_xs().text_color(c.muted).child("PRIV-06 filter active"))
        .child(
          div()
            .text_xs()
            .text_color(c.dim)
            .child(`${snapshot.privacy.excludedEpics} epic / ${snapshot.privacy.excludedCards} card withheld`),
        ),
    );
  }

  for (const ep of epics) {
    const cardRows = (ep.cards || []).slice(0, 18).map((card) => {
      const boundTerm = snapshot.cardToTerminal?.[card.uid] || snapshot.cardToTerminal?.[card.id] || "";
      const dotCol = statusColor(card.status, c);
      return h_flex()
        .items_center()
        .justify_between()
        .gap(6)
        .px(8)
        .py(5)
        .rounded(5)
        .bg(c.surface)
        .border_1()
        .border_color(c.border)
        .cursor_pointer()
        .hover((s) => s.bg(c.hover))
        .on_click(() => handlers.onInspectCard(card))
        .child(
          h_flex()
            .items_center()
            .gap(6)
            .flex_1()
            .min_w(0)
            .child(statusDot(dotCol, 7))
            .child(
              v_flex()
                .flex_1()
                .min_w(0)
                .gap(1)
                .child(
                  h_flex()
                    .items_center()
                    .gap(5)
                    .child(div().text_xs().text_color(c.accent).child(card.id))
                    .child(div().text_xs().text_color(c.foreground).child(truncateText(card.title, 34))),
                )
                .child(
                  div()
                    .text_xs()
                    .text_color(c.dim)
                    .child(
                      [card.status, card.agent ? `@${card.agent}` : "", card.stage || ""]
                        .filter(Boolean)
                        .join(" · "),
                    ),
                ),
            ),
        )
        .child(
          h_flex()
            .items_center()
            .gap(4)
            .child(
              boundTerm
                ? actionButton("Focus", () => handlers.onFocusTerminal(boundTerm), c, "subtle")
                : badge(card.status, dotCol, c.raised, c.border),
            ),
        );
    });

    children.push(
      v_flex()
        .gap(6)
        .p(8)
        .rounded(7)
        .bg(c.raised)
        .border_1()
        .border_color(c.border)
        .child(
          h_flex()
            .items_center()
            .justify_between()
            .gap(6)
            .child(div().text_xs().text_color(c.accent).child(ep.id))
            .child(
              div()
                .text_xs()
                .text_color(c.muted)
                .child(`${ep.counts.done}/${ep.totalCards} done`),
            ),
        )
        .child(div().text_sm().text_color(c.foreground).child(truncateText(ep.title, 44)))
        .child(progressBar(ep.counts.done, ep.totalCards, c))
        .child(
          h_flex()
            .gap(6)
            .child(badge(`${ep.counts.in_progress} active`, c.working, c.surface, c.border))
            .child(badge(`${ep.counts.blocked} blocked`, c.blocked, c.surface, c.border))
            .child(badge(`${ep.counts.todo} todo`, c.muted, c.surface, c.border)),
        )
        .child(v_flex().gap(4).children(cardRows)),
    );
  }

  return v_flex().gap(8).children(children);
}

export function renderRacesTab(snapshot, c, handlers) {
  const races = snapshot.races || [];
  if (races.length === 0) {
    return emptyState(
      "No worktree races",
      "Races saved under .cns-local/worktree_races/ appear here with disjoint port ranges and receipt badges.",
      c,
    );
  }

  return v_flex()
    .gap(8)
    .children(
      races.map((race) => {
        const slotRows = (race.slots || []).map((slot) => {
          const portText =
            slot.portBase !== null
              ? `:${slot.portBase}${slot.portEnd !== null ? `–${slot.portEnd}` : ""}`
              : "no port";
          const vColor = statusColor(slot.verifyState, c);
          const matchedTerm = (snapshot.fleet || []).find(
            (f) => f.raceId === race.raceId && f.slotLabel === slot.label,
          );
          return v_flex()
            .gap(4)
            .p(7)
            .rounded(5)
            .bg(c.surface)
            .border_1()
            .border_color(c.border)
            .child(
              h_flex()
                .items_center()
                .justify_between()
                .gap(6)
                .child(
                  h_flex()
                    .items_center()
                    .gap(5)
                    .child(statusDot(vColor, 7))
                    .child(div().text_xs().text_color(c.foreground).child(`#${slot.slot} ${slot.label}`))
                    .child(slot.readOnly ? badge("RO", c.muted, c.raised, c.border) : div()),
                )
                .child(
                  h_flex()
                    .items_center()
                    .gap(4)
                    .child(badge(portText, c.accent, c.raised, c.border))
                    .child(badge(slot.verifyState, vColor, c.raised, c.border)),
                ),
            )
            .child(
              h_flex()
                .items_center()
                .justify_between()
                .gap(6)
                .child(
                  div()
                    .text_xs()
                    .text_color(c.dim)
                    .child(
                      truncateText(
                        [slot.branch, slot.commitsAhead ? `+${slot.commitsAhead} commit` : "", slot.dirtyCount ? `${slot.dirtyCount} dirty` : "clean"]
                          .filter(Boolean)
                          .join(" · "),
                        44,
                      ),
                    ),
                )
                .child(
                  matchedTerm
                    ? actionButton("Jump", () => handlers.onFocusTerminal(matchedTerm.terminal), c, "subtle")
                    : div(),
                ),
            );
        });

        return v_flex()
          .gap(6)
          .p(8)
          .rounded(7)
          .bg(c.raised)
          .border_1()
          .border_color(c.border)
          .child(
            h_flex()
              .items_center()
              .justify_between()
              .gap(6)
              .child(div().text_sm().text_color(c.foreground).child(race.raceId))
              .child(badge(race.status, statusColor(race.status, c), c.surface, c.border)),
          )
          .child(
            h_flex()
              .items_center()
              .justify_between()
              .gap(6)
              .child(
                div()
                  .text_xs()
                  .text_color(c.muted)
                  .child([race.epic, race.cardId, race.baseRef].filter(Boolean).join(" · ")),
              )
              .child(actionButton("Compare", () => handlers.onCompareRace(race), c, "primary")),
          )
          .child(v_flex().gap(4).children(slotRows));
      }),
    );
}

export function renderBoardTab(snapshot, c, handlers) {
  const messages = snapshot.board?.messages || [];
  if (messages.length === 0) {
    return emptyState(
      "Board feed is quiet",
      "Public messages from .cns-board/messages.jsonl stream here live via watchFolder.",
      c,
    );
  }

  return v_flex()
    .gap(6)
    .children([
      sectionHeader(
        "Board Messages",
        snapshot.privacy?.excludedMessages
          ? `${snapshot.privacy.excludedMessages} private filtered`
          : `${snapshot.board.total} total`,
        c,
      ),
      ...messages.slice(0, 20).map((msg) => {
        const pColor = statusColor(msg.kind === "blocker" || msg.priority === "high" || msg.priority === "urgent" ? "blocked" : msg.kind === "answer" ? "done" : "working", c);
        return v_flex()
          .gap(5)
          .p(8)
          .rounded(6)
          .bg(c.raised)
          .border_1()
          .border_color(c.border)
          .child(
            h_flex()
              .items_center()
              .justify_between()
              .gap(6)
              .child(
                h_flex()
                  .items_center()
                  .gap(4)
                  .child(badge(msg.kind, pColor, c.surface, c.border))
                  .child(msg.priority !== "normal" ? badge(msg.priority, c.blocked, c.surface, c.border) : div()),
              )
              .child(div().text_xs().text_color(c.dim).child(msg.ts ? msg.ts.slice(11, 16) : "")),
          )
          .child(
            div()
              .text_xs()
              .text_color(c.muted)
              .child(`${msg.fromAgent} → ${msg.to}${msg.card ? ` · ${msg.card}` : ""}`),
          )
          .child(
            div()
              .text_xs()
              .text_color(c.foreground)
              .child(truncateText(msg.message, 140)),
          )
          .child(
            h_flex()
              .items_center()
              .justify_between()
              .gap(6)
              .child(actionButton("Inspect", () => handlers.onInspectMessage(msg), c, "ghost"))
              .child(actionButton("Relay to Terminal", () => handlers.onRelayMessage(msg), c, "subtle")),
          );
      }),
    ]);
}

export function renderFleetTab(snapshot, c, handlers) {
  const fleet = snapshot.fleet || [];
  if (fleet.length === 0) {
    return emptyState(
      "No live Herdr terminals",
      "Spawn agents or shells via hc to correlate cns.epic, cns.card, and port labels here.",
      c,
    );
  }

  return v_flex()
    .gap(6)
    .children([
      sectionHeader(
        "Live Fleet",
        `${snapshot.summary.cnsBoundCount}/${fleet.length} SwarmCNS-bound`,
        c,
      ),
      ...fleet.map((item) => {
        const sColor = statusColor(item.status, c);
        return v_flex()
          .gap(5)
          .p(8)
          .rounded(6)
          .bg(c.raised)
          .border_1()
          .border_color(c.border)
          .child(
            h_flex()
              .items_center()
              .justify_between()
              .gap(6)
              .child(
                h_flex()
                  .items_center()
                  .gap(6)
                  .min_w(0)
                  .child(statusDot(sColor, 8))
                  .child(div().text_sm().text_color(c.foreground).child(truncateText(item.name, 26))),
              )
              .child(badge(item.status, sColor, c.surface, c.border)),
          )
          .child(
            h_flex()
              .gap(4)
              .flex_wrap()
              .children(
                [
                  item.epicId ? badge(item.epicId, c.muted, c.surface, c.border) : null,
                  item.cardId ? badge(item.cardId, c.accent, c.surface, c.border) : null,
                  item.raceId ? badge(`race:${item.slotLabel || item.raceId}`, c.working, c.surface, c.border) : null,
                  item.portLabel ? badge(`:${item.portLabel}`, c.done, c.surface, c.border) : null,
                  item.branch ? badge(item.branch, c.dim, c.surface, c.border) : null,
                ].filter(Boolean),
              ),
          )
          .child(
            item.ownsPaths?.length
              ? div().text_xs().text_color(c.dim).child(`owns: ${truncateText(item.ownsPaths.join(", "), 54)}`)
              : item.lastLine
                ? div().text_xs().text_color(c.dim).child(item.lastLine)
                : div(),
          )
          .child(
            h_flex()
              .items_center()
              .gap(6)
              .child(actionButton("Focus", () => handlers.onFocusTerminal(item.terminal), c, "primary"))
              .child(actionButton("Tag Card", () => handlers.onTagTerminal(item), c, "subtle")),
          );
      }),
    ]);
}

export function renderHeaderRole(snapshot, c, handlers) {
  const s = snapshot.summary || {};
  return h_flex()
    .w_full()
    .h_full()
    .items_center()
    .justify_between()
    .px(12)
    .bg(c.chrome)
    .border_b_1()
    .border_color(c.border)
    .child(
      h_flex()
        .items_center()
        .gap(8)
        .child(svg("icon.svg").w(16).h(16))
        .child(div().text_sm().text_color(c.foreground).child("SwarmCNS"))
        .child(badge(snapshot.spaceName || "workspace", c.muted, c.raised, c.border))
        .child(badge(`${s.done || 0}/${s.totalCards || 0} cards`, c.accent, c.raised, c.border))
        .child(
          s.activeRaces > 0
            ? badge(`${s.activeRaces} race`, c.working, c.raised, c.border)
            : div(),
        )
        .child(
          s.boardAlerts > 0
            ? badge(`${s.boardAlerts} alert`, c.blocked, c.raised, c.border)
            : div(),
        ),
    )
    .child(
      h_flex()
        .items_center()
        .gap(6)
        .child(actionButton("Refresh", handlers.onRefresh, c, "subtle"))
        .child(actionButton("Inspector", handlers.onOpenInspector, c, "primary")),
    );
}

export function renderPaneRole(meta, c) {
  const status = meta?.status || "idle";
  const sColor = statusColor(status, c);
  return h_flex()
    .w_full()
    .h_full()
    .items_center()
    .justify_between()
    .gap(6)
    .px(8)
    .bg(c.chrome)
    .border_b_1()
    .border_color(c.border)
    .child(
      h_flex()
        .items_center()
        .gap(6)
        .min_w(0)
        .child(statusDot(sColor, 7))
        .child(div().text_xs().text_color(c.foreground).child(truncateText(meta?.program || meta?.name || "shell", 20)))
        .child(meta?.branch ? badge(meta.branch, c.muted, c.raised, c.border) : div()),
    )
    .child(
      h_flex()
        .items_center()
        .gap(4)
        .child(meta?.cardId ? badge(meta.cardId, c.accent, c.raised, c.border) : div())
        .child(meta?.portLabel ? badge(`:${meta.portLabel}`, c.done, c.raised, c.border) : div()),
    );
}

export function renderOverlayRole(targetState, snapshot, c, handlers) {
  const data = targetState || { kind: "empty", title: "SwarmCNS Inspector", subtitle: "" };
  const bodyChildren = [];

  if (data.kind === "card" && data.card) {
    const card = data.card;
    bodyChildren.push(
      h_flex()
        .gap(6)
        .flex_wrap()
        .child(badge(card.status, statusColor(card.status, c), c.raised, c.border))
        .child(card.stage ? badge(card.stage, c.muted, c.raised, c.border) : div())
        .child(card.agent ? badge(`@${card.agent}`, c.working, c.raised, c.border) : div())
        .child(badge("PRIV-06 ok", c.done, c.raised, c.border)),
    );
    if (card.ownsPaths?.length) {
      bodyChildren.push(
        v_flex()
          .gap(2)
          .p(8)
          .rounded(6)
          .bg(c.raised)
          .border_1()
          .border_color(c.border)
          .child(div().text_xs().text_color(c.muted).child("OWNED PATHS"))
          .child(div().text_xs().text_color(c.foreground).child(card.ownsPaths.join(", "))),
      );
    }
    if (card.dependsOn?.length) {
      bodyChildren.push(
        div().text_xs().text_color(c.muted).child(`depends_on: ${card.dependsOn.join(", ")}`),
      );
    }
    if (card.excerpt) {
      bodyChildren.push(
        div()
          .p(10)
          .rounded(6)
          .bg(c.surface)
          .border_1()
          .border_color(c.border)
          .text_xs()
          .text_color(c.foreground)
          .child(card.excerpt),
      );
    }
  } else if (data.kind === "board_message" && data.message) {
    const msg = data.message;
    bodyChildren.push(
      h_flex()
        .gap(6)
        .child(badge(msg.kind, statusColor(msg.kind, c), c.raised, c.border))
        .child(badge(msg.priority, msg.priority === "normal" ? c.muted : c.blocked, c.raised, c.border))
        .child(badge("PRIV-06 ok", c.done, c.raised, c.border)),
    );
    bodyChildren.push(
      div().text_xs().text_color(c.muted).child(`${msg.fromAgent} → ${msg.to} ${msg.card ? `(${msg.card})` : ""}`),
    );
    bodyChildren.push(
      div()
        .p(10)
        .rounded(6)
        .bg(c.surface)
        .border_1()
        .border_color(c.border)
        .text_sm()
        .text_color(c.foreground)
        .child(msg.message),
    );
  } else if (data.kind === "board" && Array.isArray(data.messages)) {
    bodyChildren.push(
      v_flex()
        .gap(5)
        .children(
          data.messages.map((m) =>
            v_flex()
              .gap(2)
              .p(7)
              .rounded(5)
              .bg(c.raised)
              .border_1()
              .border_color(c.border)
              .child(div().text_xs().text_color(c.accent).child(`${m.kind} · ${m.fromAgent} → ${m.to}`))
              .child(div().text_xs().text_color(c.foreground).child(truncateText(m.message, 160))),
          ),
        ),
    );
  } else if (data.kind === "uri" && data.uriInfo) {
    bodyChildren.push(
      v_flex()
        .gap(4)
        .p(10)
        .rounded(6)
        .bg(c.raised)
        .border_1()
        .border_color(c.border)
        .child(div().text_xs().text_color(c.muted).child("PARSED cns+repo:// TARGET"))
        .child(div().text_xs().text_color(c.foreground).child(`Repository: ${data.uriInfo.repoId}`))
        .child(div().text_xs().text_color(c.foreground).child(`Artifact: ${data.uriInfo.artifact || "/"}`))
        .child(div().text_xs().text_color(c.muted).child(`Kind: ${data.uriInfo.kind}`)),
    );
  } else if (data.kind === "private_redacted") {
    bodyChildren.push(emptyState("Withheld by PRIV-06", data.detail, c));
  } else {
    bodyChildren.push(
      emptyState(
        data.title || "SwarmCNS Inspector",
        data.detail || data.subtitle || "Click any card, board message, or cns+repo:// link to inspect it here.",
        c,
      ),
    );
  }

  const boundTerm =
    data.kind === "card" && data.card
      ? snapshot.cardToTerminal?.[data.card.uid] || snapshot.cardToTerminal?.[data.card.id] || ""
      : "";

  return v_flex()
    .w_full()
    .h_full()
    .bg(c.background)
    .border_1()
    .border_color(c.border)
    .child(
      h_flex()
        .items_center()
        .justify_between()
        .px(14)
        .py(10)
        .bg(c.chrome)
        .border_b_1()
        .border_color(c.border)
        .child(
          v_flex()
            .gap(1)
            .child(div().text_sm().text_color(c.foreground).child(truncateText(data.title || "SwarmCNS Inspector", 48)))
            .child(div().text_xs().text_color(c.muted).child(truncateText(data.subtitle || "", 60))),
        )
        .child(actionButton("Close", handlers.onClose, c, "subtle")),
    )
    .child(v_flex().flex_1().gap(10).p(14).children(bodyChildren))
    .child(
      h_flex()
        .items_center()
        .justify_between()
        .px(14)
        .py(10)
        .bg(c.chrome)
        .border_t_1()
        .border_color(c.border)
        .child(
          div()
            .text_xs()
            .text_color(c.dim)
            .child(snapshot.root ? truncateText(snapshot.root, 44) : "standalone mode"),
        )
        .child(
          h_flex()
            .gap(6)
            .child(
              boundTerm
                ? actionButton("Focus Terminal", () => handlers.onFocusTerminal(boundTerm), c, "primary")
                : actionButton("Refresh", handlers.onRefresh, c, "subtle"),
            ),
        ),
    );
}
