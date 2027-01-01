import type { KnowledgeEntry } from "../api/types";
import { safeHttpUrl } from "./urls";

const URL_RE = /https?:\/\/[^\s)>\]]+/g;

function asRecord(value: unknown): Record<string, unknown> | null {
  if (value && typeof value === "object" && !Array.isArray(value)) {
    return value as Record<string, unknown>;
  }
  return null;
}

function asString(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  if (typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return "";
}

function extractUrls(text: string, extra: unknown): string[] {
  const found = new Set<string>();
  const fromText = text.match(URL_RE) ?? [];
  for (const raw of fromText) {
    const safe = safeHttpUrl(raw.replace(/[.,;]+$/, ""));
    if (safe) {
      found.add(safe);
    }
  }
  if (Array.isArray(extra)) {
    for (const item of extra) {
      const safe = safeHttpUrl(asString(item));
      if (safe) {
        found.add(safe);
      }
    }
  }
  return [...found];
}

function flattenMeta(value: unknown): Record<string, string> {
  const record = asRecord(value);
  if (!record) {
    return {};
  }
  const out: Record<string, string> = {};
  for (const [key, item] of Object.entries(record)) {
    if (typeof item === "string" || typeof item === "number" || typeof item === "boolean") {
      out[key] = String(item);
    }
  }
  return out;
}

function entryFromUnknown(value: unknown, index: number): KnowledgeEntry | null {
  if (typeof value === "string") {
    const body = value.trim();
    if (!body) {
      return null;
    }
    return {
      id: `entry-${index + 1}`,
      title: firstLine(body),
      body,
      urls: extractUrls(body, []),
      meta: {},
    };
  }
  const record = asRecord(value);
  if (!record) {
    return null;
  }
  const body =
    asString(record.content) ||
    asString(record.body) ||
    asString(record.text) ||
    asString(record.summary) ||
    asString(record.claim);
  const title =
    asString(record.title) ||
    asString(record.label) ||
    asString(record.name) ||
    firstLine(body) ||
    `Entry ${index + 1}`;
  if (!body && !title) {
    return null;
  }
  return {
    id: asString(record.id) || `entry-${index + 1}`,
    title,
    body: body || title,
    timestamp: asString(record.timestamp) || asString(record.updated_at) || undefined,
    urls: extractUrls(`${title}\n${body}`, record.urls ?? record.citations ?? record.sources),
    meta: flattenMeta(record.metadata ?? record.meta),
  };
}

function firstLine(text: string): string {
  const line = text.split("\n").find((part) => part.trim()) ?? "";
  return line.replace(/^#+\s*/, "").slice(0, 140);
}

function parseMarkdownDocument(text: string): KnowledgeEntry[] {
  const entries: KnowledgeEntry[] = [];
  const blocks = text.split(/\n(?=#{1,3}\s)/);
  if (blocks.length > 1) {
    blocks.forEach((block, index) => {
      const parsed = entryFromUnknown(block.trim(), index);
      if (parsed) {
        entries.push(parsed);
      }
    });
    return entries;
  }
  const bullets = text
    .split("\n")
    .map((line) => line.trim())
    .filter((line) => /^[-*]\s+/.test(line) || /^\d+\.\s+/.test(line));
  if (bullets.length >= 2) {
    bullets.forEach((line, index) => {
      const parsed = entryFromUnknown(line.replace(/^([-*]|\d+\.)\s+/, ""), index);
      if (parsed) {
        entries.push(parsed);
      }
    });
    return entries;
  }
  const single = entryFromUnknown(text.trim(), 0);
  return single ? [single] : [];
}

export function normalizeKnowledge(value: unknown): KnowledgeEntry[] {
  if (value == null) {
    return [];
  }
  if (typeof value === "string") {
    return parseMarkdownDocument(value);
  }
  if (Array.isArray(value)) {
    return value
      .map((item, index) => entryFromUnknown(item, index))
      .filter((item): item is KnowledgeEntry => item !== null);
  }
  const record = asRecord(value);
  if (!record) {
    return [];
  }
  if (Array.isArray(record.entries)) {
    return normalizeKnowledge(record.entries);
  }
  if (typeof record.markdown === "string") {
    return parseMarkdownDocument(record.markdown);
  }
  const single = entryFromUnknown(record, 0);
  return single ? [single] : [];
}

export function normalizeReport(value: unknown): string {
  if (typeof value === "string") {
    return value;
  }
  const record = asRecord(value);
  if (!record) {
    return "";
  }
  return asString(record.markdown) || asString(record.content) || asString(record.text);
}

export function escapeHtml(value: string): string {
  return value
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;")
    .replaceAll("'", "&#39;");
}

export function renderSafeMarkdown(source: string): string {
  const escaped = escapeHtml(source.replaceAll("\r\n", "\n"));
  const withLinks = escaped.replace(/\[([^\]]+)\]\(([^)\s]+)\)/g, (_match, label: string, href: string) => {
    const safe = safeHttpUrl(href.replaceAll("&amp;", "&"));
    if (!safe) {
      return label;
    }
    return `<a href="${escapeHtml(safe)}" target="_blank" rel="noopener noreferrer">${label}</a>`;
  });
  const withBareUrls = withLinks.replace(/(^|[\s(])((https?:\/\/)[^\s<]+)/g, (_match, prefix: string, href: string) => {
    const cleaned = href.replace(/[.,;:]+$/, "");
    const trailing = href.slice(cleaned.length);
    const safe = safeHttpUrl(cleaned.replaceAll("&amp;", "&"));
    if (!safe) {
      return `${prefix}${href}`;
    }
    return `${prefix}<a href="${escapeHtml(safe)}" target="_blank" rel="noopener noreferrer">${escapeHtml(cleaned)}</a>${trailing}`;
  });
  const lines = withBareUrls.split("\n");
  const html: string[] = [];
  let inList = false;
  for (const line of lines) {
    const heading = /^(#{1,3})\s+(.*)$/.exec(line);
    if (heading) {
      if (inList) {
        html.push("</ul>");
        inList = false;
      }
      const level = heading[1].length;
      html.push(`<h${level}>${heading[2]}</h${level}>`);
      continue;
    }
    const bullet = /^[-*]\s+(.*)$/.exec(line);
    if (bullet) {
      if (!inList) {
        html.push("<ul>");
        inList = true;
      }
      html.push(`<li>${inlineFormat(bullet[1])}</li>`);
      continue;
    }
    if (inList) {
      html.push("</ul>");
      inList = false;
    }
    if (!line.trim()) {
      continue;
    }
    html.push(`<p>${inlineFormat(line)}</p>`);
  }
  if (inList) {
    html.push("</ul>");
  }
  return html.join("");
}

function inlineFormat(value: string): string {
  return value
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>")
    .replace(/\*([^*]+)\*/g, "<em>$1</em>");
}
