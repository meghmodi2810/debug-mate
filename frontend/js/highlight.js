/**
 * Safe escaping, Python syntax highlighting, line-numbered editor helpers,
 * and lightweight Markdown rendering for CodeSentry AI conversations.
 */

export function escapeHtml(raw) {
  return String(raw ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

const PY_KEYWORDS = new Set([
  "False", "None", "True", "and", "as", "assert", "async", "await", "break",
  "class", "continue", "def", "del", "elif", "else", "except", "finally",
  "for", "from", "global", "if", "import", "in", "is", "lambda", "nonlocal",
  "not", "or", "pass", "raise", "return", "try", "while", "with", "yield",
]);

const PY_BUILTINS = new Set([
  "abs", "all", "any", "bool", "dict", "enumerate", "eval", "exec", "float",
  "int", "isinstance", "len", "list", "map", "max", "min", "open", "print",
  "range", "set", "sorted", "str", "sum", "tuple", "type", "zip",
]);

/**
 * Tokenize Python source line-by-line safely without nesting HTML spans inside strings/comments.
 */
export function highlightPython(source) {
  const lines = String(source ?? "").split("\n");
  return lines
    .map((line) => {
      let i = 0;
      let out = "";
      const n = line.length;
      while (i < n) {
        const ch = line[i];
        // Comment to end of line
        if (ch === "#") {
          out += `<span class="syn-com">${escapeHtml(line.slice(i))}</span>`;
          break;
        }
        // Quoted string (single-line)
        if (ch === '"' || ch === "'") {
          const quote = ch;
          let j = i + 1;
          while (j < n) {
            if (line[j] === "\\") {
              j += 2;
              continue;
            }
            if (line[j] === quote) {
              j += 1;
              break;
            }
            j += 1;
          }
          out += `<span class="syn-str">${escapeHtml(line.slice(i, j))}</span>`;
          i = j;
          continue;
        }
        // Numbers
        if (/[0-9]/.test(ch) && (i === 0 || !/[A-Za-z0-9_]/.test(line[i - 1]))) {
          let j = i + 1;
          while (j < n && /[0-9._xXoObBa-fA-F]/.test(line[j])) j += 1;
          out += `<span class="syn-num">${escapeHtml(line.slice(i, j))}</span>`;
          i = j;
          continue;
        }
        // Identifiers / Keywords
        if (/[A-Za-z_]/.test(ch)) {
          let j = i + 1;
          while (j < n && /[A-Za-z0-9_]/.test(line[j])) j += 1;
          const word = line.slice(i, j);
          if (PY_KEYWORDS.has(word)) {
            out += `<span class="syn-kw">${escapeHtml(word)}</span>`;
          } else if (PY_BUILTINS.has(word) || line[j] === "(") {
            out += `<span class="syn-fn">${escapeHtml(word)}</span>`;
          } else {
            out += escapeHtml(word);
          }
          i = j;
          continue;
        }
        // Decorators
        if (ch === "@") {
          let j = i + 1;
          while (j < n && /[A-Za-z0-9_.]/.test(line[j])) j += 1;
          out += `<span class="syn-op">${escapeHtml(line.slice(i, j))}</span>`;
          i = j;
          continue;
        }
        out += escapeHtml(ch);
        i += 1;
      }
      return out || " ";
    })
    .join("\n");
}

function renderInlineMarkdown(text) {
  let s = escapeHtml(text);
  // Inline code
  s = s.replace(/`([^`]+)`/g, "<code>$1</code>");
  // Bold
  s = s.replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  return s;
}

/**
 * Render structured Markdown safely (paragraphs, headings, lists, and copyable code blocks).
 */
export function renderMarkdown(markdownText) {
  const src = String(markdownText ?? "").replace(/\r\n/g, "\n");
  const segments = src.split(/```/);
  let html = "";

  segments.forEach((seg, idx) => {
    if (idx % 2 === 1) {
      const firstNl = seg.indexOf("\n");
      const lang = firstNl > -1 ? seg.slice(0, firstNl).trim() || "text" : "text";
      const code = firstNl > -1 ? seg.slice(firstNl + 1) : seg;
      const body = lang.toLowerCase().startsWith("py") ? highlightPython(code) : escapeHtml(code);
      html += `
        <div class="cs-code-block">
          <div class="cs-code-head">
            <span>${escapeHtml(lang)}</span>
            <button type="button" class="cs-mini-action cs-copy-code-btn" data-copy-text="${escapeHtml(code)}" title="Copy code" style="width:auto;padding:2px 8px;font-size:11px;">Copy</button>
          </div>
          <pre><code>${body}</code></pre>
        </div>`;
      return;
    }

    const lines = seg.split("\n");
    let inList = false;
    lines.forEach((rawLine) => {
      const line = rawLine.trimEnd();
      if (!line.trim()) {
        if (inList) {
          html += "</ul>";
          inList = false;
        }
        return;
      }
      if (/^#{1,4}\s+/.test(line)) {
        if (inList) {
          html += "</ul>";
          inList = false;
        }
        const level = line.match(/^(#{1,4})/)[1].length;
        const headingText = line.replace(/^#{1,4}\s+/, "");
        html += `<h${Math.min(level + 3, 6)} class="mt-2 mb-1 fw-semibold">${renderInlineMarkdown(headingText)}</h${Math.min(level + 3, 6)}>`;
        return;
      }
      if (/^[-*]\s+/.test(line.trim()) || /^\d+\.\s+/.test(line.trim())) {
        if (!inList) {
          html += '<ul class="mb-2 ps-3">';
          inList = true;
        }
        const item = line.trim().replace(/^([-*]|\d+\.)\s+/, "");
        html += `<li class="mb-1">${renderInlineMarkdown(item)}</li>`;
        return;
      }
      if (inList) {
        html += "</ul>";
        inList = false;
      }
      html += `<p class="mb-2">${renderInlineMarkdown(line)}</p>`;
    });
    if (inList) html += "</ul>";
  });

  return html || '<p class="mb-0"></p>';
}

export function formatBytes(bytes) {
  if (!Number.isFinite(bytes) || bytes < 1024) return `${bytes || 0} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  return `${(bytes / (1024 * 1024)).toFixed(2)} MB`;
}

export function getDateBucket(isoString) {
  const date = new Date(isoString);
  if (Number.isNaN(date.getTime())) return "Older";
  const now = new Date();
  const startToday = new Date(now.getFullYear(), now.getMonth(), now.getDate()).getTime();
  const startItem = new Date(date.getFullYear(), date.getMonth(), date.getDate()).getTime();
  const diffDays = Math.round((startToday - startItem) / 86_400_000);
  if (diffDays <= 0) return "Today";
  if (diffDays === 1) return "Yesterday";
  if (diffDays <= 7) return "Previous 7 Days";
  return "Older";
}
