// Script tab: upload, chapters, generation, review, personas.

// --- Script Tab ---
document.getElementById('file-upload').addEventListener('change', async () => {
    const fileInput = document.getElementById('file-upload');
    const statusEl = document.getElementById('upload-status');
    if (fileInput.files.length === 0) return;

    statusEl.innerHTML = '<span class="text-info"><i class="fas fa-spinner fa-spin me-1"></i>Uploading file...</span>';
    try {
        const res = await API.upload(fileInput.files[0]);
        statusEl.innerHTML = `<span class="text-success"><i class="fas fa-check me-1"></i>Loaded: ${escapeHtml(res.filename)}</span>`;
        renderChapters(res.chapters || [], null);
    } catch (e) {
        statusEl.innerHTML = `<span class="text-danger"><i class="fas fa-times me-1"></i>Could not upload the file: ${escapeHtml(e.message)}</span>`;
    }
});

// --- Chapters of the book (EPUB, PDF) ---
const chaptersState = { chapters: [] };

function formatNarration(minutes) {
    const total = Math.max(1, Math.round(minutes));
    const h = Math.floor(total / 60), m = total % 60;
    return h ? t('{h} h {m} min', {h, m: String(m).padStart(2, '0')}) : t('{m} min', {m});
}

function chapterTitle(ch) {
    return ch.title_source === 'number' ? t('Chapter {n}', {n: ch.index + 1}) : ch.title;
}

function renderChapters(chapters, selected) {
    chaptersState.chapters = chapters;
    const panel = document.getElementById('chapters-panel');
    panel.style.display = chapters.length ? '' : 'none';
    if (!chapters.length) return;
    const sel = selected ? new Set(selected) : null;
    document.getElementById('chapters-list').innerHTML = chapters.map(ch => `
        <label class="list-group-item d-flex align-items-center gap-2 py-1">
            <input class="form-check-input m-0 chapter-check" type="checkbox" value="${ch.index}" ${!sel || sel.has(ch.index) ? 'checked' : ''} onchange="updateChaptersSummary()">
            <span class="text-muted small" style="min-width: 2.5em;">${ch.index + 1}.</span>
            <span class="flex-grow-1 text-truncate" data-no-i18n title="${escapeHtml(chapterTitle(ch))}">${escapeHtml(chapterTitle(ch))}</span>
            <span class="text-muted small text-nowrap">${ch.chars.toLocaleString(I18N.locale)} ${escapeHtml(t('chars'))}</span>
            <span class="text-muted small text-nowrap" style="min-width: 5.5em; text-align: right;">${escapeHtml(formatNarration(ch.minutes))}</span>
        </label>`).join('');
    updateChaptersSummary();
}

function chaptersSelected() {
    return [...document.querySelectorAll('#chapters-list .chapter-check:checked')].map(c => parseInt(c.value, 10));
}

function chaptersSelectAll(on) {
    document.querySelectorAll('#chapters-list .chapter-check').forEach(c => { c.checked = on; });
    updateChaptersSummary();
}

function updateChaptersSummary() {
    const picked = new Set(chaptersSelected());
    const chosen = chaptersState.chapters.filter(ch => picked.has(ch.index));
    const chars = chosen.reduce((a, ch) => a + ch.chars, 0);
    const minutes = chosen.reduce((a, ch) => a + ch.minutes, 0);
    const el = document.getElementById('chapters-summary');
    el.className = 'small ms-auto ' + (chosen.length ? 'text-muted' : 'text-danger');
    el.textContent = chosen.length
        ? t('{n} of {total} chapters selected · {chars} characters · about {time}', {
            n: chosen.length, total: chaptersState.chapters.length,
            chars: chars.toLocaleString(I18N.locale), time: formatNarration(minutes)})
        : t('No chapter selected');
}

async function loadChapters() {
    try {
        const data = await API.get('/api/chapters');
        renderChapters(data.chapters || [], data.selected);
        if (data.input_name && data.chapters && data.chapters.length) {
            const statusEl = document.getElementById('upload-status');
            if (!statusEl.innerHTML.trim()) {
                statusEl.innerHTML = `<span class="text-success"><i class="fas fa-check me-1"></i>Loaded: ${escapeHtml(data.input_name)}</span>`;
            }
        }
    } catch (e) {
        console.error('Chapters error', e);
    }
}

document.getElementById('single-speaker-toggle').addEventListener('change', (e) => {
    const on = e.target.checked;
    document.getElementById('single-speaker-options').style.display = on ? '' : 'none';
    document.getElementById('btn-gen-script-hint').textContent = on
        ? 'Skips the LLM. Splits the book by paragraphs and gives every chunk the same voice.'
        : 'Sends the book to the LLM, which splits it into lines annotated with the speaker\'s name and voice directions.';
});

document.getElementById('btn-gen-script').addEventListener('click', async () => {
    const fileInput = document.getElementById('file-upload');
    const statusEl = document.getElementById('upload-status');

    // Check if a file has been loaded (status shows success) or if one was previously uploaded
    const hasLoadedFile = statusEl.innerHTML.includes('text-success');

    if (!hasLoadedFile && fileInput.files.length === 0) {
        statusEl.innerHTML = '<span class="text-danger"><i class="fas fa-exclamation-triangle me-1"></i>Select a text file first with the button above.</span>';
        return;
    }

    const singleSpeaker = document.getElementById('single-speaker-toggle').checked;
    const body = { single_speaker: singleSpeaker };
    if (chaptersState.chapters.length) {
        body.chapters = chaptersSelected();
        if (!body.chapters.length) {
            showToast('Select at least one chapter.', 'warning');
            return;
        }
    }
    if (singleSpeaker) {
        body.speaker_name = document.getElementById('single-speaker-name').value.trim() || 'NARRATOR';
        body.instruct = document.getElementById('single-speaker-instruct').value.trim() || 'Neutral narration.';
    }

    // An LLM generation was interrupted for the same book: avoid restarting from scratch by mistake
    if (!singleSpeaker) {
        const prog = await refreshScriptProgress();
        if (prog && prog.exists && !prog.running && prog.matches_current_input && prog.status !== 'completed') {
            const done = prog.counts.done + prog.counts.warning;
            if (done > 0 && !await showConfirm(`There is an interrupted generation for «${prog.source_name}» (${done}/${prog.counts.total} chunks already done). Start again from scratch? The work done so far will be lost. To continue where it stopped press Cancel, then "Resume" in Script progress.`)) {
                document.getElementById('script-progress-card').scrollIntoView({ behavior: 'smooth' });
                return;
            }
        }
    }

    if (!await confirmAudioLoss('Generate a new script? It takes the place of the script open now.', false)) return;

    try {
        await API.post('/api/generate_script', body);
        pollLogs('script', 'script-logs');
        if (!singleSpeaker) {
            spState.expanded.clear();
            spState.details.clear();
            startScriptProgressPolling();
        }
    } catch (e) {
        const detail = e.message || 'Unknown error';
        if (detail.includes('No input file')) {
            statusEl.innerHTML = '<span class="text-danger"><i class="fas fa-exclamation-triangle me-1"></i>No file loaded. Select a text file first.</span>';
        } else {
            statusEl.innerHTML = `<span class="text-danger"><i class="fas fa-times me-1"></i>${escapeHtml(detail)}</span>`;
        }
    }
});

// --- Script review progress (saved batch by batch in review_progress.json) ---
const RP_LABELS = { pending: 'to review', current: 'running', done: 'applied', kept: 'kept', failed: 'failed' };
const RP_COLORS = { pending: 'secondary', current: 'info', done: 'success', kept: 'warning text-dark', failed: 'danger' };
const rpState = { data: null, timer: null };

async function refreshReviewProgress() {
    try {
        rpState.data = await API.get('/api/review_progress');
        renderReviewProgress();
        return rpState.data;
    } catch (e) {
        console.error('Review progress error', e);
        return null;
    }
}

function startReviewProgressPolling() {
    if (rpState.timer) clearInterval(rpState.timer);
    let idleTicks = 0;
    rpState.timer = setInterval(async () => {
        const data = await refreshReviewProgress();
        if (!data || !data.running) {
            idleTicks++;
            if (idleTicks >= 2) { clearInterval(rpState.timer); rpState.timer = null; }
        } else {
            idleTicks = 0;
        }
    }, 2000);
    refreshReviewProgress();
    document.getElementById('review-progress-card').style.display = '';
}

function renderReviewProgress() {
    const data = rpState.data;
    const card = document.getElementById('review-progress-card');
    if (!data || !data.exists) { card.style.display = 'none'; return; }
    card.style.display = '';
    const batches = data.batches || [];
    const count = st => batches.filter(b => b.status === st).length;
    const done = count('done'), kept = count('kept'), failed = count('failed');
    const reviewed = done + kept + failed;
    const total = batches.length;

    const badge = document.getElementById('rp-status-badge');
    let label, color;
    if (data.running) { label = 'Running'; color = 'bg-info'; }
    else if (data.status === 'completed') {
        label = (kept + failed) ? 'Completed with problems' : 'Completed';
        color = (kept + failed) ? 'bg-warning text-dark' : 'bg-success';
    } else { label = 'Interrupted'; color = 'bg-danger'; }
    badge.className = `badge ${color}`;
    badge.textContent = t(label);

    // Share of the original words still in the accepted batches, weighted by batch size
    let words = 0, kept_words = 0;
    batches.forEach(b => { if (b.status === 'done' && b.coverage != null) { words += b.entries_in; kept_words += b.coverage * b.entries_in; } });
    const parts = [`<strong>${reviewed}/${total}</strong> ${t('batches reviewed')}`];
    if (done) parts.push(`<span class="text-success">${t('{0} applied', [done])}</span>`);
    if (kept) parts.push(`<span class="text-warning-emphasis">${t('{0} kept as they were', [kept])}</span>`);
    if (failed) parts.push(`<span class="text-danger">${t('{0} failed', [failed])}</span>`);
    if (words) parts.push(t('text kept {pct}%', { pct: Math.round(kept_words / words * 100) }));
    if (data.entries_out != null) parts.push(t('{0} → {1} lines', [data.entries_in, data.entries_out]));
    if (data.updated_at) parts.push(t('last saved {0}', [new Date(data.updated_at * 1000).toLocaleTimeString(I18N.locale)]));
    document.getElementById('rp-summary').innerHTML = parts.join(' · ');

    const pct = n => total ? (n / total * 100) : 0;
    [['rp-bar-done', done], ['rp-bar-kept', kept], ['rp-bar-failed', failed]].forEach(([id, n]) => {
        const el = document.getElementById(id);
        el.style.width = pct(n) + '%';
        el.textContent = n && pct(n) > 4 ? n : '';
    });

    const current = data.running ? (batches.find(b => b.status === 'pending') || {}).index : null;
    const filter = document.getElementById('rp-filter').value;
    const container = document.getElementById('rp-batches');
    const scroll = container.scrollTop;
    const rows = batches
        .filter(b => filter === 'all' || b.status === 'kept' || b.status === 'failed')
        .map(b => {
            const st = b.index === current ? 'current' : b.status;
            const info = [];
            if (b.entries_out != null && b.status === 'done') info.push(t('{0} → {1} lines', [b.entries_in, b.entries_out]));
            else info.push(t('{0} lines', [b.entries_in]));
            if (b.coverage != null) info.push(t('text kept {pct}%', { pct: Math.round(b.coverage * 100) }));
            const changed = (b.text_changed || 0) + (b.speaker_changed || 0) + (b.instruct_changed || 0);
            if (b.status === 'done') info.push(changed === 1 ? t('1 line changed') : changed ? t('{n} lines changed', { n: changed }) : t('No changes'));
            const replaced = Object.entries(b.replaced || {}).map(([k, v]) => `${k} (${v})`).join(', ');
            return `
                <div class="border-bottom d-flex align-items-start gap-2 px-2 py-2">
                    <strong class="text-nowrap">#${b.index}</strong>
                    <span class="badge bg-${RP_COLORS[st]} text-nowrap">${st === 'current' ? '<i class="fas fa-spinner fa-spin me-1"></i>' : ''}${t(RP_LABELS[st])}</span>
                    <div class="flex-grow-1 small" style="min-width:0;">
                        <div class="text-muted">${info.join(' · ')}</div>
                        ${b.reason ? `<div class="${b.status === 'failed' ? 'text-danger' : 'text-warning-emphasis'}"><i class="fas fa-exclamation-triangle me-1"></i>${escapeHtml(tm(b.reason))}</div>` : ''}
                        ${replaced ? `<div class="text-info-emphasis"><i class="fas fa-user-slash me-1"></i>${escapeHtml(t('Given to the narrator: {names}', { names: replaced }))}</div>` : ''}
                    </div>
                </div>`;
        });
    container.innerHTML = rows.length ? rows.join('') :
        `<div class="p-3 text-muted small">${t('No batches to show with this filter.')}</div>`;
    container.scrollTop = scroll;
}

// --- Script generation progress (saved chunk by chunk) ---
const SP_LABELS = { pending: 'to generate', current: 'running', done: 'ok', warning: 'to check', failed: 'failed' };
const SP_COLORS = { pending: 'secondary', current: 'info', done: 'success', warning: 'warning text-dark', failed: 'danger' };
const spState = { data: null, expanded: new Set(), details: new Map(), timer: null };

function spChunkKey(c) { return `${c.status}|${c.attempts}|${c.entry_count}`; }

// First chunk still to generate while the generation is running
function spCurrentIndex(data) {
    if (!data || !data.running) return null;
    const c = data.chunks.find(ch => ch.status === 'pending');
    return c ? c.index : null;
}

async function refreshScriptProgress() {
    try {
        const data = await API.get('/api/script_progress');
        spState.data = data;
        renderScriptProgress();
        return data;
    } catch (e) {
        console.error('Script progress error', e);
        return null;
    }
}

function startScriptProgressPolling() {
    if (spState.timer) clearInterval(spState.timer);
    let idleTicks = 0;
    spState.timer = setInterval(async () => {
        const data = await refreshScriptProgress();
        // Keep going while the generation runs (+ one final round)
        if (!data || !data.running) {
            idleTicks++;
            if (idleTicks >= 2) { clearInterval(spState.timer); spState.timer = null; }
        } else {
            idleTicks = 0;
        }
    }, 2000);
    refreshScriptProgress();
}

function renderScriptProgress() {
    const data = spState.data;
    const card = document.getElementById('script-progress-card');
    if (!data || !data.exists) { card.style.display = 'none'; return; }
    card.style.display = '';

    const c = data.counts;
    const processed = c.done + c.warning;
    const problems = c.warning + c.failed;
    const toDo = c.pending + c.failed;

    // Overall status
    const badge = document.getElementById('sp-status-badge');
    let label, color;
    if (data.running) { label = 'Running'; color = 'bg-info'; }
    else if (data.status === 'completed') {
        label = problems ? 'Completed with problems' : 'Completed';
        color = problems ? 'bg-warning text-dark' : 'bg-success';
    } else { label = 'Interrupted'; color = 'bg-danger'; }
    badge.className = `badge ${color}`;
    badge.textContent = label;

    // Summary
    const parts = [`${t('Book:')} <strong>${escapeHtml(data.source_name || '?')}</strong>`,
        `<strong>${processed}/${c.total}</strong> ${t('chunks generated')}`];
    if (c.warning) parts.push(`<span class="text-warning-emphasis">${c.warning} to check</span>`);
    if (c.failed) parts.push(`<span class="text-danger">${c.failed} failed</span>`);
    if (c.pending) parts.push(t('{0} to generate', [c.pending]));
    if (data.model_name) parts.push(t('model {0}', [escapeHtml(data.model_name)]));
    if (data.updated_at) parts.push(t('last saved {0}', [new Date(data.updated_at * 1000).toLocaleTimeString(I18N.locale)]));
    let summaryHtml = parts.join(' · ');
    if (data.current_input_name && !data.matches_current_input) {
        summaryHtml += `<div class="text-danger mt-1"><i class="fas fa-exclamation-triangle me-1"></i>The file loaded now is «${escapeHtml(data.current_input_name)}»: this progress is for «${escapeHtml(data.source_name)}». "Resume" continues «${escapeHtml(data.source_name)}».</div>`;
    }
    document.getElementById('sp-summary').innerHTML = summaryHtml;

    // Colored progress bar
    const pct = n => c.total ? (n / c.total * 100) : 0;
    const setBar = (id, n) => {
        const el = document.getElementById(id);
        el.style.width = pct(n) + '%';
        el.textContent = n && pct(n) > 4 ? n : '';
    };
    setBar('sp-bar-done', c.done);
    setBar('sp-bar-warning', c.warning);
    setBar('sp-bar-failed', c.failed);

    // Why it stopped
    const stopEl = document.getElementById('sp-stop-reason');
    if (!data.running && data.status !== 'completed' && data.stop_reason) {
        stopEl.style.display = '';
        stopEl.innerHTML = `<i class="fas fa-pause-circle me-1"></i>${escapeHtml(tm(data.stop_reason))}`;
    } else {
        stopEl.style.display = 'none';
    }

    // Missing parts
    const missingEl = document.getElementById('sp-missing');
    const missingChunks = data.chunks.filter(ch => ch.status === 'failed' || (ch.status === 'pending' && !data.running));
    const partialChunks = data.chunks.filter(ch => ch.status === 'warning' && ch.missing_count > 0);
    if (missingChunks.length || partialChunks.length) {
        const list = arr => arr.map(ch => `<a href="#" onclick="event.preventDefault(); spOpenChunk(${ch.index});">${ch.index}</a>`).join(', ');
        let html = `<i class="fas fa-puzzle-piece me-1"></i><strong>${t('Parts missing from the script:')}</strong>`;
        if (missingChunks.length) html += `<br>${t('Chunks entirely missing ({n}):', { n: missingChunks.length })} ${list(missingChunks)}`;
        if (partialChunks.length) html += `<br>${t('Chunks with probably missing passages ({n}):', { n: partialChunks.length })} ${list(partialChunks)}`;
        missingEl.innerHTML = html;
        missingEl.style.display = '';
    } else {
        missingEl.style.display = 'none';
    }

    // Buttons
    const show = (id, on) => { document.getElementById(id).style.display = on ? '' : 'none'; };
    show('sp-btn-stop', data.running);
    show('sp-btn-resume', !data.running && toDo > 0);
    show('sp-btn-retry', !data.running && problems > 0);
    show('sp-btn-apply', !data.running && processed > 0 && toDo > 0);
    show('sp-btn-download', processed > 0);

    // Chunk list
    const container = document.getElementById('sp-chunks');
    const scroll = container.scrollTop;
    const filter = document.getElementById('sp-filter').value;
    const current = spCurrentIndex(data);
    const rows = data.chunks
        .filter(ch => filter === 'all' || ch.status !== 'done')
        .map(ch => spChunkRowHtml(ch, current === ch.index, data.running));
    container.innerHTML = rows.length ? rows.join('') :
        '<div class="p-3 text-muted small">No chunks to show with this filter.</div>';
    container.scrollTop = scroll;

    // Reload the open details if the chunk changed
    for (const idx of spState.expanded) {
        const ch = data.chunks.find(x => x.index === idx);
        if (!ch) continue;
        const cached = spState.details.get(idx);
        if (!cached || cached.key !== spChunkKey(ch)) spLoadChunkDetail(idx);
    }
}

function spChunkRowHtml(ch, isCurrent, running) {
    const st = isCurrent ? 'current' : ch.status;
    const info = [];
    info.push(t('{n} characters', { n: ch.chars.toLocaleString(I18N.locale) }));
    if (ch.status === 'done' || ch.status === 'warning') {
        info.push(t('{0} lines', [ch.entry_count]));
        if (ch.coverage !== null && ch.coverage !== undefined) info.push(t('coverage {pct}%', { pct: Math.round(ch.coverage * 100) }));
    }
    if (ch.attempts > 1) info.push(t('{n} attempts', { n: ch.attempts }));
    const issues = ch.status === 'failed' ? [ch.error] : (ch.status === 'warning' ? ch.warnings : []);
    const expanded = spState.expanded.has(ch.index);
    const cached = spState.details.get(ch.index);
    return `
        <div class="border-bottom" id="sp-chunk-${ch.index}">
            <div class="d-flex align-items-start gap-2 px-2 py-2" style="cursor:pointer;" onclick="spToggleChunk(${ch.index})">
                <i class="fas fa-chevron-${expanded ? 'down' : 'right'} text-muted mt-1" style="width:12px;"></i>
                <strong class="text-nowrap">#${ch.index}</strong>
                <span class="badge bg-${SP_COLORS[st]} text-nowrap">${isCurrent ? '<i class="fas fa-spinner fa-spin me-1"></i>' : ''}${SP_LABELS[st]}</span>
                <div class="flex-grow-1 small" style="min-width:0;">
                    <div class="text-truncate text-muted">${escapeHtml(ch.preview)}</div>
                    <div class="text-muted" style="font-size:0.75rem;">${info.join(' · ')}</div>
                    ${issues.filter(Boolean).map(w => `<div class="${ch.status === 'failed' ? 'text-danger' : 'text-warning-emphasis'}" style="font-size:0.8rem;"><i class="fas fa-exclamation-triangle me-1"></i>${escapeHtml(tm(w))}</div>`).join('')}
                </div>
                <button type="button" class="btn btn-sm btn-outline-secondary text-nowrap" ${running ? 'disabled' : ''}
                    onclick="event.stopPropagation(); regenerateScriptChunks([${ch.index}])" title="Regenerate only this chunk with the LLM">
                    <i class="fas fa-redo me-1"></i>Regenerate
                </button>
            </div>
            <div class="px-4 pb-3" style="display:${expanded ? 'block' : 'none'};" id="sp-detail-${ch.index}">
                ${cached ? cached.html : '<div class="small text-muted"><i class="fas fa-spinner fa-spin me-1"></i>Loading...</div>'}
            </div>
        </div>`;
}

function spToggleChunk(index) {
    if (spState.expanded.has(index)) {
        spState.expanded.delete(index);
    } else {
        spState.expanded.add(index);
        spLoadChunkDetail(index);
    }
    renderScriptProgress();
}

function spOpenChunk(index) {
    document.getElementById('sp-filter').value = 'all';
    spState.expanded.add(index);
    spLoadChunkDetail(index);
    renderScriptProgress();
    const el = document.getElementById(`sp-chunk-${index}`);
    if (el) el.scrollIntoView({ behavior: 'smooth', block: 'nearest' });
}

async function spLoadChunkDetail(index) {
    try {
        const ch = await API.get(`/api/script_progress/chunk/${index}`);
        const key = `${ch.status}|${ch.attempts}|${(ch.entries || []).length}`;
        spState.details.set(index, { key, html: spChunkDetailHtml(ch) });
        const el = document.getElementById(`sp-detail-${index}`);
        if (el) el.innerHTML = spState.details.get(index).html;
    } catch (e) {
        const el = document.getElementById(`sp-detail-${index}`);
        if (el) el.innerHTML = `<div class="small text-danger">Could not load the chunk: ${escapeHtml(e.message)}</div>`;
    }
}

function spChunkDetailHtml(ch) {
    let html = '';
    const missing = ch.missing_passages || [];
    if (ch.status === 'pending' && ch.previous) {
        html += '<div class="small text-info-emphasis mb-2"><i class="fas fa-sync me-1"></i>Chunk being regenerated. Below is the previous version, which is kept if the new attempt fails.</div>';
    } else if (ch.status === 'pending') {
        html += '<div class="small text-muted mb-2">This chunk has not been generated yet: it is entirely missing from the script.</div>';
    } else if (ch.status === 'failed') {
        html += `<div class="small text-danger mb-2"><i class="fas fa-times-circle me-1"></i>${t('No valid lines: it is entirely missing from the script.')} ${escapeHtml(tm(ch.error || ''))}</div>`;
    } else if (missing.length) {
        html += '<div class="small fw-bold text-danger mb-1"><i class="fas fa-puzzle-piece me-1"></i>Passages of the original text that seem to be missing from the lines:</div>';
        html += missing.map(m => `
            <div class="small border-start border-3 border-danger bg-danger-subtle px-2 py-1 mb-1">
                ${escapeHtml(m.text)} <span class="text-muted">${t('(found {pct}%)', { pct: Math.round(m.coverage * 100) })}</span>
            </div>`).join('');
    }

    const entries = ch.entries || [];
    if (entries.length) {
        html += `<div class="small fw-bold mt-2 mb-1">Generated lines (${entries.length})</div>
            <table class="table table-sm small mb-2">
                <tbody>
                    ${entries.map(e => `
                        <tr>
                            <td class="text-nowrap" style="width:1%;"><span class="badge ${e.speaker === 'NARRATOR' ? 'bg-secondary' : 'bg-primary'}">${escapeHtml(e.speaker || e.type || '?')}</span></td>
                            <td>${escapeHtml(e.text || '')}<div class="text-muted fst-italic" style="font-size:0.75rem;">${escapeHtml(e.instruct || '')}</div></td>
                        </tr>`).join('')}
                </tbody>
            </table>`;
    }

    html += `
        <details class="small">
            <summary class="text-muted">Original text of the chunk</summary>
            <div class="border rounded bg-body-tertiary p-2 mt-1" style="white-space:pre-wrap; max-height:300px; overflow-y:auto;">${escapeHtml(ch.source_text || '')}</div>
        </details>`;
    return html;
}

async function startScriptResume(chunks) {
    const body = { resume: true };
    if (chunks && chunks.length) body.chunks = chunks;
    if (!await confirmAudioLoss('Continue the generation? When it ends the Editor starts again from the new script.', false)) return;
    try {
        await API.post('/api/generate_script', body);
        pollLogs('script', 'script-logs');
        startScriptProgressPolling();
    } catch (e) {
        showToast('Could not start the generation: ' + e.message, 'error');
    }
}

async function resumeScriptGeneration() {
    await startScriptResume(null);
}

async function retryProblemChunks() {
    const data = spState.data;
    if (!data) return;
    const idx = data.chunks.filter(ch => ch.status === 'warning' || ch.status === 'failed').map(ch => ch.index);
    if (!idx.length) return;
    if (!await showConfirm(`Regenerate ${idx.length} chunks with problems (${idx.join(', ')})? The current lines of these chunks will be replaced.`)) return;
    await startScriptResume(idx);
}

async function regenerateScriptChunks(indices) {
    if (!await showConfirm(`Regenerate chunk ${indices.join(', ')} with the LLM? Its current lines will be replaced. When the generation ends the script is updated and the audio editor starts again from the new script.`)) return;
    await startScriptResume(indices);
}

async function stopScriptGeneration() {
    try {
        await API.post('/api/cancel_script', {});
        showToast('Stopping: the chunks generated so far stay saved.', 'info');
    } catch (e) {
        showToast('Could not stop the generation: ' + e.message, 'error');
    }
}

async function applyPartialScript() {
    const data = spState.data;
    if (!data) return;
    const c = data.counts;
    if (!await confirmAudioLoss(`Use the partial script (${c.done + c.warning}/${c.total} chunks) as the working script? The missing parts will not be in the audiobook until you generate them. The audio editor will start again from this script.`)) return;
    try {
        const res = await API.post('/api/script_progress/apply', {});
        const tbody = document.getElementById('chunks-table-body');
        if (tbody) tbody.innerHTML = '';
        chunkPage.current = 0;
        const miss = res.missing_chunks.length ? ' ' + t('Missing chunks: {0}.', [res.missing_chunks.join(', ')]) : '';
        showToast(`Partial script ready: ${res.entries} lines.${miss}`, res.missing_chunks.length ? 'warning' : 'success', 7000);
    } catch (e) {
        showToast('Could not use the partial script: ' + e.message, 'error');
    }
}

document.getElementById('btn-review-script').addEventListener('click', async () => {
    if (!await confirmAudioLoss('Review the script? When it ends the Editor starts again from the reviewed script.', false)) return;
    try {
        await API.post('/api/review_script', {});
        pollLogs('review', 'script-logs');
        startReviewProgressPolling();
    } catch (e) {
        showToast("Could not start the review: " + e.message, 'error');
    }
});

document.getElementById('btn-review-script-contextual').addEventListener('click', async () => {
    if (!await confirmAudioLoss('Review the script? When it ends the Editor starts again from the reviewed script.', false)) return;
    try {
        const rawWindow = parseInt(document.getElementById('review-context-window').value, 10);
        const windowSize = Number.isFinite(rawWindow) ? Math.max(1, Math.min(rawWindow, 12)) : 4;
        const result = await API.post('/api/review_script_contextual', { window_size: windowSize });
        const estimateEl = document.getElementById('review-context-estimate');
        if (estimateEl) {
            estimateEl.innerText = result.estimated_calls
                ? `Estimated LLM calls: ~${result.estimated_calls} for ${result.total_entries} lines, in batches of ${result.batch_size}.`
                : 'Contextual review started.';
        }
        pollLogs('review', 'script-logs');
        startReviewProgressPolling();
    } catch (e) {
        showToast("Could not start the contextual review: " + e.message, 'error');
    }
});

// --- Persona Generation ---
function toggleAdvancedPersonaOptions() {
    const advanced = document.getElementById('advanced-persona-toggle');
    const options = document.getElementById('advanced-persona-options');
    if (advanced && options) {
        options.style.display = advanced.checked ? 'flex' : 'none';
    }
}

async function generatePersonas() {
    const statusSpan = document.getElementById('persona-status');
    const cancelButton = document.getElementById('btn-cancel-personas');
    const advancedToggle = document.getElementById('advanced-persona-toggle');
    const batchInput = document.getElementById('persona-batch-size');
    const advanced = !!(advancedToggle && advancedToggle.checked);
    const batchSize = Math.max(1, Math.min(parseInt(batchInput?.value || '40', 10) || 40, 200));
    try {
        statusSpan.innerHTML = `<i class="fas fa-spinner fa-spin me-1"></i>${advanced ? 'Starting advanced mode...' : 'Starting...'}`;
        if (cancelButton) {
            cancelButton.style.display = '';
        }
        await API.post('/api/generate_personas', { advanced, batch_size: batchSize });
        pollPersonaStatus();
    } catch (e) {
        showToast('Could not start persona creation: ' + e.message, 'error');
        statusSpan.innerText = '';
        if (cancelButton) {
            cancelButton.style.display = 'none';
        }
    }
}

async function cancelPersonas() {
    try {
        await API.post('/api/cancel_persona', {});
        const statusSpan = document.getElementById('persona-status');
        if (statusSpan) {
            statusSpan.innerText = 'Cancelling...';
        }
    } catch (e) {
        showToast('Could not cancel persona creation: ' + e.message, 'error');
    }
}

async function pollPersonaStatus() {
    const logEl = document.getElementById('voices-logs');
    const statusSpan = document.getElementById('persona-status');
    const cancelButton = document.getElementById('btn-cancel-personas');
    const interval = setInterval(async () => {
        try {
            const status = await API.get('/api/status/persona');
            const advanced = !!(document.getElementById('advanced-persona-toggle')?.checked);
            statusSpan.innerText = status.running ? (advanced ? 'Advanced mode running...' : 'Running...') : 'Finished';
            if (cancelButton) {
                cancelButton.style.display = status.running ? '' : 'none';
            }
            if (logEl) {
                logEl.innerText = (status.logs || []).join('\n');
                logEl.scrollTop = logEl.scrollHeight;
            }

            if (!status.running) {
                clearInterval(interval);
                // Refresh voices and caches
                try { await loadVoices(); } catch (e) { /* ignore */ }
                try { window._designedVoicesCache = await API.get('/api/voice_design/list'); } catch (e) { }
                try { window._cloneVoicesCache = await API.get('/api/clone_voices/list'); } catch (e) { }
                showToast('Persona creation completed', 'success');
                statusSpan.innerText = '';
                if (cancelButton) {
                    cancelButton.style.display = 'none';
                }
            }
        } catch (e) {
            clearInterval(interval);
            showToast('Could not read the persona status: ' + e.message, 'error');
            statusSpan.innerText = '';
            if (cancelButton) {
                cancelButton.style.display = 'none';
            }
        }
    }, 1500);
}
