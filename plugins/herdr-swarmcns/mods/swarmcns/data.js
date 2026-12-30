// SPDX-License-Identifier: Apache-2.0
// Standalone SwarmCNS workspace loader, parser, PRIV-06 filter, and Herdr correlator.
// Zero Node APIs, zero DOM APIs, zero timers. Uses only Herdr runtime host primitives.

import { exec, hc, readTextFile, spaces, agents, panes, terminals } from "herdr";

const PRIVATE_VISIBILITY = new Set([
  "private",
  "local_private",
  "internal",
  "confidential",
  "restricted",
  "secret",
]);

const SECRET_PATTERNS = [
  /-----BEGIN [A-Z0-9 ]*PRIVATE KEY-----/,
  /\bsk-[A-Za-z0-9_-]{20,}\b/,
  /\bgh[pousr]_[A-Za-z0-9]{20,}\b/,
  /\bAKIA[0-9A-Z]{16}\b/,
  /\bAIza[0-9A-Za-z_-]{25,}\b/,
];

const CARD_PATH_RE = /(?:^|\/)(specs\/(EPIC_[^/]+)\/(_(?:cns|eos))\/work\/([^/]+)\.md)$/;
const BOARD_PATH_RE = /(?:^|\/)(\.cns-board\/([^/]+\.jsonl))$/;
const CNS_URI_RE = /^cns\+repo:\/\/([^/?#]+)\/?([^?#]*)(?:\?([^#]*))?$/;

const MAX_BOARD_MESSAGES = 40;
const MAX_RACES = 12;
const MAX_EPICS = 20;
const MAX_CARDS_PER_EPIC = 80;

function stripQuotes(value) {
  const s = String(value ?? "").trim();
  if (s.length >= 2) {
    const first = s[0];
    const last = s[s.length - 1];
    if ((first === '"' && last === '"') || (first === "'" && last === "'")) {
      return s.slice(1, -1).replace(/\\"/g, '"').replace(/\\\\/g, "\\");
    }
  }
  return s;
}

function parseScalar(raw) {
  const s = String(raw ?? "").trim();
  if (s === "" || s === "null" || s === "~") return null;
  if (s === "true") return true;
  if (s === "false") return false;
  if (/^-?\d+$/.test(s)) return Number(s);
  if (/^-?\d+\.\d+$/.test(s)) return Number(s);
  if (s.startsWith("[") && s.endsWith("]")) {
    const inner = s.slice(1, -1).trim();
    if (!inner) return [];
    const items = [];
    let current = "";
    let quote = null;
    for (let i = 0; i < inner.length; i += 1) {
      const ch = inner[i];
      if (quote) {
        if (ch === quote && inner[i - 1] !== "\\") {
          quote = null;
        }
        current += ch;
      } else if (ch === '"' || ch === "'") {
        quote = ch;
        current += ch;
      } else if (ch === ",") {
        const piece = stripQuotes(current);
        if (piece !== "") items.push(piece);
        current = "";
      } else {
        current += ch;
      }
    }
    const tail = stripQuotes(current);
    if (tail !== "") items.push(tail);
    return items;
  }
  return stripQuotes(s);
}

/**
 * Parse a lightweight YAML front matter block safely without Node dependencies.
 * Fails closed by returning `{ ok: false }` when opening delimiter has no closing `---`.
 */
export function parseFrontMatter(text) {
  if (typeof text !== "string") {
    return { ok: false, meta: {}, body: "" };
  }
  const normalized = text.replace(/\r\n/g, "\n");
  if (!normalized.startsWith("---\n") && normalized !== "---") {
    return { ok: true, meta: {}, body: normalized };
  }
  const endIdx = normalized.indexOf("\n---", 3);
  if (endIdx === -1) {
    return { ok: false, meta: {}, body: "" };
  }
  const afterClose = normalized.indexOf("\n", endIdx + 1);
  const rawYaml = normalized.slice(4, endIdx);
  const body = afterClose === -1 ? "" : normalized.slice(afterClose + 1);

  const meta = {};
  const lines = rawYaml.split("\n");
  let listKey = null;
  for (let i = 0; i < lines.length; i += 1) {
    const line = lines[i];
    if (!line.trim() || line.trim().startsWith("#")) continue;

    const listMatch = line.match(/^\s*-\s+(.*)$/);
    if (listMatch && listKey) {
      if (!Array.isArray(meta[listKey])) meta[listKey] = [];
      meta[listKey].push(parseScalar(listMatch[1]));
      continue;
    }

    const kvMatch = line.match(/^([A-Za-z_][A-Za-z0-9_-]*):\s*(.*)$/);
    if (!kvMatch) {
      // Nested map line (such as evidence_hashes:) is skipped safely without crashing.
      if (/^\s+/.test(line)) continue;
      return { ok: false, meta: {}, body: "" };
    }
    const key = kvMatch[1];
    const valueRaw = kvMatch[2].trim();
    if (valueRaw === "") {
      meta[key] = [];
      listKey = key;
    } else {
      meta[key] = parseScalar(valueRaw);
      listKey = null;
    }
  }
  return { ok: true, meta, body };
}

/**
 * Fail-closed PRIV-06 predicate: returns true if an entry is private,
 * local_private, restricted, or missing metadata.
 */
export function isPrivateEntry(meta) {
  if (!meta || typeof meta !== "object") return true;
  for (const key of ["visibility", "privacy_tier", "sensitivity", "scope_id"]) {
    const val = String(meta[key] ?? "").trim().toLowerCase();
    if (val && val !== "public") return true;
  }

  if (meta.local_private === true || String(meta.local_private ?? "").toLowerCase() === "true") {
    return true;
  }
  if (meta.private === true || String(meta.private ?? "").toLowerCase() === "true") {
    return true;
  }
  if (meta.is_private === true || String(meta.is_private ?? "").toLowerCase() === "true") {
    return true;
  }
  return false;
}

/**
 * Mask obvious credential patterns before showing or relaying untrusted text.
 */
export function redactSecrets(text) {
  let out = String(text ?? "");
  for (const pat of SECRET_PATTERNS) {
    out = out.replace(new RegExp(pat.source, "g"), "[REDACTED]");
  }
  return out;
}

/**
 * Safe truncation for compact GPUI cards and relay notices.
 */
export function truncateText(text, maxLen = 140) {
  const clean = String(text ?? "").replace(/\s+/g, " ").trim();
  if (clean.length <= maxLen) return clean;
  return clean.slice(0, Math.max(0, maxLen - 1)).trimEnd() + "…";
}

function normalizePath(p) {
  return String(p ?? "").replace(/\\/g, "/").replace(/\/+$/, "");
}

function joinPath(base, rel) {
  const b = normalizePath(base);
  const r = String(rel ?? "").replace(/\\/g, "/").replace(/^\/+/, "");
  if (!b) return r;
  if (!r) return b;
  return `${b}/${r}`;
}

export function resolveRelativePath(baseCwd, rawPath) {
  const p = String(rawPath ?? "").replace(/\\/g, "/").trim();
  if (!p) return "";
  if (p.startsWith("/") || /^[A-Za-z]:\//.test(p)) return p;
  if (!baseCwd) return p;
  return joinPath(baseCwd, p);
}

/**
 * Parse a cns+repo://<repo_id>/<artifact> URI.
 */
export function parseCnsRepoUri(raw) {
  const s = String(raw ?? "").trim();
  const match = s.match(CNS_URI_RE);
  if (!match) return null;
  const repoId = decodeURIComponent(match[1]);
  const artifact = decodeURIComponent(match[2] || "");
  const query = {};
  if (match[3]) {
    for (const pair of match[3].split("&")) {
      if (!pair) continue;
      const eq = pair.indexOf("=");
      if (eq === -1) {
        query[decodeURIComponent(pair)] = "true";
      } else {
        query[decodeURIComponent(pair.slice(0, eq))] = decodeURIComponent(pair.slice(eq + 1));
      }
    }
  }
  const cardMatch = artifact.match(CARD_PATH_RE);
  const boardMatch = artifact.match(BOARD_PATH_RE);
  const epicOnlyMatch = artifact.match(/^specs\/(EPIC_[^/]+)\/?$/);

  let kind = "artifact";
  let epicId = null;
  let cardId = null;
  if (cardMatch) {
    kind = "card";
    epicId = cardMatch[2];
    cardId = cardMatch[4];
  } else if (boardMatch) {
    kind = "board";
  } else if (epicOnlyMatch) {
    kind = "epic";
    epicId = epicOnlyMatch[1];
  }

  return {
    uri: s,
    repoId,
    artifact,
    kind,
    epicId,
    cardId,
    query,
  };
}

/**
 * Parse a local or relative SwarmCNS card path.
 */
export function parseCardPath(raw) {
  const s = String(raw ?? "").replace(/\\/g, "/").trim();
  const match = s.match(CARD_PATH_RE);
  if (!match) return null;
  return {
    path: s,
    relativePath: match[1],
    epicId: match[2],
    metaDir: match[3],
    cardId: match[4],
  };
}

/**
 * Parse a .cns-board/*.jsonl path.
 */
export function parseBoardPath(raw) {
  const s = String(raw ?? "").replace(/\\/g, "/").trim();
  const match = s.match(BOARD_PATH_RE);
  if (!match) return null;
  return {
    path: s,
    relativePath: match[1],
    file: match[2],
  };
}

export function parseEpicMarkdown(text, fallbackId) {
  const parsed = parseFrontMatter(text);
  if (!parsed.ok) return { ok: false, excludedPrivate: false, epic: null };
  const meta = parsed.meta;
  if (isPrivateEntry(meta)) {
    return { ok: true, excludedPrivate: true, epic: null };
  }
  const id = String(meta.id || fallbackId || "").trim();
  if (!id) return { ok: false, excludedPrivate: false, epic: null };
  return {
    ok: true,
    excludedPrivate: false,
    epic: {
      id,
      title: String(meta.title || id),
      status: String(meta.status || "active").toLowerCase(),
      visibility: String(meta.visibility || "public").toLowerCase(),
      scope: String(meta.scope || ""),
      updated: String(meta.updated || meta.created || ""),
    },
  };
}

export function parseStateMarkdown(text) {
  const normalized = String(text ?? "").replace(/\r\n/g, "\n");
  const stampMatch = normalized.match(/Last checkpoint:\s*\*\*([^*]+)\*\*/i);
  const summaryMatch = normalized.match(/todo\s+\*\*(\d+)\*\*.*?in progress\s+\*\*(\d+)\*\*.*?blocked\s+\*\*(\d+)\*\*.*?done\s+\*\*(\d+)\*\*/i);
  return {
    lastCheckpoint: stampMatch ? stampMatch[1].trim() : "",
    counts: summaryMatch
      ? {
          todo: Number(summaryMatch[1]),
          in_progress: Number(summaryMatch[2]),
          blocked: Number(summaryMatch[3]),
          done: Number(summaryMatch[4]),
        }
      : null,
  };
}

export function parseCardMarkdown(text, fallbackId, epicId, options = {}) {
  const includePrivate = options.includePrivate === true;
  const parsed = parseFrontMatter(text);
  if (!parsed.ok) {
    return { ok: false, excludedPrivate: true, card: null };
  }
  const meta = parsed.meta;
  const priv = isPrivateEntry(meta);
  if (priv && !includePrivate) {
    return { ok: true, excludedPrivate: true, card: null };
  }
  const id = String(meta.id || fallbackId || "").trim();
  if (!id) return { ok: false, excludedPrivate: false, card: null };
  const status = String(meta.status || "todo").toLowerCase();
  const dependsOn = Array.isArray(meta.depends_on)
    ? meta.depends_on.map((d) => String(d).trim()).filter(Boolean)
    : [];
  const ownsPaths = Array.isArray(meta.owns_paths)
    ? meta.owns_paths.map((p) => String(p).trim()).filter(Boolean)
    : [];

  return {
    ok: true,
    excludedPrivate: false,
    card: {
      id,
      uid: epicId ? `${epicId}:${id}` : id,
      epic: String(epicId || meta.epic || ""),
      title: redactSecrets(String(meta.title || id)),
      stage: String(meta.stage || ""),
      lane: String(meta.lane || ""),
      gate: meta.gate ? String(meta.gate) : null,
      status,
      agent: meta.agent ? String(meta.agent) : null,
      owner: meta.owner ? String(meta.owner) : null,
      dependsOn,
      ownsPaths,
      visibility: String(meta.visibility || (priv ? "private" : "public")).toLowerCase(),
      isPrivate: priv,
      updated: String(meta.updated || meta.created || ""),
      spec: Array.isArray(meta.spec) ? meta.spec.map(String) : meta.spec ? [String(meta.spec)] : [],
      excerpt: redactSecrets(truncateText(parsed.body.replace(/^#+\s.*$/gm, ""), 280)),
      path: options.path || "",
    },
  };
}

export function parseBoardMessages(jsonlText, options = {}) {
  const includePrivate = options.includePrivate === true;
  const privateEpicIds = options.privateEpicIds instanceof Set ? options.privateEpicIds : null;
  const privateCardIds = options.privateCardIds instanceof Set ? options.privateCardIds : null;
  const privateCardUids = options.privateCardUids instanceof Set ? options.privateCardUids : null;
  const limit = Number(options.limit || MAX_BOARD_MESSAGES);
  const lines = String(jsonlText ?? "").split(/\r?\n/);
  const messages = [];
  let excludedPrivate = 0;
  let skippedInvalid = 0;

  for (let i = 0; i < lines.length; i += 1) {
    const raw = lines[i].trim();
    if (!raw) continue;
    let row;
    try {
      row = JSON.parse(raw);
    } catch {
      skippedInvalid += 1;
      continue;
    }
    if (!row || typeof row !== "object") {
      skippedInvalid += 1;
      continue;
    }
    const rowEpic = row.epic ? String(row.epic).trim() : "";
    const rowCard = row.card ? String(row.card).trim() : "";
    const refsPrivate = Boolean(
      (rowEpic && privateEpicIds && privateEpicIds.has(rowEpic))
      || (rowCard && privateCardIds && privateCardIds.has(rowCard))
      || (rowEpic && rowCard && privateCardUids && privateCardUids.has(`${rowEpic}:${rowCard}`)),
    );
    if ((isPrivateEntry({ visibility: row.visibility || "public", ...row }) || refsPrivate) && !includePrivate) {
      excludedPrivate += 1;
      continue;
    }
    messages.push({
      id: String(row.id || `msg-${i + 1}`),
      ts: String(row.ts || ""),
      fromAgent: String(row.from_agent || row.sender || "unknown"),
      fromUser: row.from_user ? String(row.from_user) : null,
      to: String(row.to || "all"),
      epic: row.epic ? String(row.epic) : null,
      card: row.card ? String(row.card) : null,
      kind: String(row.kind || "note").toLowerCase(),
      priority: String(row.priority || "normal").toLowerCase(),
      message: redactSecrets(String(row.message || row.body || "")),
      paths: Array.isArray(row.paths) ? row.paths.map(String) : [],
      needsHuman: Boolean(row.needs_human),
      requiresCheckin: Boolean(row.requires_checkin),
      approvalState: String(row.approval_state || "approved").toLowerCase(),
    });
  }

  messages.sort((a, b) => (a.ts < b.ts ? 1 : a.ts > b.ts ? -1 : 0));
  return {
    messages: messages.slice(0, Math.max(1, limit)),
    total: messages.length,
    excludedPrivate,
    skippedInvalid,
  };
}

export function parseRaceManifest(jsonText, fallbackId, options = {}) {
  const includePrivate = options.includePrivate === true;
  const privateEpicIds = options.privateEpicIds instanceof Set ? options.privateEpicIds : null;
  const privateCardIds = options.privateCardIds instanceof Set ? options.privateCardIds : null;
  const privateCardUids = options.privateCardUids instanceof Set ? options.privateCardUids : null;
  let data;
  try {
    data = JSON.parse(String(jsonText ?? ""));
  } catch {
    return { ok: false, excludedPrivate: false, race: null };
  }
  if (!data || typeof data !== "object" || !Array.isArray(data.slots)) {
    return { ok: false, excludedPrivate: false, race: null };
  }
  const raceEpic = data.epic ? String(data.epic).trim() : "";
  const raceCard = data.card_id ? String(data.card_id).trim() : "";
  const refsPrivate = Boolean(
    (raceEpic && privateEpicIds && privateEpicIds.has(raceEpic))
    || (raceCard && privateCardIds && privateCardIds.has(raceCard))
    || (raceEpic && raceCard && privateCardUids && privateCardUids.has(`${raceEpic}:${raceCard}`)),
  );
  if ((isPrivateEntry({ visibility: data.visibility || "public", ...data }) || refsPrivate) && !includePrivate) {
    return { ok: true, excludedPrivate: true, race: null };
  }
  const raceId = String(data.race_id || fallbackId || "").trim();
  if (!raceId) return { ok: false, excludedPrivate: false, race: null };

  const slots = data.slots.map((s, idx) => {
    const portBase = Number.isFinite(Number(s.port_base)) ? Number(s.port_base) : null;
    const portSpan = Number.isFinite(Number(s.port_span)) ? Number(s.port_span) : null;
    const portEnd = Number.isFinite(Number(s.port_end))
      ? Number(s.port_end)
      : portBase !== null && portSpan !== null
        ? portBase + portSpan - 1
        : null;
    return {
      slot: Number.isFinite(Number(s.slot)) ? Number(s.slot) : idx + 1,
      label: String(s.label || `slot-${idx + 1}`),
      branch: String(s.branch || ""),
      worktreePath: s.worktree_path ? String(s.worktree_path) : null,
      portBase,
      portSpan,
      portEnd,
      status: String(s.status || "unknown").toLowerCase(),
      verifyState: String(s.verify_state || s.verification_state || "not_run").toLowerCase(),
      headSha: s.head_sha ? String(s.head_sha).slice(0, 10) : null,
      commitsAhead: Number.isFinite(Number(s.commits_ahead)) ? Number(s.commits_ahead) : 0,
      dirtyCount: Number.isFinite(Number(s.dirty_count)) ? Number(s.dirty_count) : 0,
      readOnly: Boolean(s.read_only),
      error: s.error ? redactSecrets(String(s.error)) : null,
    };
  });

  return {
    ok: true,
    excludedPrivate: false,
    race: {
      raceId,
      epic: data.epic ? String(data.epic) : null,
      cardId: data.card_id ? String(data.card_id) : null,
      baseRef: String(data.base_ref || "main"),
      forkSha: data.fork_sha ? String(data.fork_sha).slice(0, 10) : "",
      status: String(data.status || "active").toLowerCase(),
      createdAt: String(data.created_at || ""),
      readOnlyVerifier: Boolean(data.read_only_verifier),
      slots,
    },
  };
}

function getLabelsMap(term) {
  if (!term || typeof term !== "object") return {};
  if (term.labels && typeof term.labels === "object") return term.labels;
  if (term.tags && typeof term.tags === "object") return term.tags;
  return {};
}

function getTerminalAddress(term) {
  if (!term || typeof term !== "object") return "";
  return String(term.address || term.id || term.terminal || term.name || "");
}

function extractBranch(obj) {
  if (!obj || typeof obj !== "object") return "";
  return String(obj.branch || obj.git_branch || obj.labels?.["git.branch"] || "");
}

function portRangeText(portBase, portEnd, portSpan) {
  if (portBase === null || portBase === undefined || !Number.isFinite(Number(portBase))) return "";
  const base = Number(portBase);
  const end = Number.isFinite(Number(portEnd))
    ? Number(portEnd)
    : Number.isFinite(Number(portSpan))
      ? base + Number(portSpan) - 1
      : null;
  return end !== null ? `${base}-${end}` : String(base);
}

const AGENT_STATUS_PRIORITY = {
  blocked: 0,
  error: 1,
  working: 2,
  done: 3,
  idle: 4,
  unknown: 5,
};

/**
 * Correlate live Herdr spaces(), agents(), panes(), and terminals() with
 * SwarmCNS cns.* labels, worktree races, and epic cards.
 */
export function correlateFleet(
  liveSpaces = [],
  liveAgents = [],
  livePanes = [],
  liveTerminals = [],
  epics = [],
  races = [],
) {
  const terminalsByAddr = new Map();
  for (const term of Array.isArray(liveTerminals) ? liveTerminals : []) {
    const addr = getTerminalAddress(term);
    if (addr) terminalsByAddr.set(addr, term);
  }

  const slotByPath = new Map();
  for (const race of Array.isArray(races) ? races : []) {
    for (const slot of race.slots || []) {
      if (slot.worktreePath) {
        slotByPath.set(normalizePath(slot.worktreePath), { race, slot });
      }
    }
  }

  const cardByKey = new Map();
  for (const epic of Array.isArray(epics) ? epics : []) {
    for (const card of epic.cards || []) {
      cardByKey.set(`${epic.id}:${card.id}`, card);
      if (!cardByKey.has(card.id)) cardByKey.set(card.id, card);
    }
  }

  const spaceById = new Map();
  for (const sp of Array.isArray(liveSpaces) ? liveSpaces : []) {
    if (sp && sp.id) spaceById.set(String(sp.id), sp);
  }

  const agentByTerminal = new Map();
  for (const ag of Array.isArray(liveAgents) ? liveAgents : []) {
    const addr = String(ag.terminal || ag.address || ag.id || "");
    if (addr) agentByTerminal.set(addr, ag);
  }

  const matchedCardToTerminal = {};
  const paneMetaById = {};
  const fleet = [];
  const seenTerminals = new Set();

  const buildEntry = (addr, ag, term, pane) => {
    const labels = getLabelsMap(term);
    const cwd = normalizePath(term?.cwd || ag?.cwd || pane?.cwd || "");
    let epicId = labels["cns.epic"] || "";
    let cardId = labels["cns.card"] || "";
    let raceId = labels["cns.race"] || "";
    let slotLabel = labels["cns.slot"] || "";
    let portBase = labels["cns.port_base"] !== undefined ? Number(labels["cns.port_base"]) : null;
    let portEnd = labels["cns.port_end"] !== undefined ? Number(labels["cns.port_end"]) : null;
    if (!Number.isFinite(portBase)) portBase = null;
    if (!Number.isFinite(portEnd)) portEnd = null;

    if (cwd) {
      for (const [wtPath, info] of slotByPath.entries()) {
        if (cwd === wtPath || cwd.startsWith(wtPath + "/")) {
          if (!raceId) raceId = info.race.raceId;
          if (!slotLabel) slotLabel = info.slot.label;
          if (!epicId && info.race.epic) epicId = info.race.epic;
          if (!cardId && info.race.cardId) cardId = info.race.cardId;
          if (portBase === null && info.slot.portBase !== null) portBase = info.slot.portBase;
          if (portEnd === null && info.slot.portEnd !== null) portEnd = info.slot.portEnd;
          break;
        }
      }
    }

    const cardObj = cardId ? cardByKey.get(epicId ? `${epicId}:${cardId}` : cardId) || cardByKey.get(cardId) : null;
    const status = String(ag?.status || term?.status || labels["cns.status"] || "idle").toLowerCase();
    const branch = extractBranch(term) || extractBranch(pane) || extractBranch(ag);
    const spaceId = String(pane?.space || ag?.space || labels["herdr.space"] || "");
    const spaceName = spaceById.get(spaceId)?.name || spaceId;
    const ownsPaths = cardObj ? cardObj.ownsPaths : [];
    const portLabel = portRangeText(portBase, portEnd, null);

    if (cardId && addr) {
      matchedCardToTerminal[epicId ? `${epicId}:${cardId}` : cardId] = addr;
      if (!matchedCardToTerminal[cardId]) matchedCardToTerminal[cardId] = addr;
    }

    const entry = {
      terminal: addr,
      name: String(ag?.name || term?.name || labels["cns.name"] || addr),
      program: String(ag?.program || term?.program || ""),
      status,
      branch,
      cwd,
      spaceId,
      spaceName,
      paneId: String(pane?.id || ag?.pane || ""),
      epicId,
      cardId,
      raceId,
      slotLabel,
      portBase,
      portEnd,
      portLabel,
      ownsPaths,
      parentTerminal: labels["cns.parent"] || "",
      lastLine: redactSecrets(truncateText(ag?.last_line || ag?.lastLine || "", 120)),
      isCnsBound: Boolean(epicId || cardId || raceId),
    };

    if (entry.paneId) paneMetaById[entry.paneId] = entry;
    if (addr) paneMetaById[addr] = entry;
    return entry;
  };

  const paneByTerminal = new Map();
  for (const p of Array.isArray(livePanes) ? livePanes : []) {
    const addr = String(p.terminal || p.address || "");
    if (addr) paneByTerminal.set(addr, p);
  }

  for (const term of Array.isArray(liveTerminals) ? liveTerminals : []) {
    const addr = getTerminalAddress(term);
    if (!addr) continue;
    seenTerminals.add(addr);
    fleet.push(buildEntry(addr, agentByTerminal.get(addr), term, paneByTerminal.get(addr)));
  }

  for (const ag of Array.isArray(liveAgents) ? liveAgents : []) {
    const addr = String(ag.terminal || ag.address || ag.id || "");
    if (!addr || seenTerminals.has(addr)) continue;
    seenTerminals.add(addr);
    fleet.push(buildEntry(addr, ag, terminalsByAddr.get(addr), paneByTerminal.get(addr)));
  }

  fleet.sort((a, b) => {
    const pa = AGENT_STATUS_PRIORITY[a.status] ?? 5;
    const pb = AGENT_STATUS_PRIORITY[b.status] ?? 5;
    if (pa !== pb) return pa - pb;
    if (a.isCnsBound !== b.isCnsBound) return a.isCnsBound ? -1 : 1;
    return a.terminal.localeCompare(b.terminal);
  });

  const agentOrder = fleet.filter((item) => agentByTerminal.has(item.terminal)).map((item) => item.terminal);

  return {
    fleet,
    paneMetaById,
    cardToTerminal: matchedCardToTerminal,
    agentOrder,
  };
}

export function getPrimarySpace() {
  try {
    const list = spaces();
    if (!Array.isArray(list) || list.length === 0) return null;
    return list.find((s) => s.active || s.focused || s.selected) || list[0];
  } catch {
    return null;
  }
}

async function safeListDir(dirPath, options = {}) {
  try {
    const res = await exec("ls", ["-1", dirPath], {
      on: options.on || null,
      timeout: 5000,
    });
    if (!res || res.code !== 0 || !res.stdout) return [];
    return res.stdout
      .split(/\r?\n/)
      .map((l) => l.trim())
      .filter(Boolean);
  } catch {
    return [];
  }
}

async function safeRead(path, options = {}) {
  try {
    return await readTextFile(path, options.on ? { on: options.on } : undefined);
  } catch {
    return null;
  }
}

async function safeHcTerminals() {
  try {
    const fromHost = terminals();
    if (Array.isArray(fromHost) && fromHost.length > 0) return fromHost;
  } catch {
    // Fall through to hc CLI query below.
  }
  try {
    const res = await hc(["ls", "--json"]);
    if (!res || res.code !== 0 || !res.stdout) return [];
    const parsed = JSON.parse(res.stdout);
    if (Array.isArray(parsed)) return parsed;
    if (Array.isArray(parsed?.terminals)) return parsed.terminals;
    return [];
  } catch {
    return [];
  }
}

function safeCallList(fn) {
  try {
    const out = fn();
    return Array.isArray(out) ? out : [];
  } catch {
    return [];
  }
}

/**
 * Load a complete standalone SwarmCNS workspace snapshot without requiring `cns` CLI.
 * Enforces PRIV-06 fail-closed filtering by default (`includePrivate: false`).
 */
export async function loadWorkspaceSnapshot(rootDir, options = {}) {
  const activeSpace = getPrimarySpace();
  const root = normalizePath(rootDir || activeSpace?.cwd || activeSpace?.path || "");
  const onMachine = options.on ?? activeSpace?.machine ?? null;
  const includePrivate = options.includePrivate === true;

  const liveSpaces = safeCallList(spaces);
  const liveAgents = safeCallList(agents);
  const livePanes = safeCallList(panes);
  const liveTerminals = await safeHcTerminals();

  const privacy = {
    priv06Enforced: !includePrivate,
    excludedEpics: 0,
    excludedCards: 0,
    excludedMessages: 0,
    excludedRaces: 0,
  };

  const epics = [];
  const races = [];
  const privateEpicIds = new Set();
  const privateCardIds = new Set();
  const privateCardUids = new Set();
  let board = { messages: [], total: 0, excludedPrivate: 0, skippedInvalid: 0 };
  let boardPath = "";
  let cnsAvailable = false;

  if (root) {
    // 1. Epics & cards from specs/EPIC_*/_(cns|eos)/
    // Scan ALL EPIC_* directories first so PRIV-06 privateEpicIds/privateCardIds never
    // miss private epics beyond the display cap, and active/newest epics sort first.
    const specsDir = joinPath(root, "specs");
    const allSpecEntries = (await safeListDir(specsDir, { on: onMachine }))
      .filter((name) => name.startsWith("EPIC_"));

    const discoveredPublicEpics = [];
    for (const epicName of allSpecEntries) {
      let metaDirName = "_cns";
      let epicText = await safeRead(joinPath(specsDir, `${epicName}/_cns/EPIC.md`), { on: onMachine });
      if (epicText === null) {
        metaDirName = "_eos";
        epicText = await safeRead(joinPath(specsDir, `${epicName}/_eos/EPIC.md`), { on: onMachine });
      }
      if (epicText === null) continue;

      const epicResult = parseEpicMarkdown(epicText, epicName);
      if (!epicResult.ok) {
        privateEpicIds.add(epicName);
        if (!includePrivate) privacy.excludedEpics += 1;
        continue;
      }
      if (epicResult.excludedPrivate && !includePrivate) {
        privacy.excludedEpics += 1;
        privateEpicIds.add(epicName);
        if (epicResult.epic?.id) privateEpicIds.add(epicResult.epic.id);
        continue;
      }
      if (!epicResult.epic) continue;
      discoveredPublicEpics.push({ epicName, metaDirName, epic: epicResult.epic });
    }

    const epicStatusRank = (st) => {
      if (st === "active" || st === "in_progress") return 0;
      if (st === "planned" || st === "todo") return 1;
      if (st === "deferred") return 2;
      return 3; // complete / archived / superseded
    };
    discoveredPublicEpics.sort((a, b) => {
      const ra = epicStatusRank(a.epic.status);
      const rb = epicStatusRank(b.epic.status);
      if (ra !== rb) return ra - rb;
      return b.epic.id.localeCompare(a.epic.id);
    });

    // Scan cards for private-index completeness across active/visible epics and any
    // epics outside the display cap whose work/ contains private cards.
    const selectedEpicNames = new Set(discoveredPublicEpics.slice(0, MAX_EPICS).map((e) => e.epicName));
    for (const entry of discoveredPublicEpics) {
      const { epicName, metaDirName, epic } = entry;
      const includeInDisplay = selectedEpicNames.has(epicName);

      const workDir = joinPath(specsDir, `${epicName}/${metaDirName}/work`);
      const workFiles = (await safeListDir(workDir, { on: onMachine }))
        .filter((f) => f.endsWith(".md"))
        .slice(0, MAX_CARDS_PER_EPIC);

      const cards = [];
      const counts = { todo: 0, in_progress: 0, blocked: 0, done: 0, other: 0 };
      for (const wf of workFiles) {
        const cardPath = joinPath(workDir, wf);
        const cardText = await safeRead(cardPath, { on: onMachine });
        if (!cardText) continue;
        const fallbackCardId = wf.replace(/\.md$/, "");
        const cardResult = parseCardMarkdown(cardText, fallbackCardId, epicName, {
          includePrivate,
          path: cardPath,
        });
        if (cardResult.excludedPrivate && !includePrivate) {
          privacy.excludedCards += 1;
          privateCardIds.add(fallbackCardId);
          privateCardUids.add(`${epicName}:${fallbackCardId}`);
          if (cardResult.card?.id) {
            privateCardIds.add(cardResult.card.id);
            privateCardUids.add(`${epicName}:${cardResult.card.id}`);
          }
          continue;
        }
        if (!cardResult.ok || !cardResult.card) continue;
        if (!includeInDisplay) continue;
        const c = cardResult.card;
        if (c.status === "todo") counts.todo += 1;
        else if (c.status === "in_progress") counts.in_progress += 1;
        else if (c.status === "blocked") counts.blocked += 1;
        else if (c.status === "done") counts.done += 1;
        else counts.other += 1;
        cards.push(c);
      }

      if (!includeInDisplay) continue;
      const stateText = await safeRead(joinPath(specsDir, `${epicName}/${metaDirName}/STATE.md`), { on: onMachine });
      const stateInfo = stateText ? parseStateMarkdown(stateText) : { lastCheckpoint: "", counts: null };

      const statusRank = { blocked: 0, in_progress: 1, todo: 2, done: 3 };
      cards.sort((a, b) => {
        const ra = statusRank[a.status] ?? 4;
        const rb = statusRank[b.status] ?? 4;
        if (ra !== rb) return ra - rb;
        return a.id.localeCompare(b.id);
      });

      epics.push({
        ...epic,
        metaDir: metaDirName,
        lastCheckpoint: stateInfo.lastCheckpoint,
        counts,
        totalCards: cards.length,
        cards,
      });
    }

    // 2. Board feed from .cns-board/messages.jsonl (fallback .eos-board/messages.jsonl)
    const primaryBoardPath = joinPath(root, ".cns-board/messages.jsonl");
    let boardText = await safeRead(primaryBoardPath, { on: onMachine });
    if (boardText !== null) {
      boardPath = primaryBoardPath;
    } else {
      const legacyBoardPath = joinPath(root, ".eos-board/messages.jsonl");
      boardText = await safeRead(legacyBoardPath, { on: onMachine });
      if (boardText !== null) boardPath = legacyBoardPath;
    }
    if (boardText !== null) {
      board = parseBoardMessages(boardText, {
        includePrivate,
        privateEpicIds,
        privateCardIds,
        privateCardUids,
        limit: MAX_BOARD_MESSAGES,
      });
      privacy.excludedMessages = board.excludedPrivate;
    }

    // 3. Worktree races from .cns-local/worktree_races/*.json (fallback .eos-local/)
    let raceDir = joinPath(root, ".cns-local/worktree_races");
    let raceFiles = (await safeListDir(raceDir, { on: onMachine })).filter((f) => f.endsWith(".json"));
    if (raceFiles.length === 0) {
      raceDir = joinPath(root, ".eos-local/worktree_races");
      raceFiles = (await safeListDir(raceDir, { on: onMachine })).filter((f) => f.endsWith(".json"));
    }
    for (const rf of raceFiles.slice(0, MAX_RACES)) {
      const raw = await safeRead(joinPath(raceDir, rf), { on: onMachine });
      if (!raw) continue;
      const raceRes = parseRaceManifest(raw, rf.replace(/\.json$/, ""), {
        includePrivate,
        privateEpicIds,
        privateCardIds,
        privateCardUids,
      });
      if (raceRes.excludedPrivate && !includePrivate) {
        privacy.excludedRaces += 1;
        continue;
      }
      if (raceRes.ok && raceRes.race) races.push(raceRes.race);
    }
    races.sort((a, b) => (a.createdAt < b.createdAt ? 1 : a.createdAt > b.createdAt ? -1 : 0));

    if (options.probeCns) {
      try {
        const probe = await exec("cns", ["--version"], { cwd: root, on: onMachine, timeout: 2000 });
        cnsAvailable = Boolean(probe && probe.code === 0);
      } catch {
        cnsAvailable = false;
      }
    }
  }

  const correlated = correlateFleet(liveSpaces, liveAgents, livePanes, liveTerminals, epics, races);

  const summary = epics.reduce(
    (acc, ep) => {
      acc.epics += 1;
      acc.todo += ep.counts.todo;
      acc.inProgress += ep.counts.in_progress;
      acc.blocked += ep.counts.blocked;
      acc.done += ep.counts.done;
      acc.totalCards += ep.totalCards;
      return acc;
    },
    { epics: 0, todo: 0, inProgress: 0, blocked: 0, done: 0, totalCards: 0 },
  );

  const activeRaces = races.filter((r) => r.status === "active").length;
  const boardAlerts = board.messages.filter(
    (m) => m.needsHuman || m.priority === "high" || m.priority === "urgent" || m.kind === "blocker" || m.kind === "escalation",
  ).length;

  return {
    root,
    spaceName: activeSpace?.name || (root ? root.split("/").pop() : "No workspace"),
    loadedAt: Date.now(),
    cnsAvailable,
    epics,
    races,
    board,
    boardPath,
    summary: {
      ...summary,
      activeRaces,
      totalRaces: races.length,
      boardMessages: board.total,
      boardAlerts,
      fleetCount: correlated.fleet.length,
      cnsBoundCount: correlated.fleet.filter((f) => f.isCnsBound).length,
    },
    privacy,
    fleet: correlated.fleet,
    paneMetaById: correlated.paneMetaById,
    cardToTerminal: correlated.cardToTerminal,
    agentOrder: correlated.agentOrder,
  };
}

/**
 * Load and PRIV-06-filter content for the SwarmCNS Inspector overlay.
 */
export async function loadInspectorTarget(target, rootDir, options = {}) {
  if (!target) {
    return { kind: "empty", title: "SwarmCNS Inspector", subtitle: "Select a card, race, board message, or terminal link." };
  }

  const rawPath = typeof target === "string" ? target : String(target.path || target.uri || "");
  const uriInfo = target.uri ? parseCnsRepoUri(target.uri) : parseCnsRepoUri(rawPath);
  const cardInfo = target.cardInfo || parseCardPath(uriInfo?.artifact || rawPath);
  const boardInfo = target.boardInfo || parseBoardPath(uriInfo?.artifact || rawPath);

  if (typeof target === "object" && target.kind === "card" && target.card) {
    return {
      kind: "card",
      title: `${target.card.epic ? target.card.epic + ":" : ""}${target.card.id}`,
      subtitle: target.card.title,
      card: target.card,
      uri: uriInfo?.uri || "",
      privacyFiltered: true,
    };
  }

  if (typeof target === "object" && target.kind === "board_message" && target.message) {
    return {
      kind: "board_message",
      title: `${target.message.kind.toUpperCase()} · ${target.message.fromAgent}`,
      subtitle: target.message.ts || "",
      message: target.message,
      privacyFiltered: true,
    };
  }

  if (cardInfo) {
    const baseRoot = rootDir || options.cwd || "";
    const resolved = resolveRelativePath(baseRoot, cardInfo.path);
    // Fail-closed PRIV-06 parent epic check: a card inside a private or malformed epic
    // MUST be withheld even when the card file itself omits `visibility: private`.
    const metaDirName = cardInfo.metaDir || "_cns";
    const parentEpicPath = resolveRelativePath(baseRoot, `specs/${cardInfo.epicId}/${metaDirName}/EPIC.md`);
    let parentEpicText = await safeRead(parentEpicPath, { on: options.on || null });
    if (parentEpicText === null && metaDirName === "_cns") {
      parentEpicText = await safeRead(
        resolveRelativePath(baseRoot, `specs/${cardInfo.epicId}/_eos/EPIC.md`),
        { on: options.on || null },
      );
    }
    if (parentEpicText !== null) {
      const parentParsed = parseEpicMarkdown(parentEpicText, cardInfo.epicId);
      if (!parentParsed.ok || parentParsed.excludedPrivate) {
        return {
          kind: "private_redacted",
          title: `${cardInfo.epicId}:${cardInfo.cardId}`,
          subtitle: "Filtered by PRIV-06",
          detail: "This card belongs to a private or unreadable epic and is withheld from the shared inspector overlay.",
        };
      }
    }

    const content = await safeRead(resolved, { on: options.on || null });
    if (content === null) {
      return {
        kind: "missing",
        title: `${cardInfo.epicId}:${cardInfo.cardId}`,
        subtitle: resolved,
        detail: "Card file could not be read locally.",
      };
    }
    const parsed = parseCardMarkdown(content, cardInfo.cardId, cardInfo.epicId, {
      includePrivate: false,
      path: resolved,
    });
    if (parsed.excludedPrivate) {
      return {
        kind: "private_redacted",
        title: `${cardInfo.epicId}:${cardInfo.cardId}`,
        subtitle: "Filtered by PRIV-06",
        detail: "This card is marked private or local_private and is withheld from the shared inspector overlay.",
      };
    }
    if (!parsed.ok || !parsed.card) {
      return {
        kind: "error",
        title: `${cardInfo.epicId}:${cardInfo.cardId}`,
        subtitle: resolved,
        detail: "Card front matter could not be parsed cleanly.",
      };
    }
    return {
      kind: "card",
      title: `${parsed.card.epic}:${parsed.card.id}`,
      subtitle: parsed.card.title,
      card: parsed.card,
      uri: uriInfo?.uri || "",
      privacyFiltered: true,
    };
  }

  if (boardInfo) {
    const baseRoot = rootDir || options.cwd || "";
    const resolved = resolveRelativePath(baseRoot, boardInfo.path);
    const content = await safeRead(resolved, { on: options.on || null });
    if (content === null) {
      return {
        kind: "missing",
        title: boardInfo.file,
        subtitle: resolved,
        detail: "Board log could not be read locally.",
      };
    }
    let privateEpicIds = options.privateEpicIds instanceof Set ? options.privateEpicIds : new Set();
    let privateCardIds = options.privateCardIds instanceof Set ? options.privateCardIds : new Set();
    let privateCardUids = options.privateCardUids instanceof Set ? options.privateCardUids : new Set();
    if (baseRoot && privateEpicIds.size === 0 && privateCardIds.size === 0) {
      const specsDir = joinPath(baseRoot, "specs");
      const allEpics = (await safeListDir(specsDir, { on: options.on || null })).filter((n) => n.startsWith("EPIC_"));
      for (const epName of allEpics) {
        let mDir = "_cns";
        let epText = await safeRead(joinPath(specsDir, `${epName}/_cns/EPIC.md`), { on: options.on || null });
        if (epText === null) {
          mDir = "_eos";
          epText = await safeRead(joinPath(specsDir, `${epName}/_eos/EPIC.md`), { on: options.on || null });
        }
        if (epText === null) continue;
        const epRes = parseEpicMarkdown(epText, epName);
        if (!epRes.ok || epRes.excludedPrivate) {
          privateEpicIds.add(epName);
          if (epRes.epic?.id) privateEpicIds.add(epRes.epic.id);
          continue;
        }
        const workFiles = (await safeListDir(joinPath(specsDir, `${epName}/${mDir}/work`), { on: options.on || null }))
          .filter((f) => f.endsWith(".md"))
          .slice(0, MAX_CARDS_PER_EPIC);
        for (const wf of workFiles) {
          const cText = await safeRead(joinPath(specsDir, `${epName}/${mDir}/work/${wf}`), { on: options.on || null });
          if (!cText) continue;
          const cid = wf.replace(/\.md$/, "");
          const cRes = parseCardMarkdown(cText, cid, epName, { includePrivate: false });
          if (cRes.excludedPrivate) {
            privateCardIds.add(cid);
            privateCardUids.add(`${epName}:${cid}`);
            if (cRes.card?.id) {
              privateCardIds.add(cRes.card.id);
              privateCardUids.add(`${epName}:${cRes.card.id}`);
            }
          }
        }
      }
    }
    const parsed = parseBoardMessages(content, {
      includePrivate: false,
      privateEpicIds,
      privateCardIds,
      privateCardUids,
      limit: 8,
    });
    return {
      kind: "board",
      title: boardInfo.relativePath,
      subtitle: `${parsed.total} public message(s)` + (parsed.excludedPrivate ? ` · ${parsed.excludedPrivate} private filtered` : ""),
      messages: parsed.messages,
      excludedPrivate: parsed.excludedPrivate,
      privacyFiltered: true,
    };
  }

  if (uriInfo) {
    return {
      kind: "uri",
      title: `cns+repo://${uriInfo.repoId}`,
      subtitle: uriInfo.artifact || "(root)",
      uriInfo,
      privacyFiltered: true,
    };
  }

  return {
    kind: "raw",
    title: "SwarmCNS Target",
    subtitle: truncateText(rawPath || String(target), 80),
    detail: redactSecrets(truncateText(typeof target === "string" ? target : JSON.stringify(target), 320)),
  };
}
