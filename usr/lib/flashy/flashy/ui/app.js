"use strict";

const $ = (id) => document.getElementById(id);
const GiB = 1024 ** 3, MiB = 1024 ** 2;
const FS_NAMES = { fat16: "FAT", udf: "UDF", fat32: "FAT32", ntfs: "NTFS", exfat: "exFAT", ext2: "ext2", ext3: "ext3", ext4: "ext4" };
const CLUSTERS = {
  fat16: [2048, 4096, 8192, 16384, 32768], udf: [512],
  fat32: [512, 1024, 2048, 4096, 8192, 16384, 32768],
  ntfs: [512, 1024, 2048, 4096, 8192, 16384, 32768, 65536],
  exfat: [4096, 8192, 16384, 32768, 65536, 131072, 262144, 524288, 1048576],
  ext2: [1024, 2048, 4096], ext3: [1024, 2048, 4096], ext4: [1024, 2048, 4096],
};

const DOWNLOADS = [
  ["Windows 11", "https://www.microsoft.com/software-download/windows11"],
  ["Windows 10", "https://www.microsoft.com/software-download/windows10"],
  ["Ubuntu", "https://ubuntu.com/download/desktop"],
  ["Linux Mint", "https://linuxmint.com/download.php"],
  ["Fedora", "https://fedoraproject.org/workstation/download"],
  ["Debian", "https://www.debian.org/distrib/"],
  ["Arch Linux", "https://archlinux.org/download/"],
  ["openSUSE", "https://get.opensuse.org/"],
  ["Pop!_OS", "https://system76.com/pop/"],
  ["Kali Linux", "https://www.kali.org/get-kali/"],
  ["Manjaro", "https://manjaro.org/products/download/x86"],
  ["Zorin OS", "https://zorin.com/os/download/"],
  ["Raspberry Pi OS", "https://www.raspberrypi.com/software/operating-systems/"],
  ["FreeDOS", "https://www.freedos.org/download/"],
];

const S = { api: null, plat: null, set: {}, devices: [], device: null, info: null, busy: false, log: [], labelTouched: false, fsWanted: null, lastAction: "flash", resetTimer: null, fmtOnly: false, optical: [], damaged: [], map: "then", run: null };

function fmtSize(n) {
  if (n == null || !isFinite(n)) return "–";
  const u = ["B", "KB", "MB", "GB", "TB"]; let i = 0, v = n;
  while (v >= 1024 && i < u.length - 1) { v /= 1024; i++; }
  const s = i === 0 ? String(v) : v.toFixed(v >= 100 || i < 3 ? 0 : 1);
  return `${LANG === "de" ? s.replace(".", ",") : s} ${u[i]}`;
}
function fmtCluster(n) { return n >= 1024 ? `${n / 1024} KB` : `${n} B`; }
function fmtTime(sec) {
  sec = Math.max(0, Math.round(sec || 0));
  const m = Math.floor(sec / 60), s = sec % 60;
  return m ? `${m}:${String(s).padStart(2, "0")} min` : `${s} s`;
}
function esc(s) { return String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c])); }
function opt(value, text, selected) { const o = document.createElement("option"); o.value = value; o.textContent = text; if (selected) o.selected = true; return o; }
function log(msg) {
  const ts = new Date().toLocaleTimeString(LANG === "de" ? "de-DE" : "en-GB");
  String(msg).split("\n").forEach((l) => S.log.push(`[${ts}] ${l}`));
  if (S.log.length > 5000) S.log.splice(0, S.log.length - 5000);
  if ($("dlgLog").open) renderLog();
}
function sanitizeLabel(label, fs) {
  label = (label || "").trim();
  if (fs === "fat32" || fs === "fat16") label = label.toUpperCase().replace(/[*?.,;:/\\|+=<>[\]"]/g, "_").replace(/[^\x20-\x7e]/g, "_");
  else if (fs === "ntfs") label = label.replace(/[*?/\\|<>"]/g, "_");
  return label.slice(0, { fat32: 11, fat16: 11, exfat: 11, ntfs: 32 }[fs] || 16);
}
function defaultCluster(fs, size) {
  if (fs === "fat32") return size <= 260 * MiB ? 512 : size <= 8 * GiB ? 4096 : size <= 16 * GiB ? 8192 : size <= 32 * GiB ? 16384 : 32768;
  if (fs === "udf") return 512;
  if (fs === "fat16") return size <= 128 * MiB ? 2048 : size <= 512 * MiB ? 8192 : 32768;
  if (fs === "exfat") return size <= 256 * MiB ? 4096 : size <= 32 * GiB ? 32768 : 131072;
  return 4096;
}
async function call(name, ...args) {
  try { return await S.api[name](...args); }
  catch (e) { log(`${name}: ${e}`); return null; }
}

async function showDlg(id) {
  const d = $(id);
  if (d.open) await new Promise((res) => { d.addEventListener("close", res, { once: true }); d.close(); });
  d.returnValue = "";
  return new Promise((res) => { d.addEventListener("close", () => res(d.returnValue), { once: true }); d.showModal(); });
}
function dialog({ title, html, buttons, tone }) {
  $("dlgTitle").textContent = title || "";
  $("dlgTitle").className = tone || "";
  $("dlgBody").innerHTML = html || "";
  $("dlgActions").innerHTML = "";
  for (const b of buttons || [{ v: "ok", text: t("ok"), cls: "volt" }]) {
    const el = document.createElement("button");
    el.className = "btn " + (b.cls || "ghost"); el.value = b.v; el.textContent = b.text;
    $("dlgActions").appendChild(el);
  }
  return showDlg("dlg");
}
const message = (title, text, tone) => dialog({ title, html: `<p>${text}</p>`, tone });

function closeBlocked() { if (!$("dlg").open) message(t("close_title"), t("close_text"), "warn"); }

async function refreshDevices(force) {
  if (S.busy) return;
  const res = await call("list_devices", $("optHdd").checked);
  if (!res) return;
  const devs = res.devices || [];
  S.damaged = res.damaged || [];
  if ($("dlgRepair").open) renderRepair();
  const key = (l) => JSON.stringify(l);
  if (!force && key(devs) === key(S.devices)) return;
  const prev = S.device?.id;
  S.devices = devs;
  S.device = devs.find((d) => d.id === prev && d.size === S.device?.size
    && d.model === S.device?.model && d.serial === S.device?.serial)
    || (devs.length === 1 && !$("optHdd").checked ? devs[0] : null);
  if (!S.device) S.goneAt = S.goneAt || Date.now();
  else {
    if (S.goneAt && Date.now() - S.goneAt > 3000) clearResult();
    S.goneAt = 0;
  }
  if (devs.length) log(t("devices_found", { n: devs.length }) + ": " + devs.map((d) => `${d.name} (${d.path}, ${fmtSize(d.size)})`).join(", "));
  renderDevices();
  renderAll();
  if ($("dlgMulti").open) renderMulti();
}
function renderDeviceInfo() {
  const d = S.device, n = S.devices.length;
  $("stick").classList.toggle("none", !d);
  $("device").title = d ? [d.path, d.bus, ...(d.mounts || [])].filter(Boolean).join(" · ") : "";
  $("devName").textContent = d ? d.labels?.[0] || d.name : t(n ? "select_drive" : "plug_in");
  if (!S.busy) $("devSize").textContent = d ? fmtSize(d.size) : "";
  renderMap();
}

const C_NEW = "#ffd60a", C_KEEP = "#b8860b", C_OLD = "#8d969c", C_FREE = "#33383c", C_OK = "#4cc97f", C_ERR = "#f0605c";
function layoutNow(d) {
  const out = (d.parts || []).map((p, k) => [p.size, [p.label || FS_NAMES[p.fs] || p.fs || "?", fmtSize(p.size)].join(" "), k % 2 ? "#6b7479" : C_OLD]);
  const rest = d.size - out.reduce((a, p) => a + p[0], 0);
  if (rest > d.size * 0.02) out.push([rest, t("map_free", { n: fmtSize(rest) }), C_FREE]);
  return out;
}
function layoutThen(d) {
  const i = S.info, need = i ? i.image_size || i.file_size : 0, fs = FS_NAMES[$("fs").value] || "";
  if (writeMode() === "wtg") {
    const e = edition(), boot = 512 * MiB, room = d.size - boot - e.size;
    return room < 0 ? null : [[boot, t("map_boot"), C_KEEP], [e.size, `${e.name} ${fmtSize(e.size)}`, C_NEW], [room, t("map_room", { n: fmtSize(room) }), C_FREE]];
  }
  if (S.fmtOnly) return [[d.size, `${fs} ${fmtSize(d.size)}`, C_NEW]];
  if (!i || need > d.size) return null;
  const keep = +$("persist").value * GiB, rest = d.size - need - keep;
  const out = [[need, `${i.distro || (i.is_windows ? "Windows" : t("slot_image"))}${keep ? "" : " " + fmtSize(need)}`, C_NEW]];
  if (rest > 0) out.push([rest, t(writeMode() === "dd" ? "map_unused" : "map_room", { n: fmtSize(rest) }), C_FREE]);
  if (keep) out.push([keep, `${t("persist")} ${fmtSize(keep)}`, C_KEEP]);
  return out;
}
function renderMap() {
  const d = S.device, then = d && layoutThen(d), view = then && S.map === "then" ? "then" : "now";
  const parts = d ? (view === "then" ? then : layoutNow(d)) : [];
  $("mapSel").hidden = !then;
  for (const b of $("mapSel").children) b.setAttribute("aria-pressed", b.dataset.v === view);
  $("legend").innerHTML = parts.map(([, text, col]) => `<span><i style="background:${col}"></i>${esc(text)}</span>`).join("");
  drawCells(parts, d?.size || 0);
}

function drawCells(parts, total) {
  const cv = $("cells"), g = cv.getContext("2d"), dpr = window.devicePixelRatio || 1;
  const w = cv.clientWidth, h = cv.clientHeight, step = 8, cell = 6;
  if (!w) return;
  cv.width = Math.round(w * dpr); cv.height = Math.round(h * dpr); g.scale(dpr, dpr);
  const cols = Math.floor((w + 2) / step), rows = Math.floor((h + 2) / step), n = cols * rows, pad = (w - (cols * step - 2)) / 2;
  const ok = $("app").classList.contains("ok"), bad = $("app").classList.contains("failed");

  const colors = [];
  let sum = 0;
  for (const [size, , col] of parts) { sum += size; const end = Math.max(colors.length + 1, Math.round(sum / total * n)); while (colors.length < end && colors.length < n) colors.push(col); }
  const used = colors.filter((c) => c !== C_FREE).length || n, head = S.run ? Math.floor(S.run.pct / 100 * n) : -1;
  for (let k = 0; k < n; k++) {
    let col = colors[k] || (total ? C_FREE : "rgba(23,25,27,.14)");
    if (S.run) {

      col = k < head ? (S.run.check ? C_OK : C_NEW) : S.run.check ? C_NEW : C_FREE;
      if (k === head) col = "#fff";
    } else if (total && ok && k < used) col = C_OK;
    else if (total && bad && k < used) col = C_ERR;
    g.fillStyle = col;
    g.fillRect(pad + Math.floor(k / rows) * step, (k % rows) * step, cell, cell);
  }
}

function renderDevices() {
  const bk = $("bkDevice").value;
  for (const id of ["device", "bkDevice"]) {
    const sel = $(id); sel.innerHTML = "";
    if (!S.devices.length) { sel.appendChild(opt("", t("no_drive"))); sel.disabled = true; continue; }
    sel.disabled = false;
    sel.appendChild(opt("", t("select_drive"), !S.device));
    for (const d of S.devices) {
      const nm = d.labels?.[0] ? `${d.labels[0]} – ${d.name}` : d.name;
      sel.appendChild(opt(d.id, `${nm} (${fmtSize(d.size)})`, d.id === S.device?.id));
    }
  }
  const sel = $("bkDevice");
  if (S.optical.length && !S.devices.length) { sel.innerHTML = ""; sel.disabled = false; sel.appendChild(opt("", t("select_drive"))); }
  for (const o of S.optical) sel.appendChild(opt(o.id, `DVD: ${o.labels?.[0] || o.name} (${fmtSize(o.size)})`, o.id === bk));
}

async function pickImage() {
  if (S.busy) return;
  const res = await call("pick_image");
  if (!res) return;
  if (!res.ok) { message(t("error"), esc(res.msg), "error"); return; }
  const i = res.info;
  S.info = i; S.labelTouched = false; S.fmtOnly = false;
  clearResult();
  log(`ISO: ${i.path} · ${i.label || "–"} · ${fmtSize(i.image_size || i.file_size)}`);
  (i.problems || []).forEach((p) => log(`  ${p.level}: ${t("p_" + p.code)}`));

  $("scheme").value = i.compat?.bios === false && i.compat?.uefi ? "gpt" : "mbr";
  $("target").innerHTML = "";
  S.fsWanted = (i.large_files || []).some((f) => !/install\.(wim|esd)$/i.test(f.path)) ? "ntfs" : "fat32";
  $("persist").value = 0;
  renderAll();
}

function renderAll() {
  renderOptions(); renderImage(); renderSegs(); renderDeviceInfo(); renderCheck(); renderDock(); scheduleFit(); }

let fitTimer = null;
function scheduleFit() { clearTimeout(fitTimer); fitTimer = setTimeout(autoFit, 60); }
function autoFit() {
  const delta = $("inner").offsetHeight - $("main").clientHeight;
  if (Math.abs(delta) > 2) call("fit", delta);
}

function renderSegs() {
  for (const seg of document.querySelectorAll(".seg[data-for]")) {
    const sel = $(seg.dataset.for);
    seg.innerHTML = [...sel.options].map((o) => `<button type="button" data-v="${esc(o.value)}" aria-pressed="${o.selected}"${sel.disabled ? " disabled" : ""}>${esc(o.textContent)}</button>`).join("");
  }
}

function clearResult() { clearTimeout(S.resetTimer); $("app").classList.remove("ok", "failed"); renderMap(); }

function renderImage() {
  const i = S.info, sel = $("boot");
  sel.innerHTML = "";
  sel.appendChild(opt("image", t("do_write"), !S.fmtOnly));
  sel.appendChild(opt("none", t("do_format"), S.fmtOnly));
  $("imageRow").hidden = S.fmtOnly;
  $("imageRow").firstElementChild.classList.toggle("on", !!i);
  $("imgName").textContent = i ? i.name : t("no_image");
  $("imgName").title = i ? i.path : "";
  const fmt = i && ({ vhd: "VHD", zip: "ZIP", xz: "XZ", gzip: "GZ", bzip2: "BZ2", zstd: "ZST" }[i.image_format] || "IMG");
  $("imgMeta").textContent = i ? [i.is_windows ? "Windows" : i.distro || (i.is_linux ? "Linux" : i.is_iso ? "ISO" : fmt), fmtSize(i.image_size || i.file_size),
    t({ dd: "m_dd", iso: "m_iso", wtg: "m_wtg" }[writeMode()])].join(" · ") : t("no_image_sub");
  $("btnHash").hidden = !i;
  $("btnHash").disabled = !i;
}

function edition() { const l = S.info?.editions || []; return l.find((e) => e.index === +$("edition").value) || l[0]; }

function writeMode() {
  const i = S.info;
  if (!i || S.fmtOnly) return "iso";
  if (!i.is_iso) return "dd";
  if (i.editions?.length && $("use").value === "wtg") return "wtg";
  if (i.is_windows || +$("persist").value > 0) return "iso";
  return S.set.linux_mode === "iso" ? "iso" : "dd";
}

function problemsFor() {
  const i = S.info;
  if (!i || S.fmtOnly) return [];
  const list = [...(i.problems || [])];
  const bigWim = i.install_wim && i.install_wim.size > 4 * GiB - 1;
  if (writeMode() === "iso" && $("fs").value === "fat32" && bigWim && S.plat && S.plat.can_split_wim === false)
    list.push({ code: "no_split", level: "error" });
  if (writeMode() === "iso" && ["ntfs", "exfat"].includes($("fs").value) && i.compat?.uefi && $("target").value !== "bios")
    list.push({ code: "ntfs_uefi", level: "warn" });
  if (writeMode() === "wtg") {
    if (S.plat?.wtg_missing) list.push({ code: "wtg_tools", level: "error", text: S.plat.wtg_missing });
    else if (S.device && S.device.size < edition().need)
      list.push({ code: "wtg_small", level: "error", text: t("p_wtg_small_d", { need: fmtSize(edition().need), have: fmtSize(S.device.size) }) });
    else list.push({ code: "wtg_speed", level: "warn" });
  }
  return list;
}

function renderCheck() {
  const i = S.info, show = !!i && !S.fmtOnly;
  if (!show) { $("compat").innerHTML = $("problems").innerHTML = ""; return; }
  const c = i.compat || {}, dd = writeMode() === "dd", tgt = $("target").value;
  const bios = !!c.bios && (dd || tgt !== "uefi"), uefi = !!c.uefi && (dd || tgt !== "bios");
  const sb = c.secure_boot === true && uefi && !(writeMode() === "iso" && $("fs").value !== "fat32");
  const cpu = { x64: "cpu_x64", x86: "cpu_x86", ia32: "cpu_x86", arm64: "cpu_arm", arm: "cpu_arm" }[c.arch];
  const items = [["BIOS", bios ? "ok" : "no"], ["UEFI", uefi ? "ok" : "no"]];
  if (uefi) items.push([sb ? "Secure Boot" : t("sb_off"), sb ? "ok" : "warn"]);
  if (cpu) items.push([t(cpu), cpu === "cpu_x64" ? "ok" : "warn"]);
  const probs = problemsFor();
  const generic = probs.some((p) => p.code === "disk_generic");
  $("compat").innerHTML = generic ? `<li>${esc(t("verdict_disk"))}</li>` : items.map(([a, cls]) => `<li class="${cls}">${esc(a)}</li>`).join("");
  $("problems").innerHTML = probs.map((p) => `<li class="${p.level}"><strong>${esc(t("p_" + p.code))}</strong>
      <p>${esc(p.text || t("p_" + p.code + "_d"))} <em>${esc(t("p_" + p.code + "_f"))}</em></p></li>`).join("");
}

function renderOptions() {
  const i = S.info, plat = S.plat || {}, image = !S.fmtOnly;

  const scheme = $("scheme").value, tgt = $("target"), prevT = tgt.value || "both";
  tgt.innerHTML = "";
  const targets = scheme === "gpt" ? [["uefi", "UEFI"]]
    : image ? [["both", t("t_all")], ["bios", "BIOS"], ["uefi", "UEFI"]] : [["both", t("t_all")]];
  targets.forEach(([v, x]) => tgt.appendChild(opt(v, x, v === prevT)));

  const eds = (image && i?.editions) || [], use = $("use"), prevUse = use.value || "install";
  $("useRow").hidden = !eds.length;
  use.innerHTML = "";
  [["install", t("use_install")], ["wtg", t("use_wtg")]].forEach(([v, x]) => use.appendChild(opt(v, x, v === prevUse)));
  const wtg = eds.length > 0 && use.value === "wtg", ed = $("edition"), prevEd = +ed.value;
  $("editionFld").hidden = !wtg; $("useFld").classList.toggle("span", !wtg);
  ed.innerHTML = "";
  const first = eds.find((e) => e.index === prevEd) || eds.find((e) => / Pro$/.test(e.name)) || eds[0];
  eds.forEach((e) => ed.appendChild(opt(String(e.index), e.name, e === first)));
  $("fsFld").hidden = $("clusterFld").hidden = wtg;

  const persistOk = image && !!i?.persistence && !!plat.persistence && !!S.device;
  $("persistRow").hidden = !persistOk;
  if (persistOk) {
    const free = S.device.size - (i.image_size || i.file_size) - 512 * MiB;
    const max = Math.max(0, Math.min(256, Math.floor(free / GiB)));
    $("persist").max = max;
    if (+$("persist").value > max) $("persist").value = max;
  } else $("persist").value = 0;
  const pGb = +$("persist").value;
  $("persistOut").textContent = pGb ? `${pGb} GB` : t("persist_off");

  let allowed = (plat.supports_fs || ["fat32", "ntfs", "exfat"]).filter((f) => !image || ["fat32", "ntfs", "exfat"].includes(f))
    .filter((f) => f !== "fat16" || (S.device && S.device.size <= 4 * GiB));
  if (pGb) allowed = ["fat32"];
  const fsSel = $("fs"), prevFs = S.fsWanted || fsSel.value || (image ? "fat32" : "exfat");
  S.fsWanted = null; fsSel.innerHTML = "";
  allowed.forEach((f) => fsSel.appendChild(opt(f, FS_NAMES[f] + (image && f === "fat32" ? ` (${t("rec")})` : ""), f === prevFs)));
  const fs = fsSel.value;

  const cl = $("cluster"), prevCl = cl.dataset.fs === fs ? cl.value : "";
  const def = defaultCluster(fs, S.device?.size || 16 * GiB);
  cl.innerHTML = ""; cl.dataset.fs = fs;
  (CLUSTERS[fs] || []).forEach((c) => cl.appendChild(opt(String(c), fmtCluster(c) + (c === def ? ` (${t("std")})` : ""), prevCl ? String(c) === prevCl : c === def)));

  if (!S.labelTouched) $("label").value = wtg ? "Windows" : image ? (i?.label || "") : (S.device?.labels?.[0] || "USB");

  const dd = image && !!i && writeMode() === "dd";
  for (const id of ["layoutOpts", "tickQuick", "tickExt"]) $(id).hidden = dd;
  if (wtg) $("tickExt").hidden = true;
  $("ddNote").hidden = !dd;
  $("targetFld").hidden = !image; $("schemeFld").classList.toggle("span", !image);
  $("passWrap").hidden = !$("optBad").checked;
}

function renderDock() {
  if (S.busy) return;
  const go = $("btnGo"), fmt = S.fmtOnly;
  let ready = false, status;
  const errs = problemsFor().some((p) => p.level === "error");
  if (!fmt && !S.info) status = t("st_pick_image");
  else if (!S.device) status = t("st_pick_drive");
  else if (!fmt && errs) status = t("st_problem");
  else { ready = true; status = fmt ? t("st_ready_format") : t("st_ready_flash"); }
  go.disabled = !ready;
  if (!$("app").classList.contains("ok") && !$("app").classList.contains("failed")) { $("stMain").textContent = status; $("stSub").textContent = ""; }
  $("goText").textContent = t(fmt ? "go_format" : "start");
}

async function startFlash(drives) {
  const i = S.info, fmt = S.fmtOnly && !drives, d = drives ? drives[0] : S.device;
  if (!d || (!fmt && !i)) return;
  let mode = "iso", win = {};
  if (!fmt) {
    mode = writeMode();
    if (i.is_windows && !i.xp) {
      const wtg = mode === "wtg";
      $("wBypassRow").hidden = wtg; $("wDisksRow").hidden = !wtg;
      $("winLead").textContent = t(wtg ? "wtg_lead" : "win_lead");
      const r = await showDlg("dlgWin");
      if (r !== "ok" && r !== "plain") return;
      if (r === "ok") {
        win = {
          bypass_hw: $("wBypass").checked, bypass_online: $("wOnline").checked,
          local_user: $("wUserOn").checked ? $("wUser").value.trim() : "",
          regional: $("wRegional").checked, no_privacy: $("wPrivacy").checked, no_bitlocker: $("wBitlocker").checked,
          offline_disks: $("wDisks").checked,
        };
        if ($("wUserOn").checked && !win.local_user) { await message(t("error"), t("w_need_user"), "error"); return; }
      }
    } else if (i.is_iso && i.hybrid && !+$("persist").value && S.set.linux_mode === "ask") {
      const r = await dialog({
        title: t("mode_title"),
        html: `<label class="choice"><input type="radio" name="m" value="dd" checked><div><b>${t("mode_dd")}</b><small>${t("mode_dd_sub")}</small></div></label>
               <label class="choice"><input type="radio" name="m" value="iso"><div><b>${t("mode_iso")}</b><small>${t("mode_iso_sub")}</small></div></label>`,
        buttons: [{ v: "cancel", text: t("cancel") }, { v: "ok", text: t("continue"), cls: "volt" }],
      });
      if (r !== "ok") return;
      mode = document.querySelector("input[name=m]:checked")?.value || "dd";
    }
    const need = i.image_size || i.file_size;
    if (!drives && mode !== "wtg" && (!i.compression || i.size_exact) && need > d.size) { await message(t("error"), t("too_small", { need: fmtSize(need), have: fmtSize(d.size) }), "error"); return; }
  }
  if (!drives && !(await confirmErase(d, fmt ? t("go_format") : t("confirm_go")))) return;

  const fs = mode === "wtg" ? "ntfs" : $("fs").value;
  const opts = {
    action: "flash", device: d, image: fmt ? null : i.path, boot: fmt ? "none" : "image", write_mode: mode,
    scheme: $("scheme").value, target: $("target").value, fs, cluster: +$("cluster").value || null,
    label: sanitizeLabel($("label").value, fs) || (fmt ? "USB" : "FLASHY"),
    edition: mode === "wtg" ? edition().index : null,
    quick: $("optQuick").checked, ext_label: $("optExt").checked && mode !== "wtg", verify: $("optVerify").checked,
    badblocks: $("optBad").checked, bb_passes: +$("optPasses").value,
    persistence_mb: (+$("persist").value || 0) * 1024, win, eject: !!S.set.eject,
  };
  if (drives) { startMulti({ ...opts, action: "multi", device: null, devices: drives, cluster: null }); return; }
  log(`Start: ${fmt ? "format" : mode.toUpperCase()} → ${d.name} (${d.path}) · ${opts.scheme}/${opts.target}/${fs}/${opts.cluster}/"${opts.label}"`);
  run(opts, fmt ? "format" : "flash");
}

function tooSmall(d) { const i = S.info; return !!i && (!i.compression || i.size_exact) && (i.image_size || i.file_size) > d.size; }
function renderMulti() {
  const on = new Set([...$("muList").querySelectorAll("input:checked")].map((e) => e.value));
  $("muLead").textContent = S.info && !S.fmtOnly ? t("multi_lead", { n: S.info.name }) : t("multi_need");
  $("muList").innerHTML = S.devices.map((d) => `<label class="drive"><input type="checkbox" value="${esc(d.id)}"${on.has(d.id) && !tooSmall(d) ? " checked" : ""}${tooSmall(d) ? " disabled" : ""}>
    <b>${esc(d.labels?.[0] || d.name || t("no_name"))}</b><small>${esc(d.path)}, ${fmtSize(d.size)}${tooSmall(d) ? ", " + t("multi_small") : ""}</small></label>`).join("") || `<p>${t("no_drive")}</p>`;
  multiReady();
}
function multiReady() {
  const n = $("muList").querySelectorAll("input:checked").length;
  $("muGo").disabled = !S.info || S.fmtOnly || !n || n > 16 || problemsFor().some((p) => p.level === "error");
}
async function openMulti() {
  if (S.busy) return;
  if (!S.plat.pro.active) { openPro(); return; }
  await refreshDevices(true);
  $("muList").innerHTML = ""; $("muCompany").value = S.set.company || "";
  renderMulti();
  if (await showDlg("dlgMulti") !== "ok") return;
  const ids = [...$("muList").querySelectorAll("input:checked")].map((e) => e.value);
  const drives = S.devices.filter((d) => ids.includes(d.id));
  if ($("muCompany").value.trim() !== (S.set.company || "")) await setSetting("company", $("muCompany").value.trim());
  if (drives.length) startFlash(drives);
}
function startMulti(opts) {
  S.report = null;
  $("runTitle").textContent = t("multi_run", { n: opts.devices.length });
  $("runList").innerHTML = opts.devices.map((d) => `<div class="drive"><b>${esc(d.labels?.[0] || d.name || t("no_name"))}</b><small>${esc(d.path)}</small><output>0 %</output>
    <div class="meter"><div></div></div><small class="state">${t("multi_wait")}</small></div>`).join("");
  $("runNote").textContent = ""; $("runStop").hidden = false; $("runStop").disabled = false; $("runClose").hidden = $("runReport").hidden = true;
  log(`Start: ${opts.devices.length} × ${opts.write_mode.toUpperCase()} → ${opts.devices.map((d) => d.path).join(", ")}`);
  showDlg("dlgRun");
  run(opts, "multi");
}
function driveEvent(ev) {
  const row = $("runList").children[ev.index];
  if (!row) return;
  const pct = Math.max(0, Math.min(100, Number(ev.percent) || 0));
  row.querySelector("output").textContent = `${Math.floor(pct)} %`;
  row.querySelector(".meter div").style.width = `${pct}%`;
  row.querySelector(".state").textContent = ev.done ? (ev.ok ? t("multi_ok") : ev.msg) : ev.step || "";
  if (ev.done) row.classList.add(ev.ok ? "ok" : "bad");
}
function finishMulti(ev) {
  const list = ev.summary?.results || [], good = list.filter((r) => r.ok).length;
  list.forEach((r, k) => { if (r.ok && r.summary.verified) $("runList").children[k].querySelector(".state").textContent = t("multi_ok_v"); });
  $("runTitle").textContent = list.length ? t("multi_done", { g: good, n: list.length }) : t("failed");
  $("runNote").textContent = list.length ? "" : ev.msg || "";
  $("runStop").hidden = true; $("runClose").hidden = false; $("runReport").hidden = !list.length;
  S.report = list.length ? ev.summary : null;
}
function openPro() {
  $("proKey").value = ""; $("proNote").textContent = S.plat.pro.active ? t("pro_on") : ""; $("proNote").className = "hint";
  $("proBuy").textContent = t("pro_buy", { p: S.plat.pro.price }); $("proBuy").hidden = S.plat.pro.active;
  showDlg("dlgPro");
}
async function usePro() {
  $("proUse").disabled = true; $("proNote").className = "hint"; $("proNote").textContent = t("pro_check");
  const r = await call("activate_pro", $("proKey").value);
  $("proUse").disabled = false;
  $("proNote").textContent = r?.msg || t("failed"); $("proNote").className = "hint " + (r?.ok ? "ok" : "bad");
  if (r?.ok) { S.plat.pro.active = true; $("proBuy").hidden = true; }
}

async function confirmErase(d, goText) {
  const nm = esc(d.labels?.[0] ? `${d.labels[0]} (${d.name})` : d.name);
  const r = await dialog({
    title: t("confirm_title"), tone: "warn",
    html: `<p>${t("confirm_text", { name: nm, size: fmtSize(d.size) })}</p>${S.plat.elevate_via ? `<p>${t("confirm_pw")}</p>` : ""}`,
    buttons: [{ v: "cancel", text: t("cancel") }, { v: "ok", text: goText, cls: "danger" }],
  });
  return r === "ok";
}

async function openBackup() {
  if (S.busy) return;
  $("bkPath").value = ""; $("bkGo").disabled = true;
  S.optical = (await call("list_optical"))?.devices || [];
  $("bkDevice").value = "";
  renderDevices(); $("bkFmtRow").hidden = backupExt() === "iso";
  const r = await showDlg("dlgBackup");
  const src = backupSource();
  if (r !== "ok" || !src || !$("bkPath").value) return;
  log(`Backup: ${src.path} → ${$("bkPath").value}`);
  run({ action: "backup", device: src, backup_path: $("bkPath").value }, "backup");
}
function backupSource() { return [...S.devices, ...S.optical].find((d) => d.id === $("bkDevice").value) || null; }
function backupExt() { return S.optical.some((o) => o.id === $("bkDevice").value) ? "iso" : $("bkFmt").value; }

function repairList() { return [...S.devices, ...S.damaged.filter((d) => d.problem === "ro")]; }
function renderRepair() {
  const sel = $("rpDevice"), prev = sel.value, list = repairList();
  sel.innerHTML = "";
  sel.appendChild(opt("", t(list.length ? "select_drive" : "no_drive")));
  for (const d of list) sel.appendChild(opt(d.id, `${d.labels?.[0] || d.name || t("no_name")} (${fmtSize(d.size)}, ${d.path})`, d.id === prev));
  const d = list.find((x) => x.id === sel.value), empty = S.damaged.filter((x) => x.problem === "empty");
  $("rpNote").textContent = d?.problem === "ro" ? t("repair_ro")
    : !d && empty.length ? t("repair_empty", { n: empty.map((x) => `${x.name} (${x.path})`).join(", ") })
    : !list.length ? t("repair_none") : "";
  $("rpGo").disabled = !d;
}
async function openRepair() {
  if (S.busy) return;
  await refreshDevices(true);
  $("rpDevice").value = ""; renderRepair();
  if (S.device) { $("rpDevice").value = S.device.id; renderRepair(); }
  if (await showDlg("dlgRepair") !== "ok") return;
  const d = repairList().find((x) => x.id === $("rpDevice").value);
  if (!d || !(await confirmErase(d, t("go_repair")))) return;
  log(`Repair: ${d.name} (${d.path})`);
  run({ action: "repair", device: d, label: sanitizeLabel($("rpLabel").value, "fat32") || "USB" }, "repair");
}

async function run(opts, action) {
  S.lastAction = action;
  setBusy(true);
  const res = await call("start", opts);
  if (!res || !res.ok) { setBusy(false); finish({ ok: false, msg: res?.msg || t("failed") }); return; }
  poll();
}

function setBusy(on) {
  S.busy = on;
  clearTimeout(S.resetTimer);
  const app = $("app");
  app.classList.toggle("busy", on);
  app.classList.remove("ok", "failed");
  $("btnGo").hidden = on; $("btnCancel").hidden = !on;
  S.run = on ? { pct: 0, check: false } : null;
  $("btnCancel").disabled = false;
  if (on) { $("devSize").textContent = "0 %"; $("stMain").textContent = "…"; $("stSub").textContent = ""; }
  renderDeviceInfo(); scheduleFit();
}

async function poll() {
  if (!S.busy) return;
  const r = await call("poll");
  for (const ev of r?.events || []) {
    if (ev.type === "log") log(ev.msg);
    else if (ev.type === "drive") driveEvent(ev);
    else if (ev.type === "progress") {
      const pct = Math.max(0, Math.min(100, Number(ev.percent) || 0));
      S.run = { pct, check: /prüf|verif|test/i.test(ev.step || "") };
      $("devSize").textContent = `${Math.floor(pct)} %`;
      renderMap();
      $("stMain").textContent = ev.step || "";
      $("stSub").textContent = (ev.speed ? t("speed_eta", { speed: fmtSize(ev.speed), eta: ev.eta != null ? fmtTime(ev.eta) : "…" }) : "");
    } else if (ev.type === "done") { finish(ev); return; }
  }
  setTimeout(poll, 200);
}

async function finish(ev) {
  setBusy(false);
  const s = ev.summary || {}, app = $("app"), multi = S.lastAction === "multi";
  if (multi) finishMulti(ev);
  if (ev.ok) {
    app.classList.add("ok");
    $("stMain").textContent = { flash: t("done_flash"), format: t("done_format"), backup: t("done_backup"), repair: t("done_repair"), multi: $("runTitle").textContent }[S.lastAction];
    $("stSub").textContent = t("elapsed", { t: fmtTime(s.seconds) });
    log(`OK (${fmtTime(s.seconds)})`);
    const notes = (s.warnings || []).filter((w) => ["wtg_no_uefi", "win7_efi_failed"].includes(w));
    if (s.bios_boot === false) notes.push("bios");
    if (notes.length) message(t("notes_title"), notes.map((n) => esc(t(`p_n_${n}_d`))).join("</p><p>"), "warn");
    if (s.usable) message(t("repair_title"), esc(t("repair_part", { n: fmtSize(s.usable) })));
  } else {
    app.classList.add("failed");
    $("stMain").textContent = ev.cancelled ? t("cancelled") : multi ? $("runTitle").textContent : t("failed");
    $("stSub").textContent = "";
    log(ev.cancelled ? "Cancelled." : `Error: ${ev.msg}`);
    if (!ev.cancelled && !multi) message(t("error"), esc(ev.msg), "error");
  }
  renderMap();

  S.resetTimer = setTimeout(() => { clearResult(); renderDock(); scheduleFit(); }, ev.ok ? 60000 : 8000);
  refreshDevices(true);
}

async function openHash() {
  if (!S.info) return;
  $("hashFile").textContent = S.info.path; $("hashList").innerHTML = ""; $("hashCompare").value = ""; $("hashMatch").textContent = "";
  $("hashBar").style.width = "0%";
  showDlg("dlgHash");
  await call("start_checksum", S.info.path);
  const tick = async () => {
    if (!$("dlgHash").open) return;
    const r = await call("poll_checksum");
    if (!r) return;
    $("hashBar").style.width = `${r.percent}%`;
    if (r.result) {
      const names = { md5: "MD5", sha1: "SHA-1", sha256: "SHA-256", sha512: "SHA-512" };
      $("hashList").innerHTML = Object.entries(r.result).map(([k, v]) => `<dt>${names[k] || k}</dt><dd data-h="${esc(v)}">${esc(v)}</dd>`).join("");
      compareHash();
    } else if (r.running) setTimeout(tick, 150);
    else if (r.error) { $("hashMatch").textContent = r.error; $("hashMatch").className = "hint bad"; }
  };
  tick();
}
function compareHash() {
  const want = ($("hashCompare").value.trim().toLowerCase().match(/[0-9a-f]{32,128}/) || [""])[0];
  const dds = [...$("hashList").querySelectorAll("dd")];
  dds.forEach((d) => d.classList.toggle("hit", !!want && d.dataset.h === want));
  const m = $("hashMatch");
  if (!want || !dds.length) { m.textContent = ""; m.className = "hint"; return; }
  const hit = dds.some((d) => d.dataset.h === want);
  m.textContent = hit ? "✓ " + t("hash_ok") : "✕ " + t("hash_bad");
  m.className = "hint " + (hit ? "ok" : "bad");
}

function renderSettings() {
  const p = S.plat, st = S.set;
  $("setLang").value = st.lang || "auto"; $("setLinux").value = st.linux_mode || "ask";
  $("setVerify").checked = st.verify !== false; $("setEject").checked = !!st.eject;
  $("abDev").textContent = p.developer; $("abSite").textContent = p.author;
  $("abVer").textContent = p.version; $("abOs").textContent = p.os_pretty;
  $("btnCoffee").hidden = $("btnTip").hidden = !p.donate;
  $("btnPro").hidden = $("btnMulti").hidden = !p.pro.available;
}
async function setSetting(k, v) { S.set[k] = v; await call("set_setting", k, v); }
async function reloadPlatform() {
  const p = await call("get_platform");
  if (!p) return;
  S.plat = p; S.set = p.settings || {}; LANG = p.lang;
  applyI18n(); renderSettings(); renderDevices(); renderAll();
}
function renderLog() { const a = $("logText"); a.value = S.log.join("\n"); a.scrollTop = a.scrollHeight; }

function bind() {
  $("btnSettings").addEventListener("click", () => { if (!S.busy) { renderSettings(); showDlg("dlgSettings"); } });
  $("btnBackup").addEventListener("click", openBackup);
  $("btnRepair").addEventListener("click", openRepair);
  $("rpDevice").addEventListener("change", renderRepair);
  $("btnDownload").addEventListener("click", () => { if (!S.busy) showDlg("dlgDownload"); });
  $("dlList").innerHTML = DOWNLOADS.map(([n, u]) => `<button class="btn ghost" type="button" data-u="${esc(u)}">${esc(n)}</button>`).join("");
  $("dlList").addEventListener("click", (e) => { const b = e.target.closest("button"); if (b) call("open_url", b.dataset.u); });
  $("btnLog").addEventListener("click", () => { renderLog(); showDlg("dlgLog"); });
  $("btnLogClear").addEventListener("click", () => { S.log = []; renderLog(); });
  $("btnLogSave").addEventListener("click", () => call("save_log", S.log.join("\n")));
  for (const id of ["btnCoffee", "btnTip"]) $(id).addEventListener("click", () => call("open_url", S.plat.donate));
  $("btnMulti").addEventListener("click", openMulti);
  $("btnPro").addEventListener("click", openPro);
  $("proUse").addEventListener("click", usePro);
  $("proBuy").addEventListener("click", () => call("open_url", S.plat.pro.url));
  $("muList").addEventListener("change", multiReady);
  $("dlgRun").addEventListener("cancel", (e) => { if (S.busy) e.preventDefault(); });
  $("runStop").addEventListener("click", () => { $("runStop").disabled = true; call("cancel"); });
  $("runReport").addEventListener("click", async () => {
    const r = S.report && await call("save_report", S.report);
    if (r) $("runNote").textContent = r.ok ? t("report_ok", { p: r.path }) : r.msg;
  });
  $("abSite").addEventListener("click", (e) => { e.preventDefault(); call("open_url", S.plat.website); });

  $("boot").addEventListener("change", (e) => {
    S.fmtOnly = e.target.value === "none"; S.labelTouched = false; clearResult(); renderAll();
    if (!S.fmtOnly && !S.info) pickImage();
  });
  $("btnPick").addEventListener("click", pickImage);
  $("btnHash").addEventListener("click", openHash);
  $("dlgHash").addEventListener("close", () => call("cancel_checksum"));
  $("hashCompare").addEventListener("input", compareHash);
  document.addEventListener("click", (e) => {
    const b = e.target.closest(".seg button"), seg = b?.parentElement;
    if (!b || b.disabled) return;
    if (seg.id === "mapSel") { S.map = b.dataset.v; renderMap(); return; }
    const sel = $(seg.dataset.for);
    if (sel.value === b.dataset.v) return;
    sel.value = b.dataset.v; sel.dispatchEvent(new Event("change"));
    seg.querySelector("[aria-pressed=true]")?.focus();
  });
  $("device").addEventListener("change", (e) => { S.device = S.devices.find((d) => d.id === e.target.value) || null; clearResult(); renderAll(); });
  const bkChanged = () => { $("bkPath").value = ""; $("bkGo").disabled = true; $("bkFmtRow").hidden = backupExt() === "iso"; };
  $("bkDevice").addEventListener("change", bkChanged);
  $("bkFmt").addEventListener("change", bkChanged);
  for (const id of ["use", "edition", "scheme", "target", "fs", "cluster", "optBad", "optQuick", "optExt"]) $(id).addEventListener("change", renderAll);
  $("persist").addEventListener("input", renderAll);
  $("label").addEventListener("input", () => { S.labelTouched = true; renderAll(); });
  $("label").addEventListener("blur", () => { if ($("label").value) $("label").value = sanitizeLabel($("label").value, $("fs").value); });
  $("optHdd").addEventListener("change", () => { setSetting("show_hdd", $("optHdd").checked); refreshDevices(true); });
  $("optVerify").addEventListener("change", () => { setSetting("verify", $("optVerify").checked); renderAll(); });
  $("wUserOn").addEventListener("change", () => { $("wUser").disabled = !$("wUserOn").checked; if ($("wUserOn").checked) $("wUser").focus(); });

  $("bkPick").addEventListener("click", async () => {
    const p = await call("pick_backup_target", backupSource()?.labels?.[0] || backupSource()?.name || "usb", backupExt());
    if (p) { $("bkPath").value = p; $("bkGo").disabled = !backupSource(); }
  });

  $("btnGo").addEventListener("click", () => { if (!S.busy) startFlash(); });
  $("btnCancel").addEventListener("click", async () => {
    const r = await dialog({ title: t("cancel"), tone: "warn", html: `<p>${t("cancel_q")}</p>`,
      buttons: [{ v: "no", text: t("go_on") }, { v: "yes", text: t("cancel"), cls: "danger" }] });
    if (r === "yes" && S.busy) { $("btnCancel").disabled = true; await call("cancel"); }
  });

  $("setLang").addEventListener("change", async () => { await setSetting("lang", $("setLang").value); await reloadPlatform(); });
  $("setLinux").addEventListener("change", () => { setSetting("linux_mode", $("setLinux").value); renderAll(); });
  $("setVerify").addEventListener("change", () => { setSetting("verify", $("setVerify").checked); $("optVerify").checked = $("setVerify").checked; renderAll(); });
  $("setEject").addEventListener("change", () => setSetting("eject", $("setEject").checked));

  document.addEventListener("keydown", (e) => {
    if (e.key === "F5") { e.preventDefault(); refreshDevices(true); }
    if (e.ctrlKey && e.key.toLowerCase() === "l") { e.preventDefault(); $("btnLog").click(); }
  });

  document.querySelectorAll("dialog input[type=text]").forEach((el) =>
    el.addEventListener("keydown", (e) => { if (e.key === "Enter") e.preventDefault(); }));

  setInterval(() => { if (!S.busy && (!document.querySelector("dialog[open]") || $("dlgRepair").open || $("dlgMulti").open)) refreshDevices(false); }, 2000);
}

function askTerms(text) {
  return new Promise((resolve) => {
    const dlg = $("dlgTerms"), ok = $("termsOk"), yes = $("termsYes");
    $("termsText").textContent = text;
    dlg.addEventListener("cancel", (e) => e.preventDefault());
    ok.onchange = () => { yes.disabled = !ok.checked; };
    $("termsNo").onclick = () => S.api.close();
    yes.onclick = async () => { await S.api.accept_terms(); dlg.close(); resolve(); };
    dlg.showModal();
  });
}

async function init() {
  S.api = window.pywebview.api;
  S.plat = await S.api.get_platform();
  S.set = S.plat.settings || {}; LANG = S.plat.lang;
  applyI18n();
  $("optVerify").checked = S.set.verify !== false;
  $("optHdd").checked = !!S.set.show_hdd;
  renderSettings();
  log(`Flashy ${S.plat.version} · ${S.plat.developer} (${S.plat.author}) · ${S.plat.os_pretty}`);
  bind();
  window.addEventListener("resize", () => { renderMap(); scheduleFit(); });
  await refreshDevices(true);
  renderAll();
  if (S.plat.terms) askTerms(S.plat.terms);
  for (const ms of [400, 1200, 3000]) setTimeout(scheduleFit, ms);
}

if (window.pywebview?.api) init();
else window.addEventListener("pywebviewready", init, { once: true });
