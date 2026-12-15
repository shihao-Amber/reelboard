'use strict';

/* ------------------------------------------------------------------ */
/* small helpers                                                       */
/* ------------------------------------------------------------------ */

const $ = (selector, root = document) => root.querySelector(selector);
const $$ = (selector, root = document) => Array.from(root.querySelectorAll(selector));

const clamp = (value, min, max) => Math.min(max, Math.max(min, value));
const round3 = (value) => Math.round(value * 1000) / 1000;

const LS_KEY = 'reelboard.project.v1';
const COLLAPSED_CUES = 3;

function escapeHtml(value) {
  return String(value ?? '').replace(/[&<>"']/g, (character) => {
    switch (character) {
      case '&':
        return '&amp;';
      case '<':
        return '&lt;';
      case '>':
        return '&gt;';
      case '"':
        return '&quot;';
      default:
        return '&#39;';
    }
  });
}

function formatTime(seconds, tenths = false) {
  const value = Number(seconds);
  if (!Number.isFinite(value)) return '--:--';
  const sign = value < 0 ? '-' : '';
  const absolute = Math.abs(value);
  if (tenths) {
    const totalTenths = Math.round(absolute * 10);
    const hours = Math.floor(totalTenths / 36000);
    const minutes = Math.floor((totalTenths % 36000) / 600);
    const secondsPart = ((totalTenths % 600) / 10).toFixed(1).padStart(4, '0');
    if (hours > 0) return `${sign}${hours}:${String(minutes).padStart(2, '0')}:${secondsPart}`;
    return `${sign}${minutes}:${secondsPart}`;
  }
  const totalSeconds = Math.floor(absolute);
  const hours = Math.floor(totalSeconds / 3600);
  const minutes = Math.floor((totalSeconds % 3600) / 60);
  const secondsPart = String(totalSeconds % 60).padStart(2, '0');
  if (hours > 0) return `${sign}${hours}:${String(minutes).padStart(2, '0')}:${secondsPart}`;
  return `${sign}${minutes}:${secondsPart}`;
}

function formatRange(selection) {
  return `${formatTime(selection.in, true)} – ${formatTime(selection.out, true)}`;
}

function formatSize(bytes) {
  if (!Number.isFinite(bytes) || bytes <= 0) return '';
  const megabytes = bytes / (1024 * 1024);
  if (megabytes >= 1024) return `${(megabytes / 1024).toFixed(1)} GB`;
  if (megabytes >= 10) return `${Math.round(megabytes)} MB`;
  return `${megabytes.toFixed(1)} MB`;
}

function formatDate(epochSeconds) {
  const date = new Date(epochSeconds * 1000);
  if (Number.isNaN(date.getTime())) return '';
  const year = date.getFullYear();
  const month = String(date.getMonth() + 1).padStart(2, '0');
  const day = String(date.getDate()).padStart(2, '0');
  return `${year}/${month}/${day}`;
}

function formatFps(fps) {
  if (!Number.isFinite(fps) || fps <= 0) return '';
  if (Math.abs(fps - Math.round(fps)) < 0.01) return String(Math.round(fps));
  return fps.toFixed(2).replace(/0+$/, '').replace(/\.$/, '');
}

function encodedPath(relative) {
  return String(relative)
    .split('/')
    .map((part) => encodeURIComponent(part))
    .join('/');
}

const dataUrl = (relative) => `/data/${encodedPath(relative)}`;
const mediaUrl = (file) => `/media/${encodedPath(file)}`;

function safeFilename(name) {
  return (
    String(name || '')
      .replace(/[\\/:*?"<>|\u0000-\u001f]/g, '_')
      .replace(/\s+/g, ' ')
      .trim()
      .slice(0, 48) || 'reelboard-project'
  );
}

function debounce(callback, delay) {
  let timer = null;
  return (...args) => {
    clearTimeout(timer);
    timer = setTimeout(() => callback(...args), delay);
  };
}

/* ------------------------------------------------------------------ */
/* state                                                               */
/* ------------------------------------------------------------------ */

const state = {
  index: null,
  clips: [],
  clipById: new Map(),
  project: { version: 1, name: '我的粗剪', source: '', items: [], updatedAt: null },
  selections: new Map(),
  openTranscripts: new Set(),
  filters: { search: '', sort: 'date' },
  preview: {
    gen: 0,
    loadToken: 0,
    items: [],
    index: 0,
    busy: true,
    title: '',
  },
  saveTimer: null,
  dirty: false,
  saveChain: Promise.resolve(),
  toastTimer: null,
};

let toastSequence = 0;

/* ------------------------------------------------------------------ */
/* saving / project                                                    */
/* ------------------------------------------------------------------ */

function setSaveStatus(text, kind = 'idle') {
  const element = $('#saveStatus');
  if (!element) return;
  element.dataset.kind = kind;
  const label = element.querySelector('span');
  if (label) label.textContent = text;
  element.title = text;
}

function getSelection(clip) {
  let selection = state.selections.get(clip.id);
  if (!selection) {
    selection = { in: 0, out: clip.duration };
    state.selections.set(clip.id, selection);
  }
  return selection;
}

function serializeProject() {
  const input = $('#projectName');
  const name = (input && input.value.trim()) || state.project.name || '我的粗剪';
  return {
    version: 1,
    name,
    source: state.index?.source || state.project.source || '',
    updatedAt: new Date().toISOString(),
    items: state.project.items.map((item) => {
      const result = {
        clipId: item.clipId,
        file: item.file,
        name: item.name,
        in: item.in,
        out: item.out,
      };
      if (item.note) result.note = item.note;
      return result;
    }),
  };
}

function scheduleSave() {
  state.dirty = true;
  clearTimeout(state.saveTimer);
  state.saveTimer = setTimeout(() => {
    state.saveTimer = null;
    persistProject();
  }, 450);
}

function persistProject() {
  const payload = serializeProject();
  try {
    localStorage.setItem(LS_KEY, JSON.stringify(payload));
  } catch (error) {
    /* localStorage can be unavailable or full; the server file is primary. */
  }
  setSaveStatus('保存中…', 'saving');
  state.saveChain = state.saveChain.then(async () => {
    try {
      const response = await fetch('/api/project', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify(payload),
      });
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      state.dirty = false;
      setSaveStatus('已保存到项目文件', 'saved');
    } catch (error) {
      setSaveStatus('已保存到本地', 'local');
    }
  });
}

function sanitizeItems(raw) {
  const items = [];
  for (const entry of Array.isArray(raw) ? raw : []) {
    if (!entry || typeof entry !== 'object') continue;
    if (typeof entry.file !== 'string' || !entry.file) continue;
    let inPoint = Number(entry.in);
    let outPoint = Number(entry.out);
    if (!Number.isFinite(inPoint) || !Number.isFinite(outPoint) || outPoint <= inPoint) continue;

    let clipId = typeof entry.clipId === 'string' ? entry.clipId : '';
    let clip = clipId ? state.clipById.get(clipId) : null;
    if (!clip) clip = state.clips.find((candidate) => candidate.file === entry.file);
    if (clip) clipId = clip.id;
    else if (!clipId) clipId = `missing-${items.length}-${entry.file}`;
    if (clip) {
      inPoint = clamp(inPoint, 0, clip.duration);
      outPoint = clamp(outPoint, inPoint, clip.duration);
      if (outPoint - inPoint < 0.03) continue;
    } else {
      inPoint = Math.max(0, inPoint);
    }
    const item = {
      clipId,
      file: entry.file,
      name: typeof entry.name === 'string' && entry.name ? entry.name : entry.file,
      in: inPoint,
      out: outPoint,
    };
    if (typeof entry.note === 'string' && entry.note.trim()) item.note = entry.note;
    items.push(item);
  }
  return items;
}

async function loadProject() {
  let loaded = null;
  let fromLocal = false;
  try {
    const response = await fetch('/api/project', { cache: 'no-store' });
    if (response.ok) loaded = await response.json();
  } catch (error) {
    /* Not fatal: the UI still works offline with localStorage. */
  }
  if (!loaded) {
    try {
      const raw = localStorage.getItem(LS_KEY);
      if (raw) {
        loaded = JSON.parse(raw);
        fromLocal = true;
      }
    } catch (error) {
      loaded = null;
    }
  }
  if (loaded && typeof loaded === 'object' && Array.isArray(loaded.items)) {
    state.project = {
      version: 1,
      name: typeof loaded.name === 'string' && loaded.name.trim() ? loaded.name.trim() : '我的粗剪',
      source: typeof loaded.source === 'string' ? loaded.source : '',
      items: sanitizeItems(loaded.items),
      updatedAt: loaded.updatedAt || null,
    };
    $('#projectName').value = state.project.name;
    setSaveStatus(fromLocal ? '已从本地恢复' : '已加载项目', 'saved');
    if (fromLocal) scheduleSave();
    return true;
  }
  setSaveStatus('就绪', 'idle');
  return false;
}

/* ------------------------------------------------------------------ */
/* footage library                                                     */
/* ------------------------------------------------------------------ */

function normalizeClip(raw) {
  if (!raw || typeof raw !== 'object') return null;
  const duration = Number(raw.duration);
  if (!raw.id || !raw.file || !Number.isFinite(duration) || duration <= 0) return null;
  return {
    ...raw,
    duration,
    peaks: Array.isArray(raw.peaks) ? raw.peaks.filter((peak) => Number.isFinite(Number(peak))) : [],
    transcript: Array.isArray(raw.transcript)
      ? raw.transcript.filter(
          (segment) =>
            segment &&
            Number.isFinite(Number(segment.start)) &&
            Number.isFinite(Number(segment.end)) &&
            typeof segment.text === 'string',
        )
      : [],
  };
}

function downsamplePeaks(peaks, target) {
  if (!peaks || !peaks.length) return [];
  if (peaks.length <= target) return peaks;
  const result = [];
  const group = peaks.length / target;
  for (let index = 0; index < target; index += 1) {
    const start = Math.floor(index * group);
    const end = Math.max(start + 1, Math.floor((index + 1) * group));
    let maximum = 0;
    for (let cursor = start; cursor < end && cursor < peaks.length; cursor += 1) {
      maximum = Math.max(maximum, Number(peaks[cursor]) || 0);
    }
    result.push(maximum);
  }
  return result;
}

function waveformSvg(peaks) {
  const width = 1000;
  const height = 48;
  const step = width / peaks.length;
  const barWidth = Math.max(1, step * 0.62);
  let path = '';
  peaks.forEach((peak, index) => {
    const amplitude = clamp(Number(peak) || 0, 0.02, 1);
    const barHeight = Math.max(2, amplitude * (height - 4));
    const x = index * step;
    const y = (height - barHeight) / 2;
    path += `M${x.toFixed(2)} ${y.toFixed(2)}h${barWidth.toFixed(2)}v${barHeight.toFixed(2)}h${(-barWidth).toFixed(2)}z`;
  });
  return `<svg viewBox="0 0 ${width} ${height}" preserveAspectRatio="none" aria-hidden="true"><path d="${path}" fill="currentColor"/></svg>`;
}

function timeTicks(duration) {
  return [0, 0.25, 0.5, 0.75, 1]
    .map((ratio) => `<span>${formatTime(duration * ratio)}</span>`)
    .join('');
}

function transcriptHtml(clip) {
  const open = state.openTranscripts.has(clip.id);
  const segments = clip.transcript || [];
  const visible = open ? segments : segments.slice(0, COLLAPSED_CUES);
  const cues = visible
    .map(
      (segment, index) => `
        <button type="button" class="cue" data-action="cue" data-cue="${index}" title="预览这一段">
          <span class="cue-time">${formatTime(segment.start, true)}</span>
          <span class="cue-text">${escapeHtml(segment.text)}</span>
        </button>`,
    )
    .join('');
  const toggle =
    segments.length > COLLAPSED_CUES
      ? `<button type="button" class="link-btn" data-action="toggle-transcript">${
          open ? '收起' : `展开全部 ${segments.length} 条`
        }</button>`
      : '';
  return `<section class="transcript" aria-label="台词"><div class="transcript-body">${cues}</div>${toggle}</section>`;
}

function sortClips(clips) {
  const sorted = [...clips];
  const mode = state.filters.sort;
  if (mode === 'name') {
    sorted.sort((a, b) => a.name.localeCompare(b.name, 'zh-CN', { numeric: true, sensitivity: 'base' }));
  } else if (mode === 'duration') {
    sorted.sort((a, b) => b.duration - a.duration);
  } else {
    sorted.sort((a, b) => (b.mtime || 0) - (a.mtime || 0));
  }
  return sorted;
}

function clipCardHtml(clip) {
  const selection = getSelection(clip);
  const left = clamp(selection.in / clip.duration, 0, 1) * 100;
  const right = clamp(selection.out / clip.duration, 0, 1) * 100;
  const peaks = downsamplePeaks(clip.peaks, 96);
  const meta = [
    formatTime(clip.duration),
    clip.width && clip.height ? `${clip.width}×${clip.height}` : null,
    clip.fps ? `${formatFps(clip.fps)} fps` : null,
    formatSize(clip.size),
    formatDate(clip.mtime),
    clip.hasAudio === false ? '无音轨' : null,
  ]
    .filter(Boolean)
    .join(' · ');
  const filmstripUrl = clip.filmstrip ? dataUrl(clip.filmstrip) : null;
  const sheet = filmstripUrl
    ? `<a class="sheet-link" href="${escapeHtml(filmstripUrl)}" target="_blank" rel="noreferrer" title="在新标签页查看缩略图大图"><img src="${escapeHtml(
        filmstripUrl,
      )}" alt="" loading="lazy" decoding="async" draggable="false"></a>`
    : `<div class="strip-placeholder">无法生成缩略图</div>`;
  const wave = peaks.length
    ? `<div class="wave">${waveformSvg(peaks)}</div>`
    : `<div class="wave wave-empty" aria-hidden="true"></div>`;
  const hasTranscript = Array.isArray(clip.transcript) && clip.transcript.length > 0;

  return `
    <article class="clip-card" data-clip-id="${escapeHtml(clip.id)}">
      <div class="clip-top">
        <div class="clip-title-wrap">
          <h3 class="clip-title" title="${escapeHtml(clip.name)}">${escapeHtml(clip.name)}</h3>
          <p class="clip-meta">${escapeHtml(meta)}</p>
        </div>
      </div>
      ${sheet}
      <div class="scrub" title="拖动框选区间；单击预览该位置" role="group" aria-label="选区轨道">
        ${wave}
        <div class="selection" style="left:${left.toFixed(3)}%; width:${Math.max(0, right - left).toFixed(3)}%"></div>
      </div>
      <div class="strip-times">${timeTicks(clip.duration)}</div>
      <div class="clip-actions">
        <button type="button" class="btn small primary" data-action="add">+ 加入时间线</button>
        <button type="button" class="btn small ghost" data-action="preview">播放全片</button>
        <span class="range-readout"><em>选区</em><span data-role="range">${escapeHtml(formatRange(selection))}</span></span>
      </div>
      ${hasTranscript ? `<div class="transcript-slot">${transcriptHtml(clip)}</div>` : ''}
    </article>`;
}

function updateLibraryMeta(visibleCount) {
  const total = state.clips.reduce((sum, clip) => sum + clip.duration, 0);
  let text = `${state.clips.length} 条素材 · 总时长 ${formatTime(total)}`;
  if (visibleCount !== undefined && visibleCount !== state.clips.length) {
    text = `筛选到 ${visibleCount} / ${state.clips.length} 条素材`;
  }
  const meta = $('#libraryMeta');
  meta.textContent = text;
  meta.title = state.index?.source ? `素材目录：${state.index.source}` : '';
}

function paintScrub(overlay, readout, selection, duration) {
  const left = clamp(selection.in / duration, 0, 1) * 100;
  const right = clamp(selection.out / duration, 0, 1) * 100;
  if (overlay) {
    overlay.style.left = `${left.toFixed(3)}%`;
    overlay.style.width = `${Math.max(0, right - left).toFixed(3)}%`;
  }
  if (readout) readout.textContent = formatRange(selection);
}

function attachScrub(card, clip) {
  const scrub = card.querySelector('.scrub');
  if (!scrub) return;
  const overlay = scrub.querySelector('.selection');
  const readout = card.querySelector('[data-role="range"]');
  let drag = null;

  const timeAt = (clientX) => {
    const rect = scrub.getBoundingClientRect();
    const ratio = clamp((clientX - rect.left) / Math.max(1, rect.width), 0, 1);
    return ratio * clip.duration;
  };

  scrub.addEventListener('pointerdown', (event) => {
    if (event.button !== 0) return;
    event.preventDefault();
    scrub.setPointerCapture(event.pointerId);
    drag = {
      pointerId: event.pointerId,
      startX: event.clientX,
      startT: timeAt(event.clientX),
      moved: false,
    };
  });

  scrub.addEventListener('pointermove', (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    if (!drag.moved && Math.abs(event.clientX - drag.startX) > 4) drag.moved = true;
    if (!drag.moved) return;
    const current = timeAt(event.clientX);
    let start = Math.min(drag.startT, current);
    let end = Math.max(drag.startT, current);
    const minimumSpan = Math.min(0.1, clip.duration);
    if (end - start < minimumSpan) end = Math.min(clip.duration, start + minimumSpan);
    const selection = { in: round3(start), out: round3(end) };
    state.selections.set(clip.id, selection);
    paintScrub(overlay, readout, selection, clip.duration);
  });

  const finish = (event) => {
    if (!drag || event.pointerId !== drag.pointerId) return;
    const wasMoved = drag.moved;
    const startTime = drag.startT;
    drag = null;
    try {
      scrub.releasePointerCapture(event.pointerId);
    } catch (error) {
      /* ignore */
    }
    if (!wasMoved) {
      previewFromSpot(clip, startTime);
    }
  };

  scrub.addEventListener('pointerup', finish);
  scrub.addEventListener('pointercancel', () => {
    drag = null;
  });
}

function renderClips() {
  const list = $('#clipList');
  const empty = $('#emptyState');
  if (!state.clips.length) {
    list.hidden = true;
    empty.hidden = false;
    return;
  }
  list.hidden = false;
  empty.hidden = true;

  const query = state.filters.search.trim().toLowerCase();
  let clips = state.clips.filter((clip) => {
    if (!query) return true;
    if (clip.name.toLowerCase().includes(query)) return true;
    return (clip.transcript || []).some((segment) => String(segment.text || '').toLowerCase().includes(query));
  });
  clips = sortClips(clips);

  if (!clips.length) {
    list.innerHTML = '<div class="list-empty">没有匹配的素材，换个关键词试试。</div>';
    updateLibraryMeta(0);
    return;
  }

  list.innerHTML = clips.map(clipCardHtml).join('');
  for (const card of $$('.clip-card', list)) {
    const clip = state.clipById.get(card.dataset.clipId);
    if (clip) attachScrub(card, clip);
  }
  updateLibraryMeta(clips.length);
}

function toggleTranscript(card, clip) {
  if (state.openTranscripts.has(clip.id)) state.openTranscripts.delete(clip.id);
  else state.openTranscripts.add(clip.id);
  const slot = card.querySelector('.transcript-slot');
  if (slot) slot.innerHTML = transcriptHtml(clip);
}

/* ------------------------------------------------------------------ */
/* preview player                                                      */
/* ------------------------------------------------------------------ */

const videoEl = $('#video');

function waitForVideoReady(video) {
  return new Promise((resolve, reject) => {
    let settled = false;
    const cleanup = () => {
      video.removeEventListener('loadedmetadata', onLoaded);
      video.removeEventListener('error', onError);
    };
    const onLoaded = () => {
      if (settled) return;
      settled = true;
      cleanup();
      resolve();
    };
    const onError = () => {
      if (settled) return;
      settled = true;
      cleanup();
      reject(new Error('video-error'));
    };
    video.addEventListener('loadedmetadata', onLoaded);
    video.addEventListener('error', onError);
  });
}

function updatePlayerMeta(item) {
  const preview = state.preview;
  $('#playerTitle').textContent = preview.title || '预览';
  const fraction = preview.items.length > 1 ? `${preview.index + 1}/${preview.items.length} · ` : '';
  const name = item.name ? `${item.name} · ` : '';
  const range = `${formatTime(item.in, true)} – ${formatTime(item.out, true)}`;
  $('#playerInfo').textContent = `${fraction}${name}${range}${item.note ? ` · ${item.note}` : ''}`;
}

async function playCurrent(gen) {
  const preview = state.preview;
  preview.busy = true;
  if (gen !== preview.gen) return;
  const item = preview.items[preview.index];
  if (!item) return;
  updatePlayerMeta(item);
  const token = ++preview.loadToken;

  videoEl.pause();
  videoEl.src = mediaUrl(item.file);
  videoEl.load();

  try {
    await waitForVideoReady(videoEl);
  } catch (error) {
    if (token === preview.loadToken && gen === preview.gen) {
      $('#playerInfo').textContent = '无法播放这个格式';
      showToast('浏览器无法播放这个素材格式，缩略图和波形仍然可用', 'error');
    }
    return;
  }
  if (token !== preview.loadToken || gen !== preview.gen) return;

  try {
    videoEl.currentTime = item.in;
  } catch (error) {
    /* ignore */
  }
  try {
    await videoEl.play();
    if (token === preview.loadToken && gen === preview.gen) preview.busy = false;
  } catch (error) {
    if (token === preview.loadToken && gen === preview.gen) {
      preview.busy = false;
      if (error && error.name === 'NotAllowedError') {
        showToast('浏览器阻止了自动播放，点一下播放器里的播放键继续', 'info');
        $('#playerInfo').textContent = '点播放键继续';
      }
    }
  }
}

async function startPreview(items, title) {
  if (!items || !items.length) return;
  const preview = state.preview;
  preview.gen += 1;
  preview.loadToken += 1;
  preview.items = items;
  preview.index = 0;
  preview.title = title || '预览';
  preview.busy = true;
  $('#player').hidden = false;
  await playCurrent(preview.gen);
}

function advancePreview() {
  const preview = state.preview;
  if (preview.busy) return;
  if (preview.index + 1 < preview.items.length) {
    preview.index += 1;
    playCurrent(preview.gen);
  } else {
    preview.busy = true;
    videoEl.pause();
    $('#playerInfo').textContent = preview.items.length > 1 ? '时间线预览完成' : '预览完成';
  }
}

function closePreview() {
  const preview = state.preview;
  preview.gen += 1;
  preview.loadToken += 1;
  preview.items = [];
  preview.index = 0;
  preview.busy = true;
  videoEl.pause();
  videoEl.removeAttribute('src');
  videoEl.load();
  $('#player').hidden = true;
}

function previewClip(clip, start = 0, end = clip.duration) {
  const inPoint = clamp(start, 0, clip.duration);
  const outPoint = clamp(end, inPoint, clip.duration);
  if (outPoint - inPoint < 0.03) return;
  startPreview([{ file: clip.file, name: clip.name, in: inPoint, out: outPoint }], clip.name);
}

function previewFromSpot(clip, time) {
  let start = clamp(time, 0, clip.duration);
  let end = Math.min(clip.duration, start + 4);
  if (end - start < 0.4) {
    start = Math.max(0, clip.duration - 4);
    end = clip.duration;
  }
  previewClip(clip, start, end);
}

function sequenceItemFor(clip, item) {
  const start = clamp(Number(item.in) || 0, 0, clip.duration);
  const end = clamp(Number(item.out) || clip.duration, start, clip.duration);
  if (end - start < 0.03) return null;
  return {
    file: clip.file,
    name: clip.name,
    in: start,
    out: end,
    note: typeof item.note === 'string' ? item.note : '',
  };
}

function previewTimeline() {
  const segments = [];
  let skipped = 0;
  for (const item of state.project.items) {
    const clip = state.clipById.get(item.clipId) || state.clips.find((candidate) => candidate.file === item.file);
    if (!clip) {
      skipped += 1;
      continue;
    }
    const segment = sequenceItemFor(clip, item);
    if (!segment) {
      skipped += 1;
      continue;
    }
    segments.push(segment);
  }
  if (!segments.length) {
    showToast('时间线里没有可播放的片段，请检查素材是否还在', 'error');
    return;
  }
  if (skipped > 0) showToast(`已跳过 ${skipped} 段找不到素材的片段`, 'info');
  startPreview(segments, '时间线预览');
}

function previewTimelineItem(index) {
  const item = state.project.items[index];
  if (!item) return;
  const clip = state.clipById.get(item.clipId) || state.clips.find((candidate) => candidate.file === item.file);
  if (!clip) {
    showToast('这个片段对应的素材不在当前索引中', 'error');
    return;
  }
  const segment = sequenceItemFor(clip, item);
  if (!segment) {
    showToast('这个片段太短，无法预览', 'error');
    return;
  }
  startPreview([segment], clip.name);
}

/* ------------------------------------------------------------------ */
/* timeline                                                            */
/* ------------------------------------------------------------------ */

function renderTimeline() {
  const items = state.project.items;
  const list = $('#timelineList');
  const total = items.reduce((sum, item) => sum + Math.max(0, Number(item.out) - Number(item.in)), 0);

  $('#timelineCount').textContent = String(items.length);
  $('#timelineTotal').textContent = formatTime(total, true);
  $('#timelineEmpty').hidden = items.length > 0;
  list.hidden = items.length === 0;
  $('#clearBtn').disabled = items.length === 0;
  $('#playAllBtn').disabled = items.length === 0;
  $('#timelineMeta').textContent = items.length ? '顺序就是成片顺序 · 可拖动排序' : '顺序就是成片顺序';

  list.innerHTML = items
    .map((item, index) => {
      const clip =
        state.clipById.get(item.clipId) || state.clips.find((candidate) => candidate.file === item.file);
      const missing = !clip;
      const start = Number(item.in) || 0;
      const end = Number(item.out) || 0;
      const duration = Math.max(0, end - start);
      const range = `${formatTime(start, true)} – ${formatTime(end, true)}`;
      const detail = missing
        ? `素材不在当前索引中 · ${range}`
        : `${range} · ${duration.toFixed(1)}s`;
      return `
        <div class="tl-item${missing ? ' missing' : ''}" data-index="${index}" draggable="true">
          <span class="tl-index">${String(index + 1).padStart(2, '0')}</span>
          <div class="tl-info">
            <div class="tl-name" title="${escapeHtml(item.name || item.file)}">${escapeHtml(item.name || item.file)}</div>
            <div class="tl-meta">${escapeHtml(detail)}</div>
          </div>
          <div class="tl-actions">
            <button type="button" class="icon-btn" data-action="play-item" data-index="${index}" title="预览这一段" ${missing ? 'disabled' : ''}>▶</button>
            <button type="button" class="icon-btn" data-action="move-up" data-index="${index}" title="上移" ${index === 0 ? 'disabled' : ''}>↑</button>
            <button type="button" class="icon-btn" data-action="move-down" data-index="${index}" title="下移" ${index === items.length - 1 ? 'disabled' : ''}>↓</button>
            <button type="button" class="icon-btn danger" data-action="remove-item" data-index="${index}" title="移除">×</button>
          </div>
        </div>`;
    })
    .join('');
}

function addSelectionToTimeline(clip) {
  const selection = getSelection(clip);
  const start = clamp(selection.in, 0, clip.duration);
  const end = clamp(selection.out, start, clip.duration);
  if (end - start < 0.05) {
    showToast('选区太短，把它拖长一点再添加', 'error');
    return;
  }
  state.project.items.push({
    clipId: clip.id,
    file: clip.file,
    name: clip.name,
    in: round3(start),
    out: round3(end),
  });
  renderTimeline();
  scheduleSave();
  const list = $('#timelineList');
  list.scrollTop = list.scrollHeight;
  const last = list.querySelector('.tl-item:last-child');
  if (last) {
    last.classList.add('flash');
    setTimeout(() => last.classList.remove('flash'), 800);
  }
  showToast(`已加入时间线：${clip.name} · ${(end - start).toFixed(1)} 秒`, 'success');
}

/* ------------------------------------------------------------------ */
/* events                                                              */
/* ------------------------------------------------------------------ */

function bindTimelineDragAndDrop() {
  const list = $('#timelineList');
  let dragIndex = null;

  list.addEventListener('dragstart', (event) => {
    const row = event.target instanceof Element ? event.target.closest('.tl-item') : null;
    if (!row) return;
    dragIndex = Number(row.dataset.index);
    if (event.dataTransfer) {
      event.dataTransfer.effectAllowed = 'move';
      try {
        event.dataTransfer.setData('text/plain', String(dragIndex));
      } catch (error) {
        /* ignore */
      }
    }
    row.classList.add('dragging');
  });

  list.addEventListener('dragend', () => {
    dragIndex = null;
    for (const row of $$('.tl-item', list)) row.classList.remove('dragging', 'drag-over');
  });

  list.addEventListener('dragover', (event) => {
    if (dragIndex === null) return;
    const row = event.target instanceof Element ? event.target.closest('.tl-item') : null;
    if (!row) return;
    event.preventDefault();
    if (event.dataTransfer) event.dataTransfer.dropEffect = 'move';
    for (const other of $$('.tl-item', list)) {
      other.classList.toggle('drag-over', other === row && Number(other.dataset.index) !== dragIndex);
    }
  });

  list.addEventListener('drop', (event) => {
    if (dragIndex === null) return;
    const row = event.target instanceof Element ? event.target.closest('.tl-item') : null;
    if (!row) return;
    event.preventDefault();
    const targetIndex = Number(row.dataset.index);
    if (Number.isInteger(targetIndex) && targetIndex !== dragIndex) {
      const items = state.project.items;
      const [moved] = items.splice(dragIndex, 1);
      if (moved) items.splice(targetIndex, 0, moved);
      renderTimeline();
      scheduleSave();
    }
    dragIndex = null;
  });
}

function bindEvents() {
  $('#search').addEventListener(
    'input',
    debounce(() => {
      state.filters.search = $('#search').value;
      renderClips();
    }, 120),
  );

  $('#sort').addEventListener('change', () => {
    state.filters.sort = $('#sort').value;
    renderClips();
  });

  $('#clipList').addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target.closest('[data-action]') : null;
    if (!target) return;
    const card = target.closest('.clip-card');
    if (!card) return;
    const clip = state.clipById.get(card.dataset.clipId);
    if (!clip) return;
    const action = target.dataset.action;
    if (action === 'add') {
      addSelectionToTimeline(clip);
    } else if (action === 'preview') {
      previewClip(clip, 0, clip.duration);
    } else if (action === 'cue') {
      const cueIndex = Number(target.dataset.cue);
      const segment = clip.transcript?.[cueIndex];
      if (segment) previewClip(clip, Number(segment.start), Number(segment.end));
    } else if (action === 'toggle-transcript') {
      toggleTranscript(card, clip);
    }
  });

  $('#timelineList').addEventListener('click', (event) => {
    const target = event.target instanceof Element ? event.target.closest('[data-action]') : null;
    if (!target) return;
    const index = Number(target.dataset.index);
    const items = state.project.items;
    if (!Number.isInteger(index) || index < 0 || index >= items.length) return;
    const action = target.dataset.action;
    if (action === 'play-item') {
      previewTimelineItem(index);
    } else if (action === 'move-up' && index > 0) {
      [items[index - 1], items[index]] = [items[index], items[index - 1]];
      renderTimeline();
      scheduleSave();
    } else if (action === 'move-down' && index < items.length - 1) {
      [items[index + 1], items[index]] = [items[index], items[index + 1]];
      renderTimeline();
      scheduleSave();
    } else if (action === 'remove-item') {
      const [removed] = items.splice(index, 1);
      renderTimeline();
      scheduleSave();
      if (removed) showToast('已从时间线移除', 'info');
    }
  });

  $('#playAllBtn').addEventListener('click', previewTimeline);

  $('#clearBtn').addEventListener('click', () => {
    if (!state.project.items.length) return;
    if (!window.confirm('清空时间线？这个操作会立即保存。')) return;
    state.project.items = [];
    renderTimeline();
    scheduleSave();
    showToast('时间线已清空', 'success');
  });

  $('#projectName').addEventListener('input', (event) => {
    state.project.name = event.target.value;
    scheduleSave();
  });
  $('#projectName').addEventListener('blur', (event) => {
    if (!event.target.value.trim()) {
      event.target.value = '我的粗剪';
      state.project.name = '我的粗剪';
      scheduleSave();
    }
  });

  $('#importBtn').addEventListener('click', () => $('#fileInput').click());
  $('#fileInput').addEventListener('change', async (event) => {
    const input = event.currentTarget;
    const file = input.files && input.files[0];
    if (!file) return;
    try {
      if (state.project.items.length && !window.confirm('导入项目会替换当前时间线，继续吗？')) {
        return;
      }
      const parsed = JSON.parse(await file.text());
      const source =
        parsed && parsed.project && Array.isArray(parsed.project.items) ? parsed.project : parsed;
      if (!source || !Array.isArray(source.items)) throw new Error('文件里缺少 items 数组');
      const items = sanitizeItems(source.items);
      state.project = {
        version: 1,
        name:
          typeof source.name === 'string' && source.name.trim() ? source.name.trim() : '导入的项目',
        source: typeof source.source === 'string' ? source.source : '',
        items,
        updatedAt: source.updatedAt || null,
      };
      $('#projectName').value = state.project.name;
      renderTimeline();
      scheduleSave();
      showToast(`已导入 ${items.length} 个片段`, 'success');
    } catch (error) {
      showToast(`导入失败：${error.message}`, 'error');
    } finally {
      input.value = '';
    }
  });

  $('#exportBtn').addEventListener('click', () => {
    const payload = serializeProject();
    const blob = new Blob([JSON.stringify(payload, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const anchor = document.createElement('a');
    anchor.href = url;
    anchor.download = `${safeFilename(payload.name)}.reelboard.json`;
    document.body.appendChild(anchor);
    anchor.click();
    anchor.remove();
    setTimeout(() => URL.revokeObjectURL(url), 1500);
    showToast('已导出 EDL JSON', 'success');
  });

  $('#playerClose').addEventListener('click', closePreview);
  document.addEventListener('keydown', (event) => {
    if (event.key === 'Escape' && !$('#player').hidden) closePreview();
  });

  videoEl.addEventListener('timeupdate', () => {
    const preview = state.preview;
    if (!preview.items.length || preview.busy) return;
    const item = preview.items[preview.index];
    if (!item) return;
    if (Number.isFinite(item.out) && videoEl.currentTime >= item.out - 0.035) {
      advancePreview();
    }
  });

  videoEl.addEventListener('ended', () => {
    const preview = state.preview;
    if (!preview.items.length || preview.busy) return;
    if (preview.index < preview.items.length - 1) advancePreview();
    else {
      preview.busy = true;
      $('#playerInfo').textContent = preview.items.length > 1 ? '时间线预览完成' : '预览完成';
    }
  });

  window.addEventListener('beforeunload', () => {
    if (!state.dirty) return;
    try {
      const blob = new Blob([JSON.stringify(serializeProject())], { type: 'application/json' });
      navigator.sendBeacon('/api/project', blob);
    } catch (error) {
      /* ignore */
    }
  });

  document.addEventListener('visibilitychange', () => {
    if (document.hidden && state.dirty) {
      clearTimeout(state.saveTimer);
      state.saveTimer = null;
      persistProject();
    }
  });

  bindTimelineDragAndDrop();
}

function showToast(text, kind = 'info') {
  const element = $('#toast');
  if (!element) return;
  const current = ++toastSequence;
  element.textContent = String(text);
  element.dataset.kind = kind;
  element.hidden = false;
  element.classList.remove('show');
  // Force a reflow so the entrance transition restarts for back-to-back toasts.
  void element.offsetWidth;
  element.classList.add('show');
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => {
    element.classList.remove('show');
    setTimeout(() => {
      if (current === toastSequence) element.hidden = true;
    }, 220);
  }, 2600);
}

function showLibraryError(error) {
  const list = $('#clipList');
  list.hidden = true;
  $('#emptyState').hidden = false;
  $('#libraryMeta').textContent = '尚未扫描素材';
  const reason = $('#emptyReason');
  if (reason) {
    reason.textContent =
      error && error.message && error.message !== 'Failed to fetch'
        ? `还没有可用的素材索引（${error.message}）。请先扫描素材，然后刷新本页。`
        : '先扫描一个存放视频的文件夹，然后刷新本页。';
  }
  setSaveStatus('等待素材', 'idle');
}

/* ------------------------------------------------------------------ */
/* boot                                                                */
/* ------------------------------------------------------------------ */

async function init() {
  bindEvents();
  setSaveStatus('读取中…', 'loading');

  let index;
  try {
    const response = await fetch('/data/index.json', { cache: 'no-store' });
    if (!response.ok) throw new Error('尚未扫描素材');
    index = await response.json();
  } catch (error) {
    showLibraryError(error);
    $('#timelineTotal').textContent = '0:00.0';
    return;
  }

  const clips = (Array.isArray(index.clips) ? index.clips : [])
    .map(normalizeClip)
    .filter(Boolean);
  if (!clips.length) {
    showLibraryError(new Error('索引里没有素材'));
    return;
  }

  state.index = index;
  state.clips = clips;
  state.clipById = new Map(clips.map((clip) => [clip.id, clip]));
  for (const clip of clips) {
    state.selections.set(clip.id, { in: 0, out: clip.duration });
  }

  await loadProject();
  renderClips();
  renderTimeline();
}

init();
