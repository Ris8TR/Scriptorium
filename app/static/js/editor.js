// Editor and Result tabs: lines, audio generation, merge, exports.

// --- Editor Tab ---
let isPlayingSequence = false;
let isRenderingAll = false;
let cachedChunks = []; // Cache to track changes
// Only one refresh loop at a time: every call to loadChunks() during
// generation used to start a new endless chain of setTimeout calls, and
// after an hour hundreds of chains flooded the server (slowing down and
// then blocking audio generation).
let chunkPollTimer = null;
let chunksLoadInFlight = null;
const CHUNK_POLL_MS = 4000;
function scheduleChunkPoll() {
    if (chunkPollTimer) return;
    chunkPollTimer = setTimeout(() => {
        chunkPollTimer = null;
        loadChunks(false);
    }, CHUNK_POLL_MS);
}

function buildSpeakerSelect(chunk) {
    const current = (chunk.speaker || '').trim();
    const names = Array.isArray(window._voicesNames) ? window._voicesNames : [];
    const normalized = [...new Set(names.map(n => (n || '').trim()).filter(Boolean))].sort((a, b) => a.localeCompare(b));
    const options = normalized.map(name => `<option value="${escapeHtml(name)}" ${name === current ? 'selected' : ''}>${escapeHtml(name)}</option>`).join('');
    const unknownOption = current && !normalized.includes(current)
        ? `<option value="${escapeHtml(current)}" selected>${escapeHtml(current)} ${t('(custom)')}</option>`
        : '';

    return `<select class="form-select form-select-sm" data-no-i18n onchange="updateChunk(${chunk.id}, 'speaker', this.value)">${unknownOption}${options}</select>`;
}

// --- Chapters of the audio (Editor tab and M4B) ---
// list: chapters of the book from the server; current: the one shown in
// the table (null = all).
const audioChapters = { list: [], current: null };

async function loadAudioChapters() {
    try {
        audioChapters.list = (await API.get('/api/audio_chapters')).chapters || [];
    } catch (e) {
        console.error('Could not load the chapters', e);
        audioChapters.list = [];
    }
    if (!audioChapters.list.some(c => c.index === audioChapters.current)) audioChapters.current = null;
    renderAudioChapters();
    renderM4bChaptersInfo();
}

function renderAudioChapters() {
    const list = audioChapters.list;
    document.getElementById('editor-chapters').style.display = list.length ? '' : 'none';
    const nav = document.getElementById('chapter-nav');
    nav.classList.toggle('d-none', !list.length);
    nav.classList.toggle('d-flex', list.length > 0);
    document.getElementById('editor-chapter-filter').innerHTML =
        `<option value="">${escapeHtml(t('All chapters'))}</option>` + list.map(c =>
            `<option value="${c.index}" data-no-i18n ${c.index === audioChapters.current ? 'selected' : ''}>${escapeHtml(c.title)}</option>`).join('');
    document.getElementById('editor-chapters-list').innerHTML = list.map(c => `
        <div class="d-flex align-items-center gap-2 py-1 border-bottom" data-chapter="${c.index}">
            <button type="button" class="btn btn-sm btn-outline-primary" onclick="showChapter(${c.index})" title="Show only this chapter"><i class="fas fa-eye"></i></button>
            <input type="text" class="form-control form-control-sm flex-grow-1" value="${escapeHtml(c.title)}" maxlength="200" onchange="renameChapter(${c.index}, this)" title="Chapter title in the M4B file">
            <small class="text-muted text-nowrap text-end" style="width:70px;">${escapeHtml(formatNarration(c.chars / 900))}</small>
            <div class="progress flex-shrink-0" style="width:130px; height:18px;"><div class="progress-bar" role="progressbar"></div></div>
        </div>`).join('');
    updateChapterProgress();
    updateRenderButtons();
}

// Recount the audio of every chapter from the chunks (called at every refresh)
function updateChapterProgress(chunks) {
    if (chunks) {
        const byIndex = new Map(audioChapters.list.map(c => [c.index, c]));
        audioChapters.list.forEach(c => { c.total = c.done = c.error = 0; });
        chunks.forEach(k => {
            const c = byIndex.get(k.chapter);
            if (!c || !(k.text || '').trim()) return;
            c.total++;
            if (k.status === 'done') c.done++;
            else if (k.status === 'error') c.error++;
        });
    }
    audioChapters.list.forEach(c => {
        const bar = document.querySelector(`#editor-chapters-list [data-chapter="${c.index}"] .progress-bar`);
        if (!bar) return;
        const full = c.done === c.total;
        bar.className = `progress-bar ${c.error ? 'bg-danger' : full ? 'bg-success' : 'bg-warning text-dark'}`;
        bar.style.width = `${c.total ? Math.max(c.done / c.total * 100, 25) : 100}%`;
        bar.textContent = `${c.done}/${c.total}`;
    });
    const complete = audioChapters.list.filter(c => c.done === c.total).length;
    document.getElementById('editor-chapters-summary').textContent =
        t('{done} of {total} chapters with complete audio', { done: complete, total: audioChapters.list.length });
}

function updateRenderButtons() {
    const one = audioChapters.current !== null;
    document.querySelector('#btn-batch-fast span').textContent = t(one ? 'Generate chapter' : 'Generate missing');
    document.querySelector('#btn-regen-all span').textContent = t(one ? 'Regenerate chapter' : 'Regenerate all');
    document.getElementById('regen-all-caption').textContent =
        t(one ? 'Regenerate the lines of this chapter from scratch' : 'Regenerate everything from scratch');
}

window.showChapter = (index) => {
    audioChapters.current = index;
    chunkPage.current = 0;
    document.getElementById('editor-chapter-filter').value = index === null ? '' : String(index);
    updateRenderButtons();
    if (isPlayingSequence) stopSequence();
    loadChunks(true);
};

window.renameChapter = async (index, input) => {
    const chapter = audioChapters.list.find(c => c.index === index);
    const title = input.value.trim();
    if (!title) { input.value = chapter.title; return; }
    try {
        await API.post(`/api/audio_chapters/${index}`, { title });
        chapter.title = title;
        const option = document.querySelector(`#editor-chapter-filter option[value="${index}"]`);
        if (option) option.textContent = title;
        const heading = document.querySelector(`#chunks-table-body .chunk-chapter-row[data-chapter="${index}"] strong`);
        if (heading) heading.textContent = title;
        showToast('Chapter title saved', 'success');
    } catch (e) {
        input.value = chapter.title;
        showToast('Could not save the title: ' + e.message, 'error');
    }
};

// Chapter being read in the table: the one of the first line below the bar.
// After a jump it is the chapter jumped to, even when the page is too short to
// bring it to the top.
let chapterJump = null;
function chapterInView() {
    if (chapterJump && Math.abs(window.scrollY - chapterJump.scrollY) < 3) return chapterJump.chapter;
    const top = document.getElementById('editor-nav').getBoundingClientRect().bottom;
    const row = [...document.querySelectorAll('#chunks-table-body tr[data-id]')]
        .find(r => r.getBoundingClientRect().bottom > top + 1);
    return row ? cachedChunks[row.dataset.id].chapter : null;
}

// Previous / next chapter: the next one shown when the table shows one chapter,
// a jump to its first line when it shows the whole book
window.goToChapter = (step) => {
    const list = audioChapters.list;
    const here = audioChapters.current !== null ? audioChapters.current : chapterInView();
    const position = list.findIndex(c => c.index === here);
    const chapter = list[position < 0 ? 0 : position + step];
    if (!chapter) return;
    if (audioChapters.current !== null) {
        showChapter(chapter.index);
        return;
    }
    const first = cachedChunks.find(c => c.chapter === chapter.index);
    if (!first) return;
    if (isPlayingSequence) stopSequence();
    showChunk(first.id);
    const heading = document.querySelector(`#chunks-table-body .chunk-chapter-row[data-chapter="${chapter.index}"]`);
    (heading || chunkRow(first.id)).scrollIntoView({ block: 'start', behavior: 'instant' });
    chapterJump = { chapter: chapter.index, scrollY: window.scrollY };
};

// The lines shown in the table: the whole book or the chosen chapter
function chunksInView(chunks) {
    return audioChapters.current === null ? chunks : chunks.filter(c => c.chapter === audioChapters.current);
}

function renderM4bChaptersInfo() {
    const list = audioChapters.list;
    const el = document.getElementById('m4b-chapters-info');
    if (!list.length) {
        el.textContent = t('The chapters of this book are not known (they come from EPUB and PDF files): they are looked for in the text, from headings such as "Chapter 1".');
        return;
    }
    const missing = list.filter(c => c.done < c.total).length;
    el.innerHTML = '<i class="fas fa-bookmark me-1"></i>' + escapeHtml(t('The M4B will be divided into the {n} chapters of the book. You can change their titles in the Editor tab.', { n: list.length }))
        + (missing ? `<div class="text-warning-emphasis"><i class="fas fa-exclamation-triangle me-1"></i>${escapeHtml(t('Chapters with lines still without audio: {n}. Those lines will be missing from the M4B.', { n: missing }))}</div>` : '');
}

// --- Pages of the table ---
// A book has thousands of lines: drawing them all took many seconds after every
// insert or delete. The table shows one page; everything else (generation,
// progress, playing in sequence) works on cachedChunks, the whole book.
// drawn: chapter, page and lines the table was last drawn for.
const CHUNKS_PER_PAGE = 100;
const chunkPage = { current: 0, drawn: null };

function chunksOnPage(visible) {
    const from = chunkPage.current * CHUNKS_PER_PAGE;
    return visible.slice(from, from + CHUNKS_PER_PAGE);
}

function chunkViewKey(chunks) {
    return `${audioChapters.current}|${chunkPage.current}|${chunks.length}`;
}

function renderChunkPagers(total) {
    const pages = Math.ceil(total / CHUNKS_PER_PAGE);
    const page = chunkPage.current;
    const label = (i) => t('Lines {from}–{to} of {total}', {
        from: i * CHUNKS_PER_PAGE + 1, to: Math.min((i + 1) * CHUNKS_PER_PAGE, total), total });
    const options = Array.from({ length: pages }, (_, i) =>
        `<option value="${i}" ${i === page ? 'selected' : ''}>${escapeHtml(label(i))}</option>`).join('');
    document.querySelectorAll('.chunk-pager').forEach(el => {
        el.classList.toggle('d-none', pages < 2);
        el.classList.toggle('d-flex', pages >= 2);
        el.innerHTML = `
            <button type="button" class="btn btn-sm btn-outline-secondary" onclick="turnChunkPage(${page - 1})" ${page === 0 ? 'disabled' : ''} title="Previous lines"><i class="fas fa-chevron-left"></i></button>
            <select class="form-select form-select-sm" style="width:auto;" data-no-i18n onchange="turnChunkPage(parseInt(this.value, 10))">${options}</select>
            <button type="button" class="btn btn-sm btn-outline-secondary" onclick="turnChunkPage(${page + 1})" ${page >= pages - 1 ? 'disabled' : ''} title="Next lines"><i class="fas fa-chevron-right"></i></button>`;
    });
}

// Row with the title of a chapter, above its first line and at the top of the page
function chapterRowHtml(chapter, continued) {
    const only = audioChapters.current === null
        ? `<button type="button" class="btn btn-sm btn-outline-secondary ms-auto" onclick="showChapter(${chapter.index})" title="Show only this chapter"><i class="fas fa-eye"></i></button>`
        : '';
    return `
        <tr class="chunk-chapter-row" data-chapter="${chapter.index}"><td colspan="6">
            <div class="d-flex align-items-center gap-2"><i class="fas fa-bookmark"></i><strong data-no-i18n>${escapeHtml(chapter.title)}</strong>
                ${continued ? `<small class="text-muted">${escapeHtml(t('(continued)'))}</small>` : ''}${only}</div>
        </td></tr>`;
}

function chunkPageHtml(visible) {
    const chapters = new Map(audioChapters.list.map(c => [c.index, c]));
    const before = visible[chunkPage.current * CHUNKS_PER_PAGE - 1];
    let current = null;
    return chunksOnPage(visible).map(chunk => {
        const chapter = chapters.get(chunk.chapter);
        let heading = '';
        if (chapter && chapter !== current) {
            heading = chapterRowHtml(chapter, current === null && !!before && before.chapter === chunk.chapter);
            current = chapter;
        }
        return heading + chunkRowHtml(chunk);
    }).join('');
}

// Draw the current page from cachedChunks, without asking the server
function drawChunkPage() {
    const tbody = document.getElementById('chunks-table-body');
    const visible = chunksInView(cachedChunks);
    const last = Math.max(0, Math.ceil(visible.length / CHUNKS_PER_PAGE) - 1);
    chunkPage.current = Math.min(Math.max(chunkPage.current, 0), last);
    tbody.querySelectorAll('audio').forEach(a => a.pause()); // a removed player would go on playing
    tbody.innerHTML = chunkPageHtml(visible);
    chapterJump = null;
    chunkPage.drawn = chunkViewKey(cachedChunks);
    renderChunkPagers(visible.length);
}

window.turnChunkPage = (page) => {
    if (isPlayingSequence) stopSequence();
    chunkPage.current = page;
    drawChunkPage();
    document.querySelector('#chunks-table-body tr').scrollIntoView({ block: 'start', behavior: 'instant' });
};

// Turn to the page of a line, if it is not the one shown
function showChunk(id) {
    const position = chunksInView(cachedChunks).findIndex(c => c.id === id);
    if (position < 0) return;
    const page = Math.floor(position / CHUNKS_PER_PAGE);
    if (page === chunkPage.current) return;
    chunkPage.current = page;
    drawChunkPage();
}

function chunkRow(id) {
    return document.querySelector(`#chunks-table-body tr[data-id="${id}"]`);
}

// Show the lines as being generated, before the server says so
function markGenerating(ids, highlight) {
    const wanted = new Set(ids);
    cachedChunks.forEach(c => { if (wanted.has(c.id)) c.status = 'generating'; });
    chunksOnPage(chunksInView(cachedChunks)).forEach(c => {
        if (!wanted.has(c.id)) return;
        updateChunkRow(c);
        if (highlight) chunkRow(c.id)?.classList.add('table-info');
    });
}

// Check if any audio is currently playing
function isAudioPlaying() {
    const audios = document.querySelectorAll('audio');
    for (const audio of audios) {
        if (!audio.paused && !audio.ended) return true;
    }
    return false;
}

// Update only changed rows instead of full redraw
function updateChunkRow(chunk) {
    const tr = chunkRow(chunk.id);
    if (!tr) return false;

    const statusColor = chunk.status === 'done' ? 'success' :
                      chunk.status === 'generating' ? 'warning' :
                      chunk.status === 'error' ? 'danger' : 'secondary';

    // Update status badge
    const badge = tr.querySelector('.badge');
    if (badge) {
        badge.className = `badge bg-${statusColor}`;
        badge.innerText = statusText(chunk.status);
    }

    // Update action area (button/progress)
    const actionContainer = tr.querySelector('.d-flex');
    if (actionContainer) {
        const existingBtn = actionContainer.querySelector('button');
        const existingProgress = actionContainer.querySelector('.progress');

        if (chunk.status === 'generating') {
            if (existingBtn && !existingProgress) {
                const progressBar = document.createElement('div');
                progressBar.className = 'progress';
                progressBar.style.width = '100px';
                progressBar.style.height = '20px';
                progressBar.innerHTML = '<div class="progress-bar progress-bar-striped progress-bar-animated bg-warning" role="progressbar" style="width: 100%"></div>';
                actionContainer.replaceChild(progressBar, existingBtn);
            }
        } else {
            if (existingProgress && !existingBtn) {
                const btn = document.createElement('button');
                btn.className = 'btn btn-sm btn-primary';
                btn.onclick = () => generateChunk(chunk.id);
                btn.innerHTML = '<i class="fas fa-play"></i> Generate';
                actionContainer.replaceChild(btn, existingProgress);
            }
        }

        // Every generation makes a file with a new name: a player already on
        // the right file is left alone, it may be playing
        if (chunk.status === 'done' && chunk.audio_path) {
            const existingAudio = actionContainer.querySelector('audio');
            const existingNoAudio = actionContainer.querySelector('.text-muted');
            if (existingNoAudio) {
                existingNoAudio.outerHTML = chunkAudioHtml(chunk);
            } else if (existingAudio && existingAudio.dataset.path !== chunk.audio_path) {
                existingAudio.outerHTML = chunkAudioHtml(chunk);
            }
        }
    }
    return true;
}

// preload="none": otherwise every player on the page asks for its file at once,
// and the browser keeps the other requests (save, insert, generate) waiting
function chunkAudioHtml(chunk) {
    return `<audio class="chunk-audio" data-id="${chunk.id}" data-path="${escapeHtml(chunk.audio_path)}" controls preload="none" src="/${escapeHtml(chunk.audio_path)}?t=${Date.now()}" style="width: 200px; height: 30px;" onplay="stopOthers(${chunk.id})"></audio>`;
}

function chunkRowHtml(chunk) {
    const statusColor = chunk.status === 'done' ? 'success' :
                      chunk.status === 'generating' ? 'warning' :
                      chunk.status === 'error' ? 'danger' : 'secondary';

    const audioPlayer = chunk.audio_path ? chunkAudioHtml(chunk) : '<span class="text-muted small">No audio</span>';

    const actionArea = chunk.status === 'generating' ?
        `<div class="progress" style="width: 100px; height: 20px;">
            <div class="progress-bar progress-bar-striped progress-bar-animated bg-warning" role="progressbar" style="width: 100%"></div>
         </div>` :
        `<button class="btn btn-sm btn-primary" onclick="generateChunk(${chunk.id})"><i class="fas fa-play"></i> Generate</button>`;

    return `
        <tr data-id="${chunk.id}" class="chunk-row">
            <td class="text-center align-middle" style="white-space:nowrap;">
                <button class="chunk-action-btn chunk-toggle-btn" onclick="toggleChunkExpand(this)" title="Expand/collapse"><i class="fas fa-chevron-down"></i></button><button class="chunk-action-btn" onclick="insertChunkAfter(${chunk.id})" title="Insert a line below"><i class="fas fa-plus"></i></button><button class="chunk-action-btn" onclick="deleteChunk(${chunk.id})" title="Delete line"><i class="fas fa-trash" style="color:#dc3545;"></i></button>
            </td>
            <td>${buildSpeakerSelect(chunk)}</td>
            <td><textarea class="form-control form-control-sm chunk-text" rows="2" onchange="updateChunk(${chunk.id}, 'text', this.value)">${escapeHtml(chunk.text)}</textarea></td>
            <td>
                <textarea class="form-control form-control-sm chunk-instruct" rows="2" onchange="updateChunk(${chunk.id}, 'instruct', this.value)" title="Short voice direction for the TTS, in English (3-8 words)">${escapeHtml(chunk.instruct || '')}</textarea>
                <div class="chunk-pause-row d-none mt-1 align-items-center gap-1">
                    <small class="text-muted text-nowrap">Pause after (ms):</small>
                    <input type="number" class="form-control form-control-sm chunk-pause-after" style="width:80px;" value="${chunk.pause_after ?? ''}" placeholder="default" min="0" step="50" onchange="updateChunk(${chunk.id}, 'pause_after', this.value === '' ? null : parseInt(this.value))">
                </div>
            </td>
            <td><span class="badge bg-${statusColor}">${escapeHtml(statusText(chunk.status))}</span></td>
            <td>
                <div class="d-flex align-items-center gap-2">
                    ${actionArea}
                    ${audioPlayer}
                </div>
            </td>
        </tr>
    `;
}

async function loadChunks(forceFullRedraw = false) {
    // If a load is already running, reuse it instead of sending
    // another request to the server.
    if (chunksLoadInFlight && !forceFullRedraw) return chunksLoadInFlight;
    const p = _loadChunksImpl(forceFullRedraw);
    chunksLoadInFlight = p;
    try { return await p; } finally { if (chunksLoadInFlight === p) chunksLoadInFlight = null; }
}

async function _loadChunksImpl(forceFullRedraw = false) {
    const tbody = document.getElementById('chunks-table-body');

    // Show loading only if empty
    if (tbody.children.length === 0 || (tbody.children.length === 1 && tbody.children[0].children.length === 1)) {
        tbody.innerHTML = '<tr><td colspan="6" class="text-center">Loading chunks...</td></tr>';
        forceFullRedraw = true;
    }

    try {
        // First the chapters: the server may have to add them to the chunks
        if (forceFullRedraw) await loadAudioChapters();
        let chunks, version;
        do { // a copy read before an edit was saved would bring the old text back
            await editsSaved;
            version = editVersion;
            chunks = await API.get('/api/chunks');
        } while (version !== editVersion);
        if (chunks.length === 0) {
            tbody.innerHTML = '<tr><td colspan="6" class="text-center">No chunks found. Generate the script first.</td></tr>';
            cachedChunks = [];
            chunkPage.drawn = null;
            renderChunkPagers(0);
            return;
        }

        // Update Full Progress Bar
        const completed = chunks.filter(c => c.status === 'done').length;
        const total = chunks.length;
        const percentage = total > 0 ? Math.round((completed / total) * 100) : 0;
        const progressBar = document.getElementById('full-progress-bar');
        if (progressBar) {
            progressBar.style.width = `${percentage}%`;
            progressBar.innerText = `${percentage}% (${completed}/${total})`;
        }

        updateChapterProgress(chunks);
        const previous = cachedChunks;
        cachedChunks = chunks;

        // Same lines as in the table: only the changed rows. While something
        // is playing the table is not drawn again (unless forced).
        if (!forceFullRedraw && (chunkPage.drawn === chunkViewKey(chunks) || isPlayingSequence || isAudioPlaying())) {
            chunksOnPage(chunksInView(chunks)).forEach(chunk => {
                const old = previous[chunk.id];
                if (!old || old.status !== chunk.status || old.audio_path !== chunk.audio_path) updateChunkRow(chunk);
            });
        } else {
            if (isPlayingSequence) stopSequence();
            drawChunkPage();
        }

        // If any chunk is generating, poll (without full redraw)
        if (chunks.some(c => c.status === 'generating')) {
            scheduleChunkPoll();
        }
        return chunks;

    } catch (e) {
        console.error("Error loading chunks:", e);
        return null;
    }
}

window.toggleChunkExpand = (btn) => {
    const row = btn.closest('tr');
    const expanding = !row.classList.contains('expanded');
    row.classList.toggle('expanded');

    row.querySelectorAll('.chunk-text, .chunk-instruct').forEach(ta => {
        if (expanding) {
            // Auto-size to content
            ta.style.height = 'auto';
            ta.style.height = ta.scrollHeight + 'px';
            ta.style.overflow = 'visible';
        } else {
            // Collapse back to 2 rows
            ta.style.height = '';
            ta.style.overflow = '';
        }
    });

    // Show/hide pause_after control
    row.querySelectorAll('.chunk-pause-row').forEach(el => {
        if (expanding) {
            el.classList.remove('d-none');
            el.classList.add('d-flex');
        } else {
            el.classList.remove('d-flex');
            el.classList.add('d-none');
        }
    });
};

window.insertChunkAfter = async (id) => {
    try {
        await editsSaved;
        await API.post(`/api/chunks/${id}/insert`, {});
        await loadChunks(true);
        showChunk(id + 1);
    } catch (e) {
        showToast('Could not insert the line: ' + e.message, 'error');
    }
};

let _lastDeleted = null;
let _undoTimer = null;

window.deleteChunk = async (id) => {
    try {
        await editsSaved;
        const res = await fetch(`/api/chunks/${id}`, { method: 'DELETE' });
        await API._handleError(res);
        const data = await res.json();

        // Store for undo
        _lastDeleted = { chunk: data.deleted, at_index: id };
        clearTimeout(_undoTimer);

        // Show toast with undo action
        const toastId = 'toast-undo-' + Date.now();
        const container = document.getElementById('toast-container');
        container.insertAdjacentHTML('beforeend', `
            <div id="${toastId}" class="toast align-items-center text-white bg-warning border-0" role="alert">
                <div class="d-flex">
                    <div class="toast-body text-dark">
                        ${escapeHtml(t('Line deleted ({speaker}: "{text}...")', { speaker: data.deleted.speaker, text: (data.deleted.text || '').substring(0, 40) }))}
                        <a href="#" class="ms-2 fw-bold text-dark" onclick="event.preventDefault(); undoDeleteChunk('${toastId}');">Undo</a>
                    </div>
                    <button type="button" class="btn-close me-2 m-auto" data-bs-dismiss="toast"></button>
                </div>
            </div>`);
        const el = document.getElementById(toastId);
        const toast = new bootstrap.Toast(el, { delay: 8000 });
        toast.show();
        el.addEventListener('hidden.bs.toast', () => { el.remove(); });

        // Clear undo data after timeout
        _undoTimer = setTimeout(() => { _lastDeleted = null; }, 8000);

        await loadChunks(true);
    } catch (e) {
        showToast('Could not delete the line: ' + e.message, 'error');
    }
};

window.undoDeleteChunk = async (toastId) => {
    if (!_lastDeleted) {
        showToast('Nothing to undo', 'warning');
        return;
    }

    try {
        await API.post('/api/chunks/restore', {
            chunk: _lastDeleted.chunk,
            at_index: _lastDeleted.at_index
        });

        // Dismiss the toast
        const el = document.getElementById(toastId);
        if (el) {
            const toast = bootstrap.Toast.getInstance(el);
            if (toast) toast.hide();
        }

        const restored = _lastDeleted.at_index;
        _lastDeleted = null;
        clearTimeout(_undoTimer);
        showToast('Line restored', 'success');
        await loadChunks(true);
        showChunk(restored);
    } catch (e) {
        showToast('Undo failed: ' + e.message, 'error');
    }
};

window.stopOthers = (id) => {
    if (isPlayingSequence) return; // Sequence player handles its own logic
    document.querySelectorAll('audio').forEach(audio => {
        if (audio.dataset.id != id) {
            audio.pause();
        }
    });
};

window.playSequence = async () => {
    isPlayingSequence = true;
    const btn = document.getElementById('btn-play-seq');
    btn.innerHTML = '<i class="fas fa-stop me-1"></i>Stop';
    btn.onclick = stopSequence;
    btn.classList.replace('btn-primary', 'btn-danger');

    // From the first line of the page to the end of the chapter or book
    const ids = chunksInView(cachedChunks).slice(chunkPage.current * CHUNKS_PER_PAGE)
        .filter(c => c.audio_path).map(c => c.id);
    let position = 0;

    const playNext = () => {
        if (!isPlayingSequence) return;
        if (position >= ids.length) {
            stopSequence();
            return;
        }
        const id = ids[position++];
        showChunk(id);
        const tr = chunkRow(id);
        const audio = tr && tr.querySelector('audio');
        if (!audio) {
            setTimeout(playNext, 0);
            return;
        }

        // Visual feedback
        document.querySelectorAll('#chunks-table-body tr.table-primary').forEach(r => r.classList.remove('table-primary'));
        tr.classList.add('table-primary');
        tr.scrollIntoView({ behavior: 'smooth', block: 'center' });

        // A missing file reports both an error and a refused play(): go on once
        let finished = false;
        const next = () => {
            if (finished) return;
            finished = true;
            audio.onended = audio.onerror = null;
            playNext();
        };
        audio.onended = next;
        audio.onerror = next;
        audio.play().catch(next);
    };

    playNext();
};

window.stopSequence = () => {
    isPlayingSequence = false;
    document.querySelectorAll('audio').forEach(a => {
        a.onended = a.onerror = null;
        if (a.paused) return;
        a.pause();
        a.currentTime = 0;
    });
    document.querySelectorAll('tr').forEach(r => r.classList.remove('table-primary'));

    const btn = document.getElementById('btn-play-seq');
    if (btn) {
        btn.innerHTML = '<i class="fas fa-play me-1"></i>Play in sequence';
        btn.onclick = playSequence;
        btn.classList.replace('btn-danger', 'btn-primary');
    }
};

let editVersion = 0;                  // grows at every edit
let editsSaved = Promise.resolve();   // settles when the edits sent so far are saved

// Save fields of a line, on the server and in cachedChunks (the pages are drawn from it)
async function saveChunk(id, data) {
    editVersion++;
    const chunk = cachedChunks[id];
    const old = { ...chunk };
    if (chunk) {
        Object.assign(chunk, data);
        if ('text' in data || 'instruct' in data || 'speaker' in data) chunk.status = 'pending';
        updateChunkRow(chunk);
    }
    const saving = API.post(`/api/chunks/${id}`, data);
    editsSaved = Promise.allSettled([editsSaved, saving]);
    try {
        await saving;
    } catch (e) {
        if (chunk) Object.assign(chunk, old);
        throw e;
    }
}

window.updateChunk = async (id, field, value) => {
    try {
        await saveChunk(id, { [field]: value });
    } catch (e) {
        console.error("Update failed", e);
        showToast("Could not update the chunk", 'error');
    }
};

// Save all pending edits from a row before generation
async function saveRowEdits(id) {
    const tr = chunkRow(id);
    if (!tr) return;

    const inputs = tr.querySelectorAll('input, textarea');
    const data = {};

    inputs.forEach(input => {
        const changeHandler = input.getAttribute('onchange');
        if (changeHandler) {
            // Extract field name from onchange="updateChunk(id, 'field', this.value)"
            const match = changeHandler.match(/updateChunk\(\d+,\s*'(\w+)'/);
            if (match) {
                data[match[1]] = input.value;
            }
        }
    });

    // Coerce pause_after: empty string means clear the override
    if ('pause_after' in data) {
        data.pause_after = data.pause_after === '' ? null : parseInt(data.pause_after);
    }

    // Save all fields at once
    if (Object.keys(data).length > 0) {
        await saveChunk(id, data);
    }
}

window.generateChunk = async (id) => {
    try {
        // First, save any pending edits in this row
        await saveRowEdits(id);

        // Skip empty lines
        const tr = chunkRow(id);
        if (tr) {
            const textArea = tr.querySelector('.chunk-text');
            if (textArea && !textArea.value.trim()) {
                showToast('Cannot generate audio for an empty line', 'error');
                return;
            }
        }

        markGenerating([id], false);

        await API.post(`/api/chunks/${id}/generate`, {});

        // Start polling with incremental updates (no full redraw)
        setTimeout(() => loadChunks(false), 1000);
    } catch (e) {
        showToast("Could not start the generation: " + e.message, 'error');
        loadChunks(true); // Revert UI with full redraw
    }
};

window.cancelRender = async (skipApi = false) => {
    isRenderingAll = false;
    document.querySelectorAll('#chunks-table-body tr.table-info').forEach(r => r.classList.remove('table-info'));
    document.getElementById('btn-batch-fast').style.display = 'inline-block';
    document.getElementById('btn-regen-all').style.display = 'inline-block';
    document.getElementById('btn-cancel-render').style.display = 'none';
    if (!skipApi) {
        try {
            await API.post('/api/cancel_audio', {});
            await loadChunks(false);
        } catch (e) { console.error('Cancel error:', e); }
    }
};

window.startRender = (regenerateAll = false) => {
    const mode = document.getElementById('tts-mode').value;
    if (mode === 'external') {
        renderAll(regenerateAll);
    } else {
        renderBatchFast(regenerateAll);
    }
};

// Watch for the end of a batch generation: one request at a time
// (no overlaps), reusing the data of loadChunks().
async function watchBatchCompletion(indices) {
    const wanted = new Set(indices);
    while (isRenderingAll) {
        await new Promise(r => setTimeout(r, CHUNK_POLL_MS));
        if (!isRenderingAll) return;
        try {
            const updated = await loadChunks(false);
            if (!updated) continue;
            let stillGenerating = 0, completed = 0, failed = 0;
            for (const c of updated) {
                if (!wanted.has(c.id)) continue;
                if (c.status === 'generating') stillGenerating++;
                else if (c.status === 'done') completed++;
                else if (c.status === 'error') failed++;
            }
            if (stillGenerating === 0) {
                cancelRender(true);
                await loadChunks(false);
                if (failed > 0) {
                    showToast(`Generation finished: ${completed} succeeded, ${failed} failed`, 'warning');
                }
                return;
            }
        } catch (e) {
            console.error("Polling error", e);
        }
    }
}

window.renderAll = async (regenerateAll = false) => {
    isRenderingAll = true;
    document.getElementById('btn-batch-fast').style.display = 'none';
    document.getElementById('btn-regen-all').style.display = 'none';
    document.getElementById('btn-cancel-render').style.display = 'inline-block';

    try {
        const chunks = await API.get('/api/chunks');
        const toProcess = chunksInView(chunks).filter(c => regenerateAll || c.status !== 'done')
            .filter(c => c.text && c.text.trim());

        if (toProcess.length === 0) {
            showToast("No chunks with text to generate!", 'warning');
            cancelRender(true);
            return;
        }

        if (regenerateAll && !await showConfirm(`Regenerate all ${toProcess.length} chunks with text? The existing audio will be replaced.`)) {
            cancelRender(true);
            return;
        }

        // Mark all chunks as generating in UI
        const indices = toProcess.map(c => c.id);
        markGenerating(indices, true);

        // Call batch endpoint for parallel processing
        const response = await API.post('/api/generate_batch', { indices });
        console.log(`Batch generation started: ${response.total_chunks} chunks with ${response.workers} workers`);

        // Poll for completion
        watchBatchCompletion(indices);

    } catch (e) {
        console.error("Render All error:", e);
        showToast("Error during generation: " + e.message, 'error');
        cancelRender(true);
        loadChunks(false); // back to the real status of the lines
    }
};

window.renderBatchFast = async (regenerateAll = false) => {
    isRenderingAll = true;
    document.getElementById('btn-batch-fast').style.display = 'none';
    document.getElementById('btn-regen-all').style.display = 'none';
    document.getElementById('btn-cancel-render').style.display = 'inline-block';

    try {
        const chunks = await API.get('/api/chunks');
        const toProcess = chunksInView(chunks).filter(c => regenerateAll || c.status !== 'done')
            .filter(c => c.text && c.text.trim());

        if (toProcess.length === 0) {
            showToast("No chunks with text to generate!", 'warning');
            cancelRender(true);
            return;
        }

        if (regenerateAll && !await showConfirm(`Regenerate all ${toProcess.length} chunks with text? The existing audio will be replaced.`)) {
            cancelRender(true);
            return;
        }

        // Mark all chunks as generating in UI
        const indices = toProcess.map(c => c.id);
        markGenerating(indices, true);

        // Call fast batch endpoint (requires custom Qwen3-TTS)
        const response = await API.post('/api/generate_batch_fast', { indices });
        console.log(`Fast batch started: ${response.total_chunks} chunks (batch_size=${response.batch_size}, seed=${response.batch_seed})`);

        // Poll for completion
        watchBatchCompletion(indices);

    } catch (e) {
        console.error("Batch Fast error:", e);
        showToast("Error during generation: " + e.message, 'error');
        cancelRender(true);
        loadChunks(false); // back to the real status of the lines
    }
};

document.getElementById('btn-merge').addEventListener('click', async () => {
     if (!await showConfirm("Merge all valid audio chunks into the final audiobook?")) return;

     try {
         await API.post('/api/merge', {});
         // Switch to Result tab and poll
         document.querySelector('[data-tab="audio"]').click();
         pollLogs('audio', 'audio-logs');
     } catch (e) {
         showToast("Merge failed: " + e.message, 'error');
     }
});


// --- Audacity Export ---
window.exportAudacity = async () => {
    const statusEl = document.getElementById('audacity-status');
    statusEl.innerHTML = '<span class="text-info"><i class="fas fa-spinner fa-spin me-1"></i>Exporting...</span>';

    try {
        await API.post('/api/export_audacity', {});

        const poll = setInterval(async () => {
            try {
                const status = await API.get('/api/status/audacity_export');
                if (!status.running) {
                    clearInterval(poll);
                    if (status.logs.some(l => l.includes("complete"))) {
                        statusEl.innerHTML = '<span class="text-success"><i class="fas fa-check me-1"></i>Done!</span>';
                        // Auto-download the zip
                        const a = document.createElement('a');
                        a.href = `/api/export_audacity?t=${Date.now()}`;
                        a.download = '';  // the server gives the name of the book
                        document.body.appendChild(a);
                        a.click();
                        document.body.removeChild(a);
                        setTimeout(() => { statusEl.innerHTML = ''; }, 5000);
                    } else {
                        const lastLog = status.logs[status.logs.length - 1] || 'Unknown error';
                        statusEl.innerHTML = `<span class="text-danger"><i class="fas fa-times me-1"></i>${escapeHtml(lastLog)}</span>`;
                    }
                }
            } catch (e) {
                clearInterval(poll);
                statusEl.innerHTML = `<span class="text-danger">Refresh error: ${escapeHtml(e.message)}</span>`;
            }
        }, 1000);
    } catch (e) {
        statusEl.innerHTML = `<span class="text-danger"><i class="fas fa-times me-1"></i>${escapeHtml(e.message)}</span>`;
    }
};

// Handle M4B cover image upload
document.getElementById('m4b-cover-input').addEventListener('change', async (e) => {
    const file = e.target.files[0];
    const statusEl = document.getElementById('m4b-cover-status');
    if (!file) return;
    const formData = new FormData();
    formData.append('file', file);
    try {
        const resp = await fetch('/api/m4b_cover', { method: 'POST', body: formData });
        if (!resp.ok) throw new Error((await resp.json()).detail || resp.statusText);
        statusEl.textContent = 'Uploaded';
        statusEl.className = 'small text-success';
    } catch (err) {
        statusEl.textContent = err.message;
        statusEl.className = 'small text-danger';
    }
});

window.exportM4B = async () => {
    const statusEl = document.getElementById('m4b-status');
    const perChunk = document.getElementById('m4b-per-chunk').checked;
    statusEl.innerHTML = '<span class="text-info"><i class="fas fa-spinner fa-spin me-1"></i>Exporting M4B...</span>';

    try {
        await API.post('/api/merge_m4b', {
            per_chunk_chapters: perChunk,
            title: document.getElementById('m4b-title').value,
            author: document.getElementById('m4b-author').value,
            narrator: document.getElementById('m4b-narrator').value,
            year: document.getElementById('m4b-year').value,
            description: document.getElementById('m4b-description').value
        });

        const poll = setInterval(async () => {
            try {
                const status = await API.get('/api/status/m4b_export');
                if (status.running && status.progress) {
                    statusEl.innerHTML = `<span class="text-info"><i class="fas fa-spinner fa-spin me-1"></i>${escapeHtml(progressText(status.progress))}</span>`;
                }
                if (!status.running) {
                    clearInterval(poll);
                    if (status.logs.some(l => l.includes("complete"))) {
                        statusEl.innerHTML = '<span class="text-success"><i class="fas fa-check me-1"></i>Done!</span>';
                        const a = document.createElement('a');
                        a.href = `/api/audiobook_m4b?t=${Date.now()}`;
                        a.download = '';
                        document.body.appendChild(a);
                        a.click();
                        document.body.removeChild(a);
                        setTimeout(() => { statusEl.innerHTML = ''; }, 5000);
                    } else {
                        const lastLog = status.logs[status.logs.length - 1] || 'Unknown error';
                        statusEl.innerHTML = `<span class="text-danger"><i class="fas fa-times me-1"></i>${escapeHtml(lastLog)}</span>`;
                    }
                }
            } catch (e) {
                clearInterval(poll);
                statusEl.innerHTML = `<span class="text-danger">Refresh error: ${escapeHtml(e.message)}</span>`;
            }
        }, 1000);
    } catch (e) {
        statusEl.innerHTML = `<span class="text-danger"><i class="fas fa-times me-1"></i>${escapeHtml(e.message)}</span>`;
    }
};

// --- Merge / export progress ---
function fmtHms(s) {
    s = Math.max(0, Math.round(s || 0));
    const h = Math.floor(s / 3600), m = Math.floor((s % 3600) / 60), sec = s % 60;
    return h ? `${h}:${String(m).padStart(2, '0')}:${String(sec).padStart(2, '0')}` : `${m}:${String(sec).padStart(2, '0')}`;
}
function progressText(p) {
    let s = `${p.percent.toFixed(0)}% · ${t(p.label)}: ${p.detail}`;
    if (p.eta_phase_s != null) s += ' · ' + t('~{time} to the end of the phase', { time: fmtHms(p.eta_phase_s) });
    return s;
}
function renderTaskProgress(taskName, status) {
    const box = document.getElementById(`${taskName}-progress`);
    if (!box) return;
    const p = status.progress;
    if (!status.running || !p) { box.style.display = 'none'; return; }
    box.style.display = 'block';
    const bar = document.getElementById(`${taskName}-progress-bar`);
    bar.style.width = `${p.percent}%`;
    bar.innerText = `${p.percent.toFixed(0)}%`;
    document.getElementById(`${taskName}-progress-label`).innerText = `${t(p.label)}: ${p.detail}`;
    document.getElementById(`${taskName}-progress-eta`).innerText =
        (p.eta_phase_s != null ? t('~{time} to the end of the phase', { time: fmtHms(p.eta_phase_s) }) + ' · ' : '')
        + t('elapsed {time}', { time: fmtHms(p.elapsed_s) });
}

// --- Polling Logic ---
async function pollLogs(taskName, elementId) {
    const el = document.getElementById(elementId);
    const interval = setInterval(async () => {
        try {
            const status = await API.get(`/api/status/${taskName}`);
            el.innerText = status.logs.join('\n');
            el.scrollTop = el.scrollHeight;
            renderTaskProgress(taskName, status);

            if (!status.running) {
                clearInterval(interval);
                if (taskName === 'audio' && status.logs.some(l => l.includes("complete"))) {
                    // Load audio player
                    const audio = document.getElementById('main-audio');
                    audio.src = `/api/audiobook?t=${new Date().getTime()}`;
                    document.getElementById('audio-player-container').style.display = 'block';
                    document.getElementById('download-link').href = audio.src;
                }
                // Refresh editor chunks when script generation or review completes
                if ((taskName === 'script' || taskName === 'review') && status.logs.some(l => l.includes("completed successfully"))) {
                    // Clear cached chunks table so next load shows fresh data
                    const tbody = document.getElementById('chunks-table-body');
                    if (tbody) tbody.innerHTML = '';
                    // If editor tab is visible, refresh immediately
                    if (document.getElementById('editor-tab').style.display !== 'none') {
                        loadChunks();
                    }
                }
            }
        } catch (e) {
            console.error("Poll error", e);
            clearInterval(interval);
        }
    }, 1000);
}
