// Saved scripts and book series.

// ── Saved Scripts ──────────────────────────────────────

async function loadSavedScripts() {
    try {
        const res = await fetch('/api/scripts');
        const scripts = await res.json();
        const container = document.getElementById('saved-scripts-list');

        if (!scripts.length) {
            container.innerHTML = '<p class="text-muted mb-0">No saved scripts.</p>';
            return;
        }

        container.innerHTML = scripts.map(s => {
            const date = new Date(s.created * 1000).toLocaleDateString(I18N.locale, {
                month: 'short', day: 'numeric', year: 'numeric'
            });
            const voiceBadge = s.has_voice_config
                ? '<span class="badge bg-info ms-2" title="Includes the voice configuration">voices</span>'
                : '';
            return `
                <div class="d-flex align-items-center justify-content-between py-2 border-bottom">
                    <div>
                        <strong>${escapeHtml(s.name)}</strong>${voiceBadge}
                        <small class="text-muted ms-2">${date}</small>
                    </div>
                    <div>
                        <button class="btn btn-sm btn-outline-success me-1" onclick='loadScript(${escapeHtml(JSON.stringify(s.name))})'><i class="fas fa-upload me-1"></i>Upload</button>
                        <button class="btn btn-sm btn-outline-danger" onclick='deleteScript(${escapeHtml(JSON.stringify(s.name))})'><i class="fas fa-trash"></i></button>
                    </div>
                </div>`;
        }).join('');
    } catch (e) {
        console.error('Failed to load saved scripts:', e);
    }
}

async function saveScript() {
    const nameInput = document.getElementById('save-script-name');
    const name = nameInput.value.trim();
    if (!name) {
        showToast('Enter a name for the script.', 'warning');
        return;
    }
    try {
        const res = await fetch('/api/scripts/save', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({name})
        });
        if (!res.ok) {
            const err = await res.json();
            showToast(err.detail || 'Could not save the script.', 'error');
            return;
        }
        nameInput.value = '';
        loadSavedScripts();
    } catch (e) {
        showToast('Error saving the script: ' + e.message, 'error');
    }
}

async function loadScript(name) {
    if (!await confirmAudioLoss(`Load "${name}"? The current script and chunks will be replaced.`)) return;
    try {
        const res = await fetch('/api/scripts/load', {
            method: 'POST',
            headers: {'Content-Type': 'application/json'},
            body: JSON.stringify({name})
        });
        if (!res.ok) {
            const err = await res.json();
            showToast(err.detail || 'Could not load the script.', 'error');
            return;
        }
        const loaded = await res.json();
        showToast(loaded.series
            ? t('Script "{name}" loaded with the voices of the series "{series}".', {name, series: loaded.series})
            : `Script "${name}" loaded.`, 'success');
        chunkPage.current = 0;
        await loadChunks(true);
        await loadVoices();
        loadSavedScripts();
        resetDesignerForm();
        loadDesignedVoices();
    } catch (e) {
        showToast('Error loading the script: ' + e.message, 'error');
    }
}

async function deleteScript(name) {
    if (!await showConfirm(`Delete the saved script "${name}"? This cannot be undone.`)) return;
    try {
        const res = await fetch(`/api/scripts/${encodeURIComponent(name)}`, {method: 'DELETE'});
        if (!res.ok) {
            const err = await res.json();
            showToast(err.detail || 'Could not delete the script.', 'error');
            return;
        }
        loadSavedScripts();
    } catch (e) {
        showToast('Error deleting the script: ' + e.message, 'error');
    }
}

// ── Book series ─────────────────────────────────────────

let seriesState = { list: [], active: null, current: null, cast: null };

async function refreshSeriesBanner() {
    try {
        const data = await API.get('/api/series');
        seriesState.list = data.series;
        seriesState.active = data.active;
    } catch (e) {
        console.error('Series list error', e);
        return;
    }
    const banner = document.getElementById('series-banner');
    if (seriesState.active) {
        document.getElementById('series-banner-name').textContent = seriesState.active.name;
        banner.style.setProperty('display', 'flex', 'important');
    } else {
        banner.style.setProperty('display', 'none', 'important');
    }
}

async function loadSeriesTab() {
    await refreshSeriesBanner();
    const select = document.getElementById('series-select');
    const list = seriesState.list;
    if (!seriesState.current || !list.some(s => s.id === seriesState.current)) {
        seriesState.current = seriesState.active ? seriesState.active.series : (list[0] ? list[0].id : null);
    }
    select.innerHTML = list.map(s => `<option value="${escapeHtml(s.id)}" data-no-i18n ${s.id === seriesState.current ? 'selected' : ''}>${escapeHtml(s.name)}</option>`).join('');
    await seriesSelect(seriesState.current || '');
}

async function seriesSelect(id) {
    seriesState.current = id || null;
    document.getElementById('series-picker').style.display = id ? '' : 'none';
    document.getElementById('series-detail').style.display = id ? '' : 'none';
    if (!id) return;
    try {
        const [cast, scripts] = await Promise.all([
            API.get(`/api/series/${encodeURIComponent(id)}/cast`),
            API.get('/api/scripts'),
        ]);
        seriesState.cast = cast;
        renderSeriesBooks(cast.series, scripts);
        renderSeriesCast();
    } catch (e) {
        showToast(tm(e.message), 'error');
    }
}

// Number and note of a step: done, the one to do now, or for later
function seriesStep(number, state, note) {
    const card = document.getElementById(`series-step-${number}`);
    card.classList.toggle('is-done', state === 'done');
    card.classList.toggle('is-now', state === 'now');
    card.querySelector('.series-step-number').innerHTML = state === 'done' ? '<i class="fas fa-check"></i>' : number;
    card.querySelector('.series-step-state').textContent = note;
}

const seriesMissingVoices = () => seriesState.cast.characters.filter(c => !c.voice && !c.alias_of).length;

function renderSeriesBooks(series, scripts) {
    const { characters } = seriesState.cast;
    const books = series.books;
    const editing = !!seriesState.active;
    const missing = books.length ? seriesMissingVoices() : 0;
    const booksReady = books.length > 0 && !series.missing_books.length;
    seriesStep(1, booksReady ? 'done' : 'now', books.length ? t('Books: {count}', { count: books.length }) : '');
    seriesStep(2, !booksReady ? '' : editing || missing ? 'now' : 'done',
        editing ? t('Voices open now') : missing ? t('Without a voice: {count}', { count: missing }) : '');
    seriesStep(3, booksReady && !editing && !missing ? 'now' : '', '');

    document.getElementById('series-books').innerHTML = books.map((b, i) => {
        const mine = characters.filter(c => c.lines[b]);
        const lines = mine.reduce((sum, c) => sum + c.lines[b], 0);
        return `
            <div class="d-flex align-items-center justify-content-between gap-2 py-2 border-bottom">
                <div>
                    <span class="badge bg-secondary me-2">${i + 1}</span>
                    <strong data-no-i18n>${escapeHtml(b)}</strong>
                    ${series.missing_books.includes(b)
                        ? `<span class="badge bg-danger ms-2">${escapeHtml(t('saved script not found'))}</span>`
                        : `<span class="text-muted small ms-2">${escapeHtml(t('{characters} characters, {lines} lines', { characters: mine.length, lines }))}</span>`}
                </div>
                <div class="btn-group btn-group-sm">
                    <button class="btn btn-outline-secondary" title="Move up" ${i === 0 ? 'disabled' : ''} onclick="seriesMoveBook(${i}, -1)"><i class="fas fa-arrow-up"></i></button>
                    <button class="btn btn-outline-secondary" title="Move down" ${i === books.length - 1 ? 'disabled' : ''} onclick="seriesMoveBook(${i}, 1)"><i class="fas fa-arrow-down"></i></button>
                    <button class="btn btn-outline-danger" title="Remove from the series (the saved script is kept)" onclick="seriesRemoveBook(${i})"><i class="fas fa-xmark"></i></button>
                </div>
            </div>`;
    }).join('');

    const available = scripts.map(s => s.name).filter(n => !books.includes(n));
    document.getElementById('series-add-saved').innerHTML = available.length
        ? available.map(n => `<option value="${escapeHtml(n)}" data-no-i18n>${escapeHtml(n)}</option>`).join('')
        : `<option value="">${escapeHtml(t('No other saved scripts'))}</option>`;
    document.getElementById('series-add-saved-btn').disabled = !available.length;
    // The open script is already a book of the series, or it is the whole series
    document.getElementById('series-add-current').style.display = editing || seriesState.cast.open_book ? 'none' : '';

    const openBtn = document.getElementById('series-open-btn');
    openBtn.disabled = !booksReady;
    openBtn.querySelector('span').textContent = editing ? t('Go to the Voices tab') : t('Choose the voices');
    renderSeriesOpenBooks(series, editing);
}

// Step 3: one row per book, with the open one marked
function renderSeriesOpenBooks(series, editing) {
    const container = document.getElementById('series-open-books');
    if (!series.books.length) {
        container.innerHTML = `<p class="text-muted mb-0">${escapeHtml(t('First add the books.'))}</p>`;
        return;
    }
    const { open_book: openBook, audio_lines: audioLines } = seriesState.cast;
    const rows = series.books.map((b, i) => {
        const open = b === openBook;
        const button = open
            ? `<button class="btn btn-sm btn-success" onclick="seriesShowTab('editor')"><i class="fas fa-arrow-right me-1"></i>${escapeHtml(t('Go to the Editor'))}</button>`
            : `<button class="btn btn-sm btn-outline-success" ${editing || series.missing_books.includes(b) ? 'disabled' : ''} onclick="seriesLoadBook(seriesState.cast.series.books[${i}])"><i class="fas fa-book-open me-1"></i>${escapeHtml(t('Open this book'))}</button>`;
        return `
            <div class="d-flex align-items-center justify-content-between gap-2 py-2 border-bottom">
                <div><span class="badge bg-secondary me-2">${i + 1}</span><strong data-no-i18n>${escapeHtml(b)}</strong>
                    ${open ? `<span class="badge bg-success ms-2">${escapeHtml(t('Open now'))}</span>
                    <span class="text-muted small ms-2">${escapeHtml(t('Lines with audio: {count}', { count: audioLines }))}</span>` : ''}</div>
                ${button}
            </div>`;
    }).join('');
    container.innerHTML = rows + (editing
        ? `<div class="form-text">${escapeHtml(t('First close the voices of the series, with the buttons at the top of the page.'))}</div>` : '');
}

function seriesVoiceLabel(v) {
    if (!v) return `<span class="badge bg-warning text-dark">${escapeHtml(t('no voice'))}</span>`;
    const base = p => String(p || '').split(/[\\/]/).pop();
    let label;
    if (v.type === 'clone' && v.actor) label = `<i class="fas fa-microphone-lines me-1"></i>${escapeHtml(v.actor)} / ${escapeHtml(v.actor_voice || '')}`;
    else if (v.type === 'clone') label = `<i class="fas fa-clone me-1"></i>${escapeHtml(base(v.ref_audio) || t('clone'))}`;
    else if (v.type === 'lora') label = `<i class="fas fa-brain me-1"></i>${escapeHtml(v.adapter_id || 'LoRA')}`;
    else if (v.type === 'design') label = `<i class="fas fa-palette me-1"></i>${escapeHtml(t('designed voice'))}`;
    else label = `<i class="fas fa-user me-1"></i>${escapeHtml(v.voice || '')}`;
    return `<span data-no-i18n>${label}</span>`;
}

function renderSeriesCast() {
    const cast = seriesState.cast;
    const container = document.getElementById('series-cast');
    if (!cast) { container.innerHTML = ''; return; }
    const books = cast.series.books;
    const onlyMissing = document.getElementById('series-only-missing').checked;
    const chars = cast.characters.filter(c => !onlyMissing || (!c.voice && !c.alias_of));
    const voiced = cast.characters.length - seriesMissingVoices();
    document.getElementById('series-cast-bar').style.width = `${cast.characters.length ? voiced / cast.characters.length * 100 : 0}%`;
    document.getElementById('series-cast-count').textContent =
        t('{voiced} of {total} characters with a voice', {voiced, total: cast.characters.length});
    if (!cast.characters.length) {
        container.innerHTML = `<p class="text-muted mb-0">${escapeHtml(t('Add the books to see their characters.'))}</p>`;
        return;
    }
    const head = books.map((b, i) => `<th class="text-end" title="${escapeHtml(b)}" data-no-i18n>${i + 1}</th>`).join('');
    const rows = chars.map(c => `
        <tr>
            <td data-no-i18n><strong>${escapeHtml(c.name)}</strong>${c.alias_of ? ` <span class="text-muted small">→ ${escapeHtml(c.alias_of)}</span>` : ''}</td>
            ${books.map(b => `<td class="text-end ${c.lines[b] ? '' : 'text-muted'}">${c.lines[b] || '–'}</td>`).join('')}
            <td class="text-end fw-semibold">${c.total}</td>
            <td>${c.alias_of && !c.voice ? `<span class="text-muted small">${escapeHtml(t('same voice as {name}', {name: c.alias_of}))}</span>` : seriesVoiceLabel(c.voice)}</td>
        </tr>`).join('');
    container.innerHTML = `
        <table class="table table-sm table-hover align-middle mb-0">
            <thead><tr><th>Character</th>${head}<th class="text-end">Lines</th><th>Voice</th></tr></thead>
            <tbody>${rows || `<tr><td colspan="${books.length + 3}" class="text-muted">${escapeHtml(t('Every character has a voice.'))}</td></tr>`}</tbody>
        </table>
        <div class="form-text">${escapeHtml(t('The numbered columns are the lines of each book, in the order of the list above.'))}</div>`;
}

async function seriesCreate() {
    const input = document.getElementById('series-new-name');
    const name = input.value.trim();
    if (!name) { showToast('Enter a name for the series.', 'warning'); return; }
    try {
        const res = await API.post('/api/series', {name});
        input.value = '';
        seriesState.current = res.id;
        await loadSeriesTab();
    } catch (e) {
        showToast(tm(e.message), 'error');
    }
}

async function seriesDelete() {
    const s = seriesState.list.find(x => x.id === seriesState.current);
    if (!s) return;
    if (!await showConfirm(t('Delete the series "{name}"? The saved scripts of its books are kept.', {name: s.name}))) return;
    try {
        const res = await fetch(`/api/series/${encodeURIComponent(s.id)}`, {method: 'DELETE'});
        await API._handleError(res);
        seriesState.current = null;
        await loadSeriesTab();
    } catch (e) {
        showToast(tm(e.message), 'error');
    }
}

async function seriesSetBooks(books) {
    try {
        await API.post(`/api/series/${encodeURIComponent(seriesState.current)}/books`, {books});
        await loadSeriesTab();
    } catch (e) {
        showToast(tm(e.message), 'error');
    }
}

function seriesMoveBook(i, delta) {
    const books = [...seriesState.cast.series.books];
    const j = i + delta;
    if (j < 0 || j >= books.length) return;
    [books[i], books[j]] = [books[j], books[i]];
    seriesSetBooks(books);
}

async function seriesRemoveBook(i) {
    const books = [...seriesState.cast.series.books];
    if (!await showConfirm(t('Remove "{name}" from the series? The saved script is kept.', {name: books[i]}))) return;
    books.splice(i, 1);
    seriesSetBooks(books);
}

function seriesAddSaved() {
    const name = document.getElementById('series-add-saved').value;
    if (!name) return;
    seriesSetBooks([...seriesState.cast.series.books, name]);
}

async function seriesAddCurrent() {
    const input = document.getElementById('series-add-current-name');
    const name = input.value.trim();
    if (!name) { showToast('Enter a name for the script.', 'warning'); return; }
    try {
        await API.post(`/api/series/${encodeURIComponent(seriesState.current)}/add_current`, {name});
        input.value = '';
        loadSavedScripts();
        await loadSeriesTab();
    } catch (e) {
        showToast(tm(e.message), 'error');
    }
}

function seriesShowTab(tab) {
    const link = document.querySelector(`.nav-link[data-tab="${tab}"]`);
    if (link) link.click();
}

async function seriesOpenCast() {
    if (seriesState.active) { seriesShowTab('voices'); return; }
    const s = seriesState.list.find(x => x.id === seriesState.current);
    if (!s) return;
    if (!await showConfirm(t('Open the voices of the series "{name}"? The current script, its voices and the Editor chunks are set aside and come back when you close the series voices.', {name: s.name}))) return;
    try {
        const res = await API.post(`/api/series/${encodeURIComponent(s.id)}/open_cast`, {});
        showToast(t('{lines} lines from {books} books loaded in the Voices tab.', {lines: res.lines, books: res.books}), 'success');
        await refreshSeriesBanner();
        seriesShowTab('voices');
    } catch (e) {
        showToast(tm(e.message), 'error');
    }
}

async function seriesSaveCast(andClose) {
    try {
        const res = await API.post('/api/series/save_cast', {});
        showToast(t('Series voices saved: {voices} voices copied into {books} books.', {voices: res.voices, books: res.books.length}), 'success');
        if (andClose) await seriesCloseCast(true);
        else await refreshSeriesBanner();
    } catch (e) {
        showToast(tm(e.message), 'error');
    }
}

async function seriesCloseCast(alreadySaved) {
    if (!alreadySaved && !await showConfirm('Close the series voices without saving? The changes made since the last save are lost.')) return;
    try {
        const res = await API.post('/api/series/close_cast', {});
        if (res.book_updated) {
            showToast(t('The book "{name}" is back, with the voices of the series.', {name: res.book_updated}), 'success');
        } else {
            showToast('The script that was open before is back.', 'success');
        }
        await refreshSeriesBanner();
        chunkPage.current = 0;
        await loadChunks(true);
        await loadVoices();
        if (document.getElementById('series-tab').style.display !== 'none') await loadSeriesTab();
    } catch (e) {
        showToast(tm(e.message), 'error');
    }
}

async function seriesLoadBook(book) {
    if (!await confirmAudioLoss(t('Open "{name}" with the voices of the series? It takes the place of the script open now.', {name: book}))) return;
    try {
        await API.post(`/api/series/${encodeURIComponent(seriesState.current)}/load_book`, {book});
        showToast(t('Script "{name}" loaded with the voices of the series "{series}".',
            {name: book, series: (seriesState.list.find(x => x.id === seriesState.current) || {}).name || ''}), 'success');
        chunkPage.current = 0;
        await loadChunks(true);
        await loadVoices();
        seriesShowTab('editor');
    } catch (e) {
        showToast(tm(e.message), 'error');
    }
}
