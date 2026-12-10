/* ============================================================
   SUDOKU // SOLVER — 前端逻辑（原生 JS，零外部依赖，完全离线）
   支持标准 9×9 与自定义 N×N 广义数独（尺寸感知：棋盘/键盘/宫线/符号动态生成）
   ============================================================ */
(() => {
  "use strict";
  const $ = (s) => document.querySelector(s);
  const $$ = (s) => Array.from(document.querySelectorAll(s));
  const ALGO_NAME = { baseline: "普通回溯", mrv: "MRV", mrv_deg: "MRV+度" };
  const ALL_SYMBOLS = "123456789ABCDEFGHIJKLMNOPQRSTUVWXYZ";

  const state = {
    n: 9, br: 3, bc: 3, symbols: "123456789",   // 当前尺寸 + 符号表
    maxN: 16, sizes: [],
    puzzle: new Array(81).fill(0),     // 当前盘面（可编辑，整数值 0..n）
    given: new Array(81).fill(0),      // 载入时的原始题目
    solvedCells: new Set(),            // 求解填入的格子
    editedCells: new Set(),            // 手动编辑过的格子
    suspect: new Set(),                // 待核对格子，元素 "r,c"
    selected: -1,
    algo: "mrv",
    puzzles: [],
    expResult: null,
    expRunning: false,
    busy: false,
    recog: { original: "", debug: "", showingDebug: false },
  };

  const NN = () => state.n * state.n;
  const isStd = () => state.n === 9 && state.br === 3 && state.bc === 3;
  const sym = (v) => v ? state.symbols[v - 1] : "";
  // 宫索引：与后端 general_sudoku.Board.box_of 完全一致
  const boxOf = (i) => Math.floor(i / state.n / state.br) * state.br
                     + Math.floor((i % state.n) / state.bc);

  const valOfChar = (c) => {
    if (c === "." || c === "0" || c === " " || c === "-" ||
        c === "x" || c === "X" || c === "*" || c === "_") return 0;
    if (c >= "1" && c <= "9") return +c;
    const u = c.toUpperCase();
    if (u >= "A" && u <= "Z") return 10 + (u.charCodeAt(0) - 65);
    return 0;
  };
  // 紧凑题目串：空格必须用 '.'（sym() 的空串仅用于棋盘显示）
  const gridToString = (g) => g.map((v) => v ? state.symbols[v - 1] : ".").join("");
  const parseGrid = (s) => s.split("").map(valOfChar);

  /* ---------------- 通用 UI ---------------- */
  let toastTimer;
  function toast(msg, type) {
    const t = $("#toast");
    t.textContent = msg;
    t.className = "toast show" + (type ? " " + type : "");
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => { t.className = "toast"; }, 3300);
  }
  function showOverlay(text) { $("#overlayText").textContent = text; $("#boardOverlay").hidden = false; }
  function hideOverlay() { $("#boardOverlay").hidden = true; }

  async function api(path, body) {
    const opt = body === undefined ? {} : {
      method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
    };
    const res = await fetch(path, opt);
    let j;
    try { j = await res.json(); } catch (e) { throw new Error("HTTP " + res.status); }
    if (!res.ok || j.error) throw new Error(j.error || ("HTTP " + res.status));
    return j;
  }

  function download(name, text, type) {
    const blob = new Blob([text], { type: type || "text/plain;charset=utf-8" });
    const a = document.createElement("a");
    a.href = URL.createObjectURL(blob);
    a.download = name;
    document.body.appendChild(a);
    a.click();
    a.remove();
    setTimeout(() => URL.revokeObjectURL(a.href), 1500);
  }

  /* ---------------- 棋盘（尺寸感知） ---------------- */
  function buildBoard() {
    const b = $("#board");
    const n = state.n;
    b.innerHTML = "";
    b.style.gridTemplateColumns = `repeat(${n}, 1fr)`;
    const cellPx = 520 / n;
    const fs = Math.max(9, Math.min(28, cellPx * 0.5));
    b.style.setProperty("--cfs", fs.toFixed(1) + "px");
    for (let i = 0; i < n * n; i++) {
      const d = document.createElement("div");
      d.className = "cell";
      d.dataset.i = i;
      d.addEventListener("click", () => { state.selected = i; renderBoard(); });
      b.appendChild(d);
    }
    renderBoard();
  }

  function findConflicts(g) {
    const bad = new Set(), n = state.n, br = state.br, bc = state.bc;
    const check = (idxs) => {
      const seen = {};
      idxs.forEach((i) => { const v = g[i]; if (v) (seen[v] = seen[v] || []).push(i); });
      Object.values(seen).forEach((arr) => { if (arr.length > 1) arr.forEach((i) => bad.add(i)); });
    };
    for (let r = 0; r < n; r++) check(Array.from({ length: n }, (_, c) => r * n + c));
    for (let c = 0; c < n; c++) check(Array.from({ length: n }, (_, r) => r * n + c));
    for (let b = 0; b < n; b++) {
      const r0 = Math.floor(b / br) * br, c0 = (b % br) * bc, idx = [];
      for (let i = 0; i < br; i++) for (let j = 0; j < bc; j++) idx.push((r0 + i) * n + c0 + j);
      check(idx);
    }
    return bad;
  }

  function renderBoard() {
    const n = state.n, br = state.br, bc = state.bc;
    const sel = state.selected;
    const selR = sel >= 0 ? Math.floor(sel / n) : -1;
    const selC = sel >= 0 ? sel % n : -1;
    const selBox = sel >= 0 ? boxOf(sel) : -1;
    const selVal = sel >= 0 ? state.puzzle[sel] : 0;
    const conflicts = findConflicts(state.puzzle);
    $$("#board .cell").forEach((d) => {
      const i = +d.dataset.i, r = Math.floor(i / n), c = i % n, v = state.puzzle[i];
      d.className = "cell";
      // 宫线：每 bc 列、每 br 行加粗（不含最外圈）
      if ((c + 1) % bc === 0 && c < n - 1) d.classList.add("br");
      if ((r + 1) % br === 0 && r < n - 1) d.classList.add("bb");
      if (c === n - 1) d.classList.add("lastcol");
      if (r === n - 1) d.classList.add("lastrow");
      if (sel >= 0) {
        if (i === sel) d.classList.add("selected");
        else if (r === selR || c === selC || boxOf(i) === selBox) d.classList.add("peer");
        if (v && v === selVal) d.classList.add("same");
      }
      if (conflicts.has(i)) d.classList.add("conflict");
      if (state.suspect.has(r + "," + c)) d.classList.add("suspect");
      if (v) {
        d.textContent = sym(v);
        if (state.solvedCells.has(i)) d.classList.add("solved");
        else if (state.given[i] && !state.editedCells.has(i)) d.classList.add("given");
        else d.classList.add("edit");
      } else {
        d.textContent = "";
      }
    });
  }

  function setCell(i, v) {
    if (state.busy || i < 0) return;
    state.puzzle[i] = v;
    state.editedCells.add(i);
    state.solvedCells.delete(i);
    state.suspect.delete(Math.floor(i / state.n) + "," + (i % state.n));
    clearMetrics();
    renderBoard();
  }

  function buildKeypad() {
    const k = $("#keypad");
    const n = state.n;
    k.innerHTML = "";
    for (let v = 1; v <= n; v++) {
      const b = document.createElement("button");
      b.dataset.k = v; b.textContent = sym(v);
      k.appendChild(b);
    }
    const e = document.createElement("button");
    e.dataset.k = 0; e.className = "erase"; e.textContent = "清除";
    k.appendChild(e);
    const cols = n <= 9 ? n + 1 : 9;
    k.style.gridTemplateColumns = `repeat(${cols}, 1fr)`;
  }

  function setPuzzle(flat, meta, opts) {
    opts = opts || {};
    if (flat.length !== NN()) {
      toast(`题目有 ${flat.length} 格，与当前 ${state.n}×${state.n} 棋盘不符，请切换尺寸`, "err");
      return;
    }
    state.puzzle = flat.slice();
    state.given = flat.slice();
    state.solvedCells.clear();
    state.editedCells.clear();
    state.suspect = new Set(opts.suspect || []);
    state.selected = -1;
    $("#boardMeta").textContent = meta || "自定义题目";
    $("#recognizeInfo").textContent = "";
    clearMetrics();
    $("#solveHint").textContent = "题目已就绪，点击「开始求解」。";
    $("#solveHint").className = "hint ok";
    renderBoard();
  }

  /* ---------------- 尺寸切换 ---------------- */
  function boxOptions(n) {
    const out = [];
    for (let br = 2; br < n; br++) {
      if (n % br === 0 && n / br >= 2) out.push([br, n / br]);
    }
    out.sort((a, b) => Math.abs(a[0] - a[1]) - Math.abs(b[0] - b[1]));
    return out;
  }

  function buildBoxOptions(n, prefer) {
    const sel = $("#boxShape");
    sel.innerHTML = "";
    const opts = boxOptions(n);
    opts.forEach(([br, bc]) => {
      const o = document.createElement("option");
      o.value = br + "x" + bc;
      o.textContent = `${br}行×${bc}列宫`;
      sel.appendChild(o);
    });
    if (prefer && opts.some(([br, bc]) => br + "x" + bc === prefer)) sel.value = prefer;
    return opts;
  }

  function updateSizeUI() {
    const n = state.n, std = isStd();
    $("#logoN1").textContent = n; $("#logoN2").textContent = n;
    $("#boardSizeLabel").textContent = `BOARD / ${n}×${n}`;
    $("#boardTip").textContent = n <= 9
      ? `提示：点击格子后按 1–${n} 或下方键盘填入，0 / Delete 清除；方向键移动。所有格子都可编辑。`
      : `提示：点击格子后用键盘填入（A=10 … ${state.symbols[n - 1]}=${n}），0 / Delete 清除；方向键移动。`;
    $("#sizeInfo").innerHTML = `当前 <b>${n}×${n}</b> · 子宫格 <b>${state.br}行×${state.bc}列</b> · 共 <b>${n * n}</b> 格 · 数字 1–${n}（符号 ${state.symbols[0]}–${state.symbols[n - 1]}）`;
    // 图片识别守卫（仅标准 9×9 可用）
    $("#imageGuard").hidden = std;
    const ua = $("#uploadArea");
    ua.style.opacity = std ? "1" : "0.4";
    ua.style.pointerEvents = std ? "auto" : "none";
    // 内置题库提示
    $("#builtinNote").hidden = std;
    // 文本题目标签 / 占位
    $("#textLabel").textContent = std ? "文本题目（9 行 / 81 字符）" : `文本题目（${n} 行，每行 ${n} 个值）`;
    $("#textPuzzle").placeholder = std
      ? "例：530070000\n600195000\n…（空格用 0 或 . ）"
      : `${n} 行 × ${n} 列：每行 ${n} 个值。可用空格分隔的十进制数（1–${n}），或紧凑符号 1–9 / A–${state.symbols[n - 1]}；空格用 . 或 0。也可直接粘 ${n * n} 个符号的单行。`;
    // 随机出题滑块 + 大尺寸提示
    $("#clueBlock").hidden = !std;
    $("#ratioBlock").hidden = std;
    $("#bigSizeHint").hidden = n <= 9;
    // 下拉同步
    const p = state.sizes.find((x) => x.n === n);
    if (p) $("#sizeSelect").value = String(n);
    $("#customN").value = n;
    buildBoxOptions(n, state.br + "x" + state.bc);
  }

  function applySize(n, br, bc, opts) {
    opts = opts || {};
    n = +n; br = +br; bc = +bc;
    if (!(n >= 4 && n <= state.maxN) || br < 2 || bc < 2 || br * bc !== n) {
      toast(`尺寸不合法：N 需 4–${state.maxN} 且 宫行数×宫列数 = N`, "err");
      return;
    }
    state.n = n; state.br = br; state.bc = bc;
    state.symbols = ALL_SYMBOLS.slice(0, n);
    state.puzzle = new Array(n * n).fill(0);
    state.given = new Array(n * n).fill(0);
    state.solvedCells.clear(); state.editedCells.clear(); state.suspect.clear();
    state.selected = -1;
    clearMetrics();
    buildBoard();
    buildKeypad();
    updateSizeUI();
    $("#boardMeta").textContent = opts.meta || `空白 ${n}×${n} 棋盘`;
    $("#recognizeInfo").textContent = "";
    $("#recognizeInfo").className = "hint";
    $("#imagePreviewWrap").hidden = true;
    $("#parsedList").innerHTML = "";
    $("#solveHint").textContent = isStd()
      ? "选择或导入题目后点击「开始求解」。"
      : `已切换到 ${n}×${n}（${br}行×${bc}列宫）：可手动填数、粘贴文本，或点「生成一道新题」。大尺寸建议用 MRV。`;
    $("#solveHint").className = "hint";
    if (opts.toast !== false) toast(`已切换到 ${n}×${n}（${br}×${bc} 宫）`);
  }

  async function loadSizes() {
    const j = await api("/api/sizes");
    state.sizes = j.presets;
    state.maxN = j.max_n || 16;
    const sel = $("#sizeSelect");
    sel.innerHTML = "";
    j.presets.forEach((p) => {
      const o = document.createElement("option");
      o.value = String(p.n);
      o.textContent = p.label;
      sel.appendChild(o);
    });
    sel.value = "9";
  }

  /* ---------------- 指标 ---------------- */
  function clearMetrics() {
    ["mTime", "mNodes", "mAssign", "mCorrect", "mSolved"].forEach((id) => {
      const e = $("#" + id); e.textContent = "—"; e.className = "";
    });
    $("#mAlgo").textContent = ALGO_NAME[state.algo];
  }
  function updateMetrics(r) {
    $("#mTime").textContent = r.time_ms.toFixed(3) + " ms";
    $("#mNodes").textContent = r.nodes.toLocaleString();
    $("#mAssign").textContent = r.assignments.toLocaleString();
    const c = $("#mCorrect"); c.textContent = r.correct ? "✓ 是" : "✗ 否"; c.className = r.correct ? "good" : "bad";
    const s = $("#mSolved"); s.textContent = r.solved ? "✓ 成功" : "✗ 超限"; s.className = r.solved ? "good" : "bad";
    $("#mAlgo").textContent = r.strategy_cn;
  }

  /* ---------------- 题目来源 ---------------- */
  async function loadPuzzles() {
    const j = await api("/api/puzzles");
    state.puzzles = j.puzzles;
    const sel = $("#puzzleSelect");
    sel.innerHTML = "";
    ["简单", "中等", "困难", "极难"].forEach((d) => {
      const group = j.puzzles.filter((p) => p.difficulty === d);
      if (!group.length) return;
      const og = document.createElement("optgroup");
      og.label = d + "档";
      group.forEach((p) => {
        const o = document.createElement("option");
        o.value = p.id;
        o.textContent = `${p.id} · ${d} · ${p.clues} 个已知数`;
        og.appendChild(o);
      });
      sel.appendChild(og);
    });
    if (j.puzzles.length) loadBuiltinById(j.puzzles[0].id);
  }
  function loadBuiltinById(id) {
    if (!isStd()) applySize(9, 3, 3, { toast: false, meta: "已切回标准 9×9" });
    const p = state.puzzles.find((x) => x.id === id);
    if (!p) return;
    $("#puzzleSelect").value = id;
    setPuzzle(parseGrid(p.grid), `内置题 ${p.id} · ${p.difficulty} · ${p.clues} 个已知数`);
  }

  function fileToDataURL(file) {
    return new Promise((res, rej) => {
      const fr = new FileReader();
      fr.onload = () => res(fr.result);
      fr.onerror = rej;
      fr.readAsDataURL(file);
    });
  }

  async function handleImageFile(file) {
    if (!file || state.busy) return;
    if (!isStd()) { toast("图片识别仅支持标准 9×9，请切回 9×9", "warn"); return; }
    if (file.type && !file.type.startsWith("image/") && !/\.(png|jpe?g|bmp|gif|webp)$/i.test(file.name)) {
      toast("请选择图片文件", "err"); return;
    }
    state.busy = true;
    showOverlay("正在识别图片…");
    $("#recognizeInfo").textContent = "正在检测网格并识别数字…";
    $("#recognizeInfo").className = "hint";
    try {
      const b64 = await fileToDataURL(file);
      state.recog = { original: b64, debug: "", showingDebug: false };
      $("#imagePreview").src = b64;
      $("#imagePreviewWrap").hidden = false;
      const r = await api("/api/recognize", { image: b64 });
      state.recog.debug = r.debug_image || "";
      $("#btnToggleDebug").hidden = !state.recog.debug;
      $("#btnToggleDebug").textContent = "查看识别框";
      const sus = [...new Set([...r.low_conf.map((x) => x[0] + "," + x[1]),
                               ...r.conflicts.map((x) => x[0] + "," + x[1])])];
      setPuzzle(r.flat, `图片识别 · ${r.method} · ${r.clues} 个已知数`, { suspect: sus });
      $("#recognizeInfo").className = "hint " + (sus.length ? "warn" : "ok");
      $("#recognizeInfo").textContent = r.message + (sus.length ? `（${sus.length} 格待核对）` : "");
      toast(sus.length ? `识别完成，${sus.length} 格请核对` : "识别完成，81 格已回填", sus.length ? "warn" : "");
    } catch (e) {
      toast("识别失败：" + e.message, "err");
      $("#recognizeInfo").textContent = "识别失败：" + e.message;
      $("#recognizeInfo").className = "hint err";
    } finally {
      state.busy = false;
      hideOverlay();
    }
  }

  async function parseTextAndLoad(auto) {
    const t = $("#textPuzzle").value.trim();
    if (!t) { toast("请先粘贴题目文本", "warn"); return; }
    try {
      const j = isStd()
        ? await api("/api/parse_text", { text: t })
        : await api("/api/parse_text_general", { n: state.n, br: state.br, bc: state.bc, text: t });
      const toFlat = (p) => Array.isArray(p.grid) ? p.grid.slice() : parseGrid(p.grid);
      const box = $("#parsedList");
      box.innerHTML = "";
      j.puzzles.forEach((p, k) => {
        const label = p.name || ("题目" + (k + 1));
        const b = document.createElement("button");
        b.textContent = label;
        b.onclick = () => { setPuzzle(toFlat(p), "文本题目：" + label); toast("已载入 " + label); };
        box.appendChild(b);
      });
      if (j.count === 1 && auto !== false) {
        const label = j.puzzles[0].name || "题目1";
        setPuzzle(toFlat(j.puzzles[0]), "文本题目：" + label);
        toast("解析成功，已载入 1 道题");
      } else {
        toast(`解析到 ${j.count} 道题，点击下方按钮载入`);
      }
    } catch (e) { toast("解析失败：" + e.message, "err"); }
  }

  /* ---------------- 求解 ---------------- */
  function animateSolution(solution, puzzle) {
    return new Promise((resolve) => {
      const blanks = [];
      for (let i = 0; i < puzzle.length; i++) if (!puzzle[i]) blanks.push(i);
      if (!blanks.length) { renderBoard(); resolve(); return; }
      const big = blanks.length > 200;
      const step = big ? Math.ceil(blanks.length / 90) : 1;   // 大尺寸分批，控制动画时长
      const delay = big ? 14 : 26;
      let k = 0;
      const timer = setInterval(() => {
        if (k >= blanks.length) {
          clearInterval(timer);
          setTimeout(() => { renderBoard(); resolve(); }, 380);
          return;
        }
        for (let t = 0; t < step && k < blanks.length; t++) {
          const i = blanks[k++];
          state.puzzle[i] = solution[i];
          state.solvedCells.add(i);
          const d = $('#board .cell[data-i="' + i + '"]');
          d.textContent = sym(solution[i]);
          d.classList.remove("edit", "given");
          d.classList.add("solved", "fresh");
        }
      }, delay);
    });
  }

  async function doSolve() {
    if (state.busy) return;
    if (findConflicts(state.puzzle).size) { toast("盘面存在冲突（红色格子），请修正后再求解", "err"); return; }
    if (state.puzzle.every((v) => !v)) { toast("请先载入或输入题目", "warn"); return; }
    const strategy = state.algo, maxNodes = +$("#maxNodes").value;
    const std = isStd();
    const gridStr = gridToString(state.puzzle);
    state.busy = true;
    showOverlay("正在求解…");
    $("#solveHint").textContent = `正在用 ${ALGO_NAME[strategy]} 求解 ${state.n}×${state.n}…`;
    $("#solveHint").className = "hint";
    try {
      const r = std
        ? await api("/api/solve", { grid: gridStr, strategy, max_nodes: maxNodes })
        : await api("/api/solve_general", {
            n: state.n, br: state.br, bc: state.bc,
            grid: state.puzzle, strategy, max_nodes: maxNodes,
          });
      updateMetrics(r);
      hideOverlay();
      if (r.solved) {
        state.solvedCells.clear();
        await animateSolution(r.grid, state.puzzle);
        $("#solveHint").textContent = `求得正解！${r.strategy_cn} · ${r.nodes.toLocaleString()} 个搜索节点 · ${r.time_ms.toFixed(3)} ms`;
        $("#solveHint").className = "hint ok";
        toast("求解完成，答案校验通过 ✓");
      } else {
        $("#solveHint").textContent = `预算内未求解（${r.status}）：已展开 ${r.nodes.toLocaleString()} 个节点。可增大节点预算或改用 MRV。`;
        $("#solveHint").className = "hint warn";
        toast("未在节点预算内解出", "warn");
      }
    } catch (e) {
      hideOverlay();
      $("#solveHint").textContent = "求解失败：" + e.message;
      $("#solveHint").className = "hint err";
      toast("求解失败：" + e.message, "err");
    } finally {
      state.busy = false;
      hideOverlay();
    }
  }

  /* ---------------- Markdown 渲染 ---------------- */
  function esc(s) { return s.replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;"); }
  function inlineMd(s) {
    return esc(s).replace(/`([^`]+)`/g, "<code>$1</code>")
                 .replace(/\*\*([^*]+)\*\*/g, "<strong>$1</strong>");
  }
  function renderMarkdown(md) {
    const lines = md.replace(/\r/g, "").split("\n");
    let out = "", i = 0;
    const isTableSep = (s) => /^\s*\|[\s:\-|]+\|\s*$/.test(s);
    while (i < lines.length) {
      const ln = lines[i];
      if (/^\s*\|/.test(ln) && i + 1 < lines.length && isTableSep(lines[i + 1])) {
        const parse = (s) => s.trim().replace(/^\|/, "").replace(/\|$/, "").split("|").map((x) => x.trim());
        const heads = parse(ln);
        i += 2;
        let body = "";
        while (i < lines.length && /^\s*\|/.test(lines[i])) {
          body += "<tr>" + parse(lines[i]).map((c) => `<td>${inlineMd(c)}</td>`).join("") + "</tr>";
          i++;
        }
        out += `<table><thead><tr>${heads.map((h) => `<th>${inlineMd(h)}</th>`).join("")}</tr></thead><tbody>${body}</tbody></table>`;
        continue;
      }
      if (/^```/.test(ln)) {
        i++; let code = "";
        while (i < lines.length && !/^```/.test(lines[i])) { code += lines[i] + "\n"; i++; }
        i++;
        out += `<pre><code>${esc(code)}</code></pre>`;
        continue;
      }
      if (/^###\s+/.test(ln)) { out += `<h3>${inlineMd(ln.replace(/^###\s+/, ""))}</h3>`; i++; continue; }
      if (/^##\s+/.test(ln)) { out += `<h2>${inlineMd(ln.replace(/^##\s+/, ""))}</h2>`; i++; continue; }
      if (/^#\s+/.test(ln)) { out += `<h1>${inlineMd(ln.replace(/^#\s+/, ""))}</h1>`; i++; continue; }
      if (/^>\s?/.test(ln)) { out += `<blockquote><p>${inlineMd(ln.replace(/^>\s?/, ""))}</p></blockquote>`; i++; continue; }
      if (/^---+\s*$/.test(ln)) { out += "<hr>"; i++; continue; }
      if (/^\s*([-*]|\d+\.)\s+/.test(ln)) {
        const ordered = /^\s*\d+\./.test(ln);
        const items = [];
        while (i < lines.length && /^\s*([-*]|\d+\.)\s+/.test(lines[i])) {
          items.push(`<li>${inlineMd(lines[i].replace(/^\s*([-*]|\d+\.)\s+/, ""))}</li>`);
          i++;
        }
        const tag = ordered ? "ol" : "ul";
        out += `<${tag}>${items.join("")}</${tag}>`;
        continue;
      }
      if (ln.trim() === "") { i++; continue; }
      out += `<p>${inlineMd(ln)}</p>`;
      i++;
    }
    return out;
  }

  /* ---------------- 表格 ---------------- */
  function tbl(headers, rows) {
    let h = "<table class='data'><thead><tr>" + headers.map((x) => `<th>${x}</th>`).join("") + "</tr></thead><tbody>";
    rows.forEach((r) => {
      h += `<tr class="${r.total ? "total" : ""}">` + r.cells.map((c) => {
        if (c && typeof c === "object") return `<td class="${c.cls || ""}">${c.v}</td>`;
        return `<td>${c}</td>`;
      }).join("") + "</tr>";
    });
    return h + "</tbody></table>";
  }

  function renderChart(res) {
    const diffs = ["简单", "中等", "困难", "极难"];
    const sp = res.summary.speed_by_diff, rd = res.summary.reduct_by_diff, lb = res.summary.speed_lb_by_diff;
    const W = 720, H = 250, padL = 46, padR = 18, padT = 28, padB = 42;
    const plotW = W - padL - padR, plotH = H - padT - padB, groupW = plotW / 4;
    const logs = diffs.map((d) => Math.log10(Math.max(1, sp[d] || 0) + 1));
    const maxLog = Math.max(...logs, 0.5) * 1.12;
    let svg = `<svg viewBox="0 0 ${W} ${H}" xmlns="http://www.w3.org/2000/svg" role="img" aria-label="各难度加速比与节点缩减率">`;
    svg += `<defs>
      <linearGradient id="g1" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#39ff88"/><stop offset="1" stop-color="#0a7a42"/></linearGradient>
      <linearGradient id="g2" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="#35e0c0"/><stop offset="1" stop-color="#0a5a4a"/></linearGradient>
    </defs>`;
    for (let k = 0; k <= 4; k++) {
      const y = padT + plotH - plotH * k / 4;
      svg += `<line x1="${padL}" y1="${y}" x2="${W - padR}" y2="${y}" stroke="rgba(57,255,136,.12)" stroke-width="1"/>`;
      svg += `<text x="${padL - 8}" y="${y + 4}" fill="#4a7a60" font-size="10" text-anchor="end" font-family="monospace">${k * 25}%</text>`;
    }
    diffs.forEach((d, i) => {
      const gx = padL + i * groupW, bw = 27, gap = 9;
      const x1 = gx + groupW / 2 - bw - gap / 2, x2 = gx + groupW / 2 + gap / 2;
      const h1 = Math.max(2, (logs[i] / maxLog) * plotH);
      svg += `<rect x="${x1}" y="${padT + plotH - h1}" width="${bw}" height="${h1}" rx="3" fill="url(#g1)" stroke="#39ff88" stroke-width=".6"/>`;
      const v = sp[d] || 0;
      const lab = (lb[d] ? "≥" : "") + (v >= 100 ? Math.round(v).toLocaleString() : v.toFixed(1)) + "×";
      svg += `<text x="${x1 + bw / 2}" y="${padT + plotH - h1 - 6}" fill="#39ff88" font-size="10.5" text-anchor="middle" font-family="monospace" font-weight="bold">${lab}</text>`;
      const h2 = Math.max(2, (rd[d] || 0) / 100 * plotH);
      svg += `<rect x="${x2}" y="${padT + plotH - h2}" width="${bw}" height="${h2}" rx="3" fill="url(#g2)" stroke="#35e0c0" stroke-width=".6"/>`;
      svg += `<text x="${x2 + bw / 2}" y="${padT + plotH - h2 - 6}" fill="#35e0c0" font-size="10" text-anchor="middle" font-family="monospace">${(rd[d] || 0).toFixed(1)}%</text>`;
      svg += `<text x="${gx + groupW / 2}" y="${H - 15}" fill="#7cffb2" font-size="12" text-anchor="middle" font-family="sans-serif">${d}</text>`;
    });
    svg += `<rect x="${padL}" y="7" width="12" height="9" rx="2" fill="url(#g1)"/><text x="${padL + 18}" y="15" fill="#6f9c84" font-size="10" font-family="sans-serif">加速比（log 刻度，示意量级）</text>`;
    svg += `<rect x="${padL + 230}" y="7" width="12" height="9" rx="2" fill="url(#g2)"/><text x="${padL + 248}" y="15" fill="#6f9c84" font-size="10" font-family="sans-serif">节点缩减率（0–100% 线性）</text>`;
    svg += "</svg>";
    $("#chart").innerHTML = svg;
  }

  function renderExperiment(res) {
    const s = res.summary;
    const cards = [
      { lbl: "普通回溯 · 预算内成功率", val: s.sr_b.toFixed(0) + "%", sub: `${s.total} 题中解出 ${Math.round(s.sr_b / 100 * s.total)} 题`, cls: "amber" },
      { lbl: "MRV · 预算内成功率", val: s.sr_m.toFixed(0) + "%", sub: "全部题目均求得正解", cls: "" },
      { lbl: "最大加速比（单题）", val: s.max_speed.toFixed(1) + "×", sub: "普通回溯 / MRV", cls: "cyan" },
      { lbl: "平均节点缩减率", val: s.avg_reduct.toFixed(2) + "%", sub: "相对普通回溯", cls: "" },
    ];
    $("#statCards").innerHTML = cards.map((c) =>
      `<div class="stat-card"><div class="lbl">${c.lbl}</div><div class="val ${c.cls}">${c.val}</div><div class="sub">${c.sub}</div></div>`
    ).join("");

    renderChart(res);
    $("#t1Budget").textContent = res.max_nodes.toLocaleString();

    $("#table1").innerHTML = tbl(
      ["题号", "难度", "空格", "回溯耗时(ms)", "MRV耗时(ms)", "MRV+度(ms)", "加速比", "回溯节点", "MRV节点", "节点缩减率", "正解(回溯/MRV)"],
      res.table1.map((x) => ({ cells: [
        x.id, x.diff, x.blanks, x.t_b.toFixed(3), x.t_m.toFixed(3),
        x.t_d !== null ? x.t_d.toFixed(3) : "-",
        { v: (x.speed_lb ? "≥" : "") + x.speed.toFixed(1) + "×", cls: "pos" },
        x.n_b.toLocaleString(), x.n_m.toLocaleString(), x.reduct.toFixed(2) + "%",
        { v: (x.ok_b ? "✓" : "✗") + "/" + (x.ok_m ? "✓" : "✗"), cls: x.ok_m ? "pos" : "neg" },
      ] }))
    );

    const r2 = res.table2.map((x) => ({ cells: [
      x.diff, x.count, x.t_b.toFixed(3), x.t_m.toFixed(3),
      { v: (x.speed_lb ? "≥" : "") + x.speed.toFixed(1) + "×", cls: "pos" },
      x.reduct.toFixed(2) + "%",
      { v: x.sr_b.toFixed(0) + "%", cls: x.sr_b < 100 ? "neg" : "pos" },
      { v: x.sr_m.toFixed(0) + "%", cls: "pos" },
    ] }));
    r2.push({ total: true, cells: [
      "总计", s.total, s.avg_t_b.toFixed(3), s.avg_t_m.toFixed(3), "-", "-",
      { v: s.sr_b.toFixed(0) + "%", cls: "neg" }, { v: s.sr_m.toFixed(0) + "%", cls: "pos" },
    ] });
    $("#table2").innerHTML = tbl(
      ["难度", "题数", "回溯平均耗时(ms)", "MRV平均耗时(ms)", "平均加速比", "平均节点缩减率", "回溯成功率", "MRV成功率"], r2
    );

    if (res.table3.length) {
      $("#table3").innerHTML = tbl(
        ["难度", "题数", "MRV平均节点", "MRV+度平均节点", "节点变化", "MRV平均耗时(ms)", "MRV+度平均耗时(ms)", "耗时变化"],
        res.table3.map((x) => ({ total: x.diff === "总计", cells: [
          x.diff === "总计" ? "总计" : x.diff, x.count, x.n_m.toFixed(0), x.n_d.toFixed(0),
          { v: (x.node_chg >= 0 ? "+" : "") + x.node_chg.toFixed(1) + "%", cls: x.node_chg <= 0 ? "pos" : "neg" },
          x.t_m.toFixed(3), x.t_d.toFixed(3),
          { v: (x.time_chg >= 0 ? "+" : "") + x.time_chg.toFixed(1) + "%", cls: x.time_chg <= 0 ? "pos" : "neg" },
        ] }))
      );
    }

    $("#conclusion").innerHTML = renderMarkdown(res.conclusion);
    $("#expResult").hidden = false;
    $("#expEmpty").hidden = true;
    $("#reportBody").innerHTML = renderMarkdown(res.report_md);
  }

  /* ---------------- 对比实验流程 ---------------- */
  let expTimer = null;
  function finishExpUI() {
    state.expRunning = false;
    $("#btnRunExp").disabled = false;
    $("#expProgressWrap").hidden = true;
    $("#btnDownloadCsv").disabled = false;
    $("#btnDownloadReport").disabled = false;
    $("#btnReportMd").disabled = false;
    toast("实验完成，结果已生成");
  }
  function resetExpUI() {
    state.expRunning = false;
    $("#btnRunExp").disabled = false;
    $("#expProgressWrap").hidden = true;
    $("#expEmpty").hidden = false;
  }
  function pollExperiment() {
    clearTimeout(expTimer);
    expTimer = setTimeout(async () => {
      try {
        const st = await api("/api/experiment/status");
        if (st.error) { toast("实验出错：" + st.error, "err"); resetExpUI(); return; }
        const pct = st.total ? Math.round(st.progress / st.total * 100) : 0;
        $("#expProgressBar").style.width = pct + "%";
        $("#expPct").textContent = pct + "%";
        $("#expLabel").textContent = st.running
          ? `正在求解：${st.label}  (${st.progress}/${st.total})`
          : (st.done ? "实验完成，正在整理结果…" : "准备中…");
        if (st.done && st.result) { state.expResult = st.result; renderExperiment(st.result); finishExpUI(); return; }
        if (st.done) { resetExpUI(); return; }
        pollExperiment();
      } catch (e) { toast("查询进度失败：" + e.message, "err"); resetExpUI(); }
    }, 320);
  }
  async function runExperiment() {
    if (state.expRunning) return;
    const budget = +$("#expBudget").value;
    state.expRunning = true;
    $("#btnRunExp").disabled = true;
    $("#expProgressWrap").hidden = false;
    $("#expEmpty").hidden = true;
    $("#expResult").hidden = true;
    $("#expProgressBar").style.width = "0%";
    $("#expPct").textContent = "0%";
    $("#expLabel").textContent = "启动实验…";
    try {
      const j = await api("/api/experiment/start", { max_nodes: budget });
      if (!j.started) { toast(j.reason || "实验已在运行", "warn"); }
      pollExperiment();
    } catch (e) { toast("启动失败：" + e.message, "err"); resetExpUI(); }
  }

  /* ---------------- 事件绑定 ---------------- */
  function bindEvents() {
    $$(".tab").forEach((t) => t.onclick = () => {
      $$(".tab").forEach((x) => x.classList.remove("active"));
      t.classList.add("active");
      $$(".view").forEach((v) => v.classList.remove("active"));
      $("#view-" + t.dataset.view).classList.add("active");
    });

    $("#algoTabs").addEventListener("click", (ev) => {
      const b = ev.target.closest("button");
      if (!b) return;
      $$("#algoTabs button").forEach((x) => x.classList.remove("active"));
      b.classList.add("active");
      state.algo = b.dataset.algo;
      clearMetrics();
    });

    // 数字键盘（事件委托，只需绑定一次，切换尺寸重建按钮后仍有效）
    $("#keypad").addEventListener("click", (ev) => {
      const b = ev.target.closest("button");
      if (!b) return;
      if (state.selected < 0) { toast("请先点击一个格子", "warn"); return; }
      setCell(state.selected, +b.dataset.k);
    });

    // ---- 自定义尺寸控件 ----
    $("#btnApplySize").onclick = () => {
      const n = +$("#sizeSelect").value;
      const p = state.sizes.find((x) => x.n === n);
      if (!p) { toast("请选择一个预设规格", "warn"); return; }
      applySize(p.n, p.br, p.bc);
    };
    $("#customN").onchange = () => {
      const n = +$("#customN").value;
      if (!(n >= 4 && n <= state.maxN)) { toast(`边长 N 需为 4–${state.maxN}`, "warn"); return; }
      const opts = buildBoxOptions(n);
      if (!opts.length) toast(`${n} 是质数，无法划分 ≥2×2 子宫格，请选合数`, "warn");
    };
    $("#btnApplyCustom").onclick = () => {
      const n = +$("#customN").value;
      if (!(n >= 4 && n <= state.maxN)) { toast(`边长 N 需为 4–${state.maxN}`, "err"); return; }
      let br, bc;
      const sh = $("#boxShape").value;
      if (sh) { [br, bc] = sh.split("x").map(Number); }
      if (!sh || br * bc !== n) {
        const opts = buildBoxOptions(n);
        if (!opts.length) {
          toast(`${n} 是质数，无法划分 ≥2×2 子宫格；请选合数（4/6/8/9/10/12/15/16）`, "err");
          return;
        }
        [br, bc] = opts[0];
      }
      applySize(n, br, bc);
    };

    $("#btnLoadPuzzle").onclick = () => loadBuiltinById($("#puzzleSelect").value);
    $("#puzzleSelect").onchange = () => loadBuiltinById($("#puzzleSelect").value);

    $("#btnPickImage").onclick = () => $("#fileImage").click();
    $("#fileImage").onchange = () => {
      const f = $("#fileImage").files[0];
      if (f) handleImageFile(f);
      $("#fileImage").value = "";
    };
    const dz = $("#dropZone");
    ["dragenter", "dragover"].forEach((e) => dz.addEventListener(e, (ev) => { ev.preventDefault(); dz.classList.add("drag"); }));
    ["dragleave", "drop"].forEach((e) => dz.addEventListener(e, (ev) => { ev.preventDefault(); dz.classList.remove("drag"); }));
    dz.addEventListener("drop", (ev) => { const f = ev.dataTransfer.files[0]; if (f) handleImageFile(f); });
    $("#btnToggleDebug").onclick = () => {
      if (!state.recog.debug) return;
      state.recog.showingDebug = !state.recog.showingDebug;
      $("#imagePreview").src = state.recog.showingDebug ? state.recog.debug : state.recog.original;
      $("#btnToggleDebug").textContent = state.recog.showingDebug ? "返回原图" : "查看识别框";
    };

    $("#btnParseText").onclick = () => parseTextAndLoad(true);
    $("#btnSample").onclick = async () => {
      if (isStd()) {
        try {
          const j = await api("/api/sample");
          $("#textPuzzle").value = j.text;
          parseTextAndLoad(false);
          toast("已载入示例文件，请点击题目按钮载入");
        } catch (e) { toast("读取示例失败：" + e.message, "err"); }
      } else {
        const n = state.n;
        const demo = Array.from({ length: n }, (_, r) =>
          Array.from({ length: n }, (_, c) =>
            (r + c) % 3 === 0 ? state.symbols[(r * n + c) % n] : ".").join("")
        ).join("\n");
        $("#textPuzzle").value = demo;
        toast(`已填入 ${n}×${n} 格式示例（每行 ${n} 个符号，'.' 为空格）`);
      }
    };
    $("#clueRange").oninput = () => $("#clueVal").textContent = $("#clueRange").value;
    $("#ratioRange").oninput = () => $("#ratioVal").textContent = $("#ratioRange").value + "%";
    $("#btnGenerate").onclick = async () => {
      if (state.busy) return;
      state.busy = true; showOverlay("正在生成题目…");
      try {
        if (isStd()) {
          const g = await api("/api/generate", { clues: +$("#clueRange").value });
          setPuzzle(parseGrid(g.grid), `随机出题 · ${g.difficulty} · ${g.clues} 个已知数`);
          toast(`生成完成：${g.difficulty}，${g.clues} 个已知数（唯一解）`);
        } else {
          const ratio = +$("#ratioRange").value / 100;
          const g = await api("/api/generate_general", {
            n: state.n, br: state.br, bc: state.bc, ratio,
          });
          setPuzzle(g.grid.slice(), `随机出题 · ${g.n}×${g.n} · ${g.clues} 个已知数`);
          const uq = g.unique === true ? "唯一解" : (g.unique === false ? "合法题（可能多解）" : "演示题（大尺寸跳过部分校验）");
          toast(`生成完成：${g.clues} 个已知数 · ${uq}`);
        }
      } catch (e) { toast("生成失败：" + e.message, "err"); }
      finally { state.busy = false; hideOverlay(); }
    };

    $("#btnSolve").onclick = doSolve;
    $("#btnClear").onclick = () => {
      if (state.busy) return;
      state.puzzle = new Array(NN()).fill(0);
      state.solvedCells.clear(); state.editedCells.clear(); state.suspect.clear();
      clearMetrics(); renderBoard();
      $("#boardMeta").textContent = `空白 ${state.n}×${state.n} 棋盘`;
      toast("已清空棋盘");
    };
    $("#btnReset").onclick = () => {
      if (state.busy) return;
      state.puzzle = state.given.slice();
      state.solvedCells.clear(); state.editedCells.clear();
      clearMetrics(); renderBoard();
      toast("已还原为原始题目");
    };

    document.addEventListener("keydown", (ev) => {
      const tag = (ev.target.tagName || "").toLowerCase();
      if (tag === "textarea" || tag === "input" || tag === "select" || state.busy) return;
      const k = ev.key.length === 1 ? ev.key.toUpperCase() : ev.key;
      let v = 0;
      if (/^[1-9]$/.test(k)) v = +k;
      else if (/^[A-Z]$/.test(k)) v = 10 + (k.charCodeAt(0) - 65);
      if (v >= 1 && v <= state.n) { if (state.selected >= 0) setCell(state.selected, v); return; }
      if (["0", "Delete", "Backspace", " "].includes(ev.key)) {
        ev.preventDefault();
        if (state.selected >= 0) setCell(state.selected, 0);
        return;
      }
      if (["ArrowUp", "ArrowDown", "ArrowLeft", "ArrowRight"].includes(ev.key)) {
        ev.preventDefault();
        let s = state.selected < 0 ? 0 : state.selected;
        const n = state.n, r = Math.floor(s / n), c = s % n;
        if (ev.key === "ArrowLeft" && c > 0) s -= 1;
        else if (ev.key === "ArrowRight" && c < n - 1) s += 1;
        else if (ev.key === "ArrowUp" && r > 0) s -= n;
        else if (ev.key === "ArrowDown" && r < n - 1) s += n;
        state.selected = s; renderBoard();
      }
    });

    $("#btnRunExp").onclick = runExperiment;
    $("#btnDownloadCsv").onclick = () => {
      if (state.expResult) download("实验结果对比表.csv", state.expResult.csv, "text/csv;charset=utf-8");
    };
    $("#btnDownloadReport").onclick = () => {
      if (state.expResult) download("实验报告.md", state.expResult.report_md, "text/markdown;charset=utf-8");
    };
    $("#btnReportMd").onclick = () => {
      if (state.expResult) download("实验报告.md", state.expResult.report_md, "text/markdown;charset=utf-8");
    };
    $("#btnOriginalReport").onclick = async () => {
      try { const j = await api("/api/report"); download("实验报告_原始版.md", j.markdown, "text/markdown;charset=utf-8"); }
      catch (e) { toast("下载失败：" + e.message, "err"); }
    };
  }

  /* ---------------- 启动 ---------------- */
  async function init() {
    // 心跳：让 exe 知道界面还开着；窗口关闭后服务会自动退出
    const beat = () => fetch("/api/ping").catch(() => {});
    beat();
    setInterval(beat, 4000);

    buildBoard();
    buildKeypad();
    bindEvents();
    try {
      await api("/api/health");
      $("#svcStatus").textContent = "系统就绪 · 本地服务已连接";
    } catch (e) {
      $("#svcStatus").textContent = "服务未连接";
      $("#statusDot").classList.add("off");
    }
    try { await loadSizes(); }
    catch (e) { toast("尺寸列表载入失败：" + e.message, "err"); }
    try { await loadPuzzles(); }
    catch (e) { toast("题库载入失败：" + e.message, "err"); }
    updateSizeUI();

    // 无头截图自测用（正常双击打开不带任何参数，行为不受影响）
    const q = new URLSearchParams(location.search);
    if (q.get("size")) {
      const n = +q.get("size");
      const opts = boxOptions(n);
      if (opts.length) applySize(n, opts[0][0], opts[0][1], { toast: false });
    }
    if (q.get("grid")) {
      // 同步载入盘面（无头截图自测用，避免异步 fetch 的时序问题）
      setPuzzle(parseGrid(q.get("grid")), `截图测试 · ${state.n}×${state.n}`);
    }
    if (q.get("autogen") === "1") setTimeout(() => $("#btnGenerate").click(), 350);
    if (q.get("view")) {
      const t = document.querySelector('.tab[data-view="' + q.get("view") + '"]');
      if (t) t.click();
    }
    if (q.get("autorun") === "1") setTimeout(runExperiment, 250);
    if (q.get("autotest_render") === "1") {
      api("/api/experiment/status").then((st) => {
        if (st.result) { state.expResult = st.result; renderExperiment(st.result); }
      }).catch(() => {});
    }
  }
  init();
})();
