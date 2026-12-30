// SPDX-License-Identifier: Apache-2.0
// Terminal link handler for Herdr v2 (cns+repo://, SwarmCNS card paths, and .cns-board/*.jsonl).

import { openOverlay } from "herdr";
import {
  parseBoardPath,
  parseCardPath,
  parseCnsRepoUri,
  resolveRelativePath,
} from "./data.js";

/**
 * Intercept Ctrl/Cmd-clicks on SwarmCNS links and paths inside terminal panes.
 * Returns "handled" when opened in the SwarmCNS inspector overlay, or "pass" otherwise.
 */
export async function handleLink(click) {
  if (!click || typeof click !== "object" || !click.link) {
    return "pass";
  }

  const link = click.link;
  const source = click.source && typeof click.source === "object" ? click.source : {};
  const kind = String(link.kind || "").toLowerCase();
  const raw = String(link.url || link.path || link.raw || "").trim();
  if (!raw) return "pass";

  let target = null;

  if (kind === "url" || /^cns\+repo:\/\//.test(raw)) {
    const uriInfo = parseCnsRepoUri(raw);
    if (!uriInfo) return "pass";
    target = {
      kind: "uri",
      uri: uriInfo.uri,
      uriInfo,
      path: uriInfo.artifact ? resolveRelativePath(source.cwd || "", uriInfo.artifact) : "",
    };
  } else {
    const cardInfo = parseCardPath(raw);
    if (cardInfo) {
      target = {
        kind: "card_path",
        path: resolveRelativePath(source.cwd || "", cardInfo.path),
        cardInfo,
      };
    } else {
      const boardInfo = parseBoardPath(raw);
      if (boardInfo) {
        target = {
          kind: "board_path",
          path: resolveRelativePath(source.cwd || "", boardInfo.path),
          boardInfo,
        };
      }
    }
  }

  if (!target) {
    return "pass";
  }

  openOverlay({
    mod: "swarmcns",
    kind: "window",
    key: "swarmcns-inspector",
    width: 520,
    height: 420,
    props: {
      role: "overlay",
      target,
      source: {
        cwd: source.cwd || "",
        terminal: source.terminal || "",
        machine: source.machine || null,
        pane: source.pane || "",
        tab: source.tab || "",
        space: source.space || "",
      },
    },
  });

  return "handled";
}
