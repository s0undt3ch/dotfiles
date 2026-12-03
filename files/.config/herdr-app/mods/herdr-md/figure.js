// Figure text handling, kept free of Herdr APIs so node can test it: TeX going to
// RaTeX's render-svg and the SVG it returns, and merman-cli's config and SVG.

export function fnv(str) { let h = 0x811c9dc5; for (let i = 0; i < str.length; i++) { h ^= str.charCodeAt(i); h = Math.imul(h, 0x01000193); } return (h >>> 0).toString(16); }

// Herdr's writeTextFile takes 1 MiB at most: text in pieces of at most n UTF-16 units
// (UTF-8 is at most 4 bytes for each), never splitting a surrogate pair.
export function pieces(text, n = 256 << 10) {
  const out = [];
  for (let i = 0; i < text.length;) {
    let end = Math.min(i + n, text.length);
    if (end < text.length && /[\ud800-\udbff]/.test(text[end - 1])) end--;
    out.push(text.slice(i, end)); i = end;
  }
  return out;
}

// ---- math (RaTeX: https://github.com/erweixin/RaTeX) ----

// MathJax laid math out in ex, and the viewer's sizes are in px per ex; RaTeX works
// in em. MathJax's ex is its font's x-height.
export const EX_EM = 0.442;
// Rendered first in each batch: its height is 50em, which gives the viewBox units per
// em, and put before a formula it raises the top so far that the extra height is the
// formula's depth below the baseline.
export const STRUT_EM = 50, STRUT = `\\rule{0pt}{${STRUT_EM}em}`;

// The group at s[i]: "{...}" (nested), or one control sequence or character. [text, end].
function group(s, i) {
  while (s[i] === " ") i++;
  if (s[i] === "{") {
    for (let j = i, d = 0; j < s.length; j++) {
      if (s[j] === "\\") { j++; continue; }
      if (s[j] === "{") d++;
      else if (s[j] === "}" && --d === 0) return [s.slice(i + 1, j), j + 1];
    }
    return null;
  }
  const m = /^\\(?:[a-zA-Z]+|.)|^./s.exec(s.slice(i));
  return m ? [m[0], i + m[0].length] : null;
}

const DEF = /\\(newcommand|renewcommand|providecommand|DeclareMathOperator\*?|g?def)(?![a-zA-Z])/g;
// RaTeX parses each formula alone, refuses \newcommand for a name it already knows
// (\R), and has no \DeclareMathOperator. Rewrite each definition as \gdef, which
// does neither, and return them so later formulas in the batch can be given them.
// One with an optional argument is left as written.
export function macros(tex) {
  const defs = [];
  let line = "", last = 0;
  for (const m of tex.matchAll(DEF)) {
    if (m.index < last) continue;
    let i = m.index + m[0].length, def;
    if (m[1].endsWith("def")) {
      const name = /^\s*(\\(?:[a-zA-Z]+|.))([^{]*)/.exec(tex.slice(i)); if (!name) continue;
      const body = group(tex, i + name[0].length); if (!body) continue;
      def = `\\gdef${name[1]}${name[2].trim()}{${body[0]}}`; i = body[1];
    } else {
      const name = group(tex, i); if (!name) continue;
      i = name[1];
      if (m[1].startsWith("Declare")) {
        const body = group(tex, i); if (!body) continue;
        def = `\\gdef${name[0].trim()}{\\operatorname${m[1].endsWith("*") ? "*" : ""}{${body[0]}}}`; i = body[1];
      } else {
        const n = /^\s*\[(\d)\]/.exec(tex.slice(i));
        if (n) i += n[0].length;
        if (/^\s*\[/.test(tex.slice(i))) continue;
        const body = group(tex, i); if (!body) continue;
        const params = Array.from({ length: n ? +n[1] : 0 }, (_, k) => `#${k + 1}`).join("");
        def = `\\gdef${name[0].trim()}${params}{${body[0]}}`; i = body[1];
      }
    }
    line += tex.slice(last, m.index) + def; last = i; defs.push(def);
  }
  return { line: line + tex.slice(last), defs };
}

// render-svg reads one formula per line and skips lines starting with # or %:
// [line, null] or [null, error]. Comments end at their line, so drop them before
// joining; \require is MathJax's package loader.
export function texLine(src) {
  const line = src.replace(/(^|[^\\])((?:\\\\)*)%.*$/gm, "$1$2").replace(/\\require\{[^}]*\}/g, "").replace(/\s*\n\s*/g, " ").trim();
  if (!line) return [null, "empty formula"];
  if (line.startsWith("#")) return [null, "TeX error: # outside a macro"];
  return [line, null];
}

// Every macro definition in a batch's formulas, as \gdef: checked alone before any is carried.
export const texDefs = srcs => [...new Set(srcs.flatMap(s => { const [line] = texLine(s); return line ? macros(line).defs : []; }))];

const defName = d => /^\\gdef(\\(?:[a-zA-Z]+|.))/.exec(d)?.[1] ?? "";
const mentions = (tex, name) => /[a-zA-Z]$/.test(name) ? tex.split(name).slice(1).some(rest => !/^[a-zA-Z]/.test(rest)) : tex.includes(name);
// The definitions `tex` uses, directly or through another one, in the order they were made.
function used(tex, defs) {
  const need = new Set(), todo = [tex];
  while (todo.length) {
    const t = todo.pop();
    for (const d of defs) if (!need.has(d) && mentions(t, defName(d))) { need.add(d); todo.push(d); }
  }
  return defs.filter(d => need.has(d));
}

// A batch's formulas as render-svg lines: [{ line, prefix } | { error }]. A formula may use
// macros an earlier one defined, as it could with MathJax; only definitions `ok` accepts are
// carried, so one render-svg rejects fails its own formula alone, and only those it uses,
// so its output (and file: see mathFile) doesn't change with unrelated ones.
export function texBatch(srcs, ok) {
  const carried = [];
  return srcs.map(src => {
    const [line, error] = texLine(src);
    if (error) return { error };
    const m = macros(line), prefix = used(m.line, carried).join("");
    carried.push(...m.defs.filter(d => ok(d) && !carried.includes(d)));
    return { line: prefix + m.line, prefix };
  });
}

// The same formula with other macros carried to it is another figure: its own file.
export const mathFile = (out, prefix) => prefix ? out.replace(/(\.svg)?$/, `-${fnv(prefix)}$1`) : out;

// One render-svg run's output: stderr has "OK n …" or "ERR n … — message" per input
// line, stdout one SVG per OK. Returns per line: { svg } or { error }.
export function ratexResults(stdout, stderr, count) {
  const svgs = stdout.match(/<svg[\s\S]*?<\/svg>/g) || [], out = [];
  let next = 0;
  for (const l of stderr.split("\n")) {
    const m = /^(OK|ERR)\s+(\d+)\s(.*)$/.exec(l.trim()); if (!m) continue;
    // Positions count the macros put in front of the formula: drop them.
    out[+m[2] - 1] = m[1] === "OK" ? { svg: svgs[next++] } : { error: (m[3].split(" — ").pop() || "TeX error").replace(/ParseError at position \d+: /, "").trim() };
  }
  return Array.from({ length: count }, (_, k) => out[k]?.svg || out[k]?.error ? out[k] : { error: "render-svg gave no result" });
}

export const viewBox = svg => /viewBox="([-\d.]+) ([-\d.]+) ([\d.]+) ([\d.]+)"/.exec(svg)?.slice(1).map(Number) ?? null;

// Size a RaTeX SVG in px: emPx per em, `units` viewBox units per em.
export function displayMath(svg, units, emPx) {
  const [, , w, h] = viewBox(svg);
  const W = Math.ceil(w / units * emPx), H = Math.ceil(h / units * emPx);
  return { svg: sized(svg, W, H), w: W, h: H };
}

// Inline math sits in a line of text, which centers an image on the line (`center`
// px above the baseline). Pad the SVG so its baseline lands on the text's.
// depthUnits: how far the formula reaches below its baseline, in viewBox units.
export function inlineSvg(svg, units, emPx, depthUnits, center) {
  const vb = viewBox(svg), w = Math.ceil(vb[2] / units * emPx), h = vb[3] / units * emPx;
  const depth = depthUnits / units * emPx, above = h - depth;
  // Centered, the image's middle is at `center`: above - center must equal half its height.
  const top = Math.max(0, h - 2 * (above - center)), bottom = Math.max(0, 2 * (above - center) - h);
  const H = h + top + bottom, unit = vb[3] / h;
  svg = svg.replace(/viewBox="[^"]*"/, `viewBox="${vb[0]} ${vb[1] - top * unit} ${vb[2]} ${H * unit}"`);
  return { svg: sized(svg, w, Math.ceil(H)), w, h: Math.ceil(H) };
}

function sized(svg, w, h) {
  return svg.replace(/<svg\b[^>]*>/, tag => tag.replace(/\s(width|height)="[^"]*"/g, "").replace("<svg", `<svg width="${w}" height="${h}"`));
}

// ---- Mermaid (merman-cli: https://github.com/Latias94/merman) ----

// The CSS family list naming the font files merman measured with ([family, file]).
export const fontCss = picked => [...new Set(picked.map(f => f[0]))].map(n => `'${n.replace(/'/g, "")}'`).concat("sans-serif").join(", ");

export function mermaidConfig(c, css) {
  return {
    theme: "base",
    fontFamily: css,
    themeVariables: {
      darkMode: true, background: "transparent", fontFamily: css, fontSize: "15px",
      primaryColor: c.surface || "#24283b", primaryTextColor: c.fg || "#c0caf5", primaryBorderColor: c.blue || "#7aa2f7",
      secondaryColor: c.raised || "#2f334d", tertiaryColor: c.bg || "#1a1b26", lineColor: c.dim || "#565f89",
      textColor: c.fg || "#c0caf5", mainBkg: c.surface || "#24283b", nodeBorder: c.blue || "#7aa2f7",
      clusterBkg: c.bg || "#1a1b26", clusterBorder: c.dim || "#565f89", edgeLabelBackground: c.bg || "#1a1b26",
      noteBkgColor: c.raised || "#2f334d", noteTextColor: c.fg || "#c0caf5", noteBorderColor: c.purple || "#bb9af7",
      actorBkg: c.surface || "#24283b", actorBorder: c.blue || "#7aa2f7", actorTextColor: c.fg || "#c0caf5",
      signalColor: c.fg || "#c0caf5", signalTextColor: c.fg || "#c0caf5", labelBoxBkgColor: c.surface || "#24283b",
    },
  };
}

// The root's width and height size the image: at the default density it's the CSS
// size, and the zoom overlay's 4x gets twice the pixels, capped well inside a GPU texture.
export const BASE_SCALE = 2, SVG_MAX = 8192;
export function mermaidSvg(svg, css, scale = BASE_SCALE) {
  const vb = viewBox(svg);
  if (!vb) throw new Error("merman-cli wrote an SVG without a viewBox");
  const [, , w, h] = vb, k = Math.min(scale / BASE_SCALE, SVG_MAX / Math.max(w, h));
  // merman sizes the root to its container (width="100%"); an image needs pixels.
  svg = sized(svg, Math.round(w * k), Math.round(h * k))
    // A diagram's own %%{init}%% fontFamily overrides ours, but merman can only measure
    // with the files it was given: name those, so what's drawn matches what was measured.
    // <style> quotes names with a raw ": an unmatched leftover makes the value invalid,
    // and a tspan it reaches falls back to serif instead of inheriting.
    .replace(/<style\b[^>]*>[\s\S]*?<\/style>/g, s => s.replace(/font-family:(?:"[^"]*"|[^;"}<])*/g, `font-family:${css}`))
    .replace(/\sstyle="[^"]*"/g, a => a.replace(/font-family:(?:&quot;|&#39;|[^;"])*/g, `font-family:${css}`))
    .replace(/\sfont-family="[^"]*"/g, ` font-family="${css}"`);
  return { svg, w: Math.round(w), h: Math.round(h) };
}
