// Dataset tab.

// ── Dataset Builder ──────────────────────────────────────

// In-memory row data: [{emotion, text, status, audio_url}, ...]
let dsbRows = [];
let dsbPolling = null;
let dsbBatchRunning = false;
let dsbSaveMetaTimer = null;
let dsbSaveRowsTimer = null;
let dsbCurrentProject = '';

// Clean up legacy localStorage
localStorage.removeItem('alexandria-dsb-form');

async function dsbLoadProjects(selectName) {
    try {
        const projects = await API.get('/api/dataset_builder/list');
        const select = document.getElementById('dsb-project-select');
        select.innerHTML = '<option value="">-- Select project --</option>' +
            projects.map(p => `<option value="${escapeHtml(p.name)}">${escapeHtml(p.name)} (${p.done_count}/${p.sample_count})</option>`).join('');
        if (selectName) {
            select.value = selectName;
            dsbOnProjectChange();
        }
    } catch (e) { console.error('Failed to load projects:', e); }
}

window.dsbOnProjectChange = async () => {
    const name = document.getElementById('dsb-project-select').value;
    const formArea = document.getElementById('dsb-form-area');
    const deleteBtn = document.getElementById('dsb-btn-delete-project');
    if (!name) {
        dsbCurrentProject = '';
        formArea.style.display = 'none';
        deleteBtn.style.display = 'none';
        dsbRows = [];
        dsbRenderTable();
        return;
    }
    dsbCurrentProject = name;
    formArea.style.display = '';
    deleteBtn.style.display = '';
    await dsbLoadProject(name);
};

async function dsbLoadProject(name) {
    try {
        const result = await API.get(`/api/dataset_builder/status/${encodeURIComponent(name)}`);
        document.getElementById('dsb-description').value = result.description || '';
        document.getElementById('dsb-global-seed').value = result.global_seed || '';
        dsbRows = (result.samples || []).map(s => ({
            emotion: s.emotion || s.description || '',
            text: s.text || '',
            seed: s.seed ?? '',
            status: s.status || 'pending',
            audio_url: s.audio_url || null,
        }));
        if (dsbRows.length === 0) dsbAddRow();
        dsbRenderTable();
        // Resume polling if batch is running
        if (result.running) {
            dsbBatchRunning = true;
            dsbStartPolling(name);
            document.getElementById('dsb-btn-gen-all').style.display = 'none';
            document.getElementById('dsb-btn-regen-all').style.display = 'none';
            document.getElementById('dsb-btn-cancel').style.display = '';
        }
    } catch (e) {
        dsbRows = [];
        dsbAddRow();
    }
}

window.dsbCreateProject = async () => {
    const name = prompt('Dataset name:');
    if (!name || !name.trim()) return;
    try {
        const result = await API.post('/api/dataset_builder/create', { name: name.trim() });
        await dsbLoadProjects(result.name);
    } catch (e) {
        showToast('Could not create the project: ' + e.message, 'error');
    }
};

window.dsbDeleteProject = async () => {
    if (!dsbCurrentProject) return;
    if (!await showConfirm(`Delete the project "${dsbCurrentProject}" and all its samples?`)) return;
    try {
        await fetch(`/api/dataset_builder/${encodeURIComponent(dsbCurrentProject)}`, { method: 'DELETE' });
        dsbCurrentProject = '';
        document.getElementById('dsb-form-area').style.display = 'none';
        document.getElementById('dsb-btn-delete-project').style.display = 'none';
        dsbRows = [];
        dsbRenderTable();
        await dsbLoadProjects();
    } catch (e) {
        showToast('Delete failed: ' + e.message, 'error');
    }
};

function dsbSaveForm() {
    if (!dsbCurrentProject) return;
    clearTimeout(dsbSaveMetaTimer);
    dsbSaveMetaTimer = setTimeout(async () => {
        try {
            await API.post('/api/dataset_builder/update_meta', {
                name: dsbCurrentProject,
                description: document.getElementById('dsb-description').value,
                global_seed: document.getElementById('dsb-global-seed').value,
            });
        } catch (e) { console.error('Failed to save meta:', e); }
    }, 500);
}

function dsbSaveRows() {
    if (!dsbCurrentProject) return;
    clearTimeout(dsbSaveRowsTimer);
    dsbSaveRowsTimer = setTimeout(async () => {
        try {
            await API.post('/api/dataset_builder/update_rows', {
                name: dsbCurrentProject,
                rows: dsbRows.map(r => ({ emotion: r.emotion || '', text: (r.text || '').trim(), seed: r.seed ?? '' })),
            });
        } catch (e) { console.error('Failed to save rows:', e); }
    }, 500);
}

function dsbAddRow(emotion = '', text = '', seed = '') {
    dsbRows.push({ emotion, text, seed, status: 'pending', audio_url: null });
    dsbRenderTable();
    dsbSaveRows();
    // Focus the new emotion field
    setTimeout(() => {
        const rows = document.querySelectorAll('#dsb-table-body tr');
        const last = rows[rows.length - 1];
        if (last) last.querySelector('input')?.focus();
    }, 50);
}

function dsbRemoveRow(index) {
    dsbRows.splice(index, 1);
    dsbRenderTable();
    dsbSaveRows();
    dsbUpdateRefDropdown();
}

function dsbBuildRowHtml(row, i) {
    const statusColor = row.status === 'done' ? 'success' :
                        row.status === 'generating' ? 'warning' :
                        row.status === 'error' ? 'danger' : 'secondary';
    const statusLabel = statusText(row.status || 'pending');

    let actionHtml = '';
    if (row.status === 'generating') {
        actionHtml = '<div class="progress" style="width:80px;height:20px;"><div class="progress-bar progress-bar-striped progress-bar-animated bg-warning" style="width:100%"></div></div>';
    } else {
        const genLabel = row.status === 'done' ? '<i class="fas fa-redo"></i>' : '<i class="fas fa-play"></i>';
        actionHtml = `<button class="btn btn-sm btn-primary" onclick="dsbGenSample(${i})" title="${row.status === 'done' ? 'Regenerate' : 'Generate'}">${genLabel}</button>`;
    }

    let audioHtml = '';
    if (row.status === 'done' && row.audio_url) {
        audioHtml = `<audio controls src="${escapeHtml(row.audio_url)}" style="width:180px;height:28px;" onplay="dsbStopOthers(${i})"></audio>`;
    }

    return `<tr data-dsb-idx="${i}" data-dsb-status="${row.status || 'pending'}" data-dsb-audio="${escapeHtml(row.audio_url || '')}" class="${row.status === 'generating' ? 'table-info' : ''}">
        <td class="text-center align-middle">${i + 1}</td>
        <td><input type="text" class="form-control form-control-sm" value="${escapeHtml(row.emotion || '')}" onchange="dsbUpdateRow(${i}, 'emotion', this.value)" placeholder="in English, e.g. Savagely sarcastic"></td>
        <td><textarea class="form-control form-control-sm" rows="2" onchange="dsbUpdateRow(${i}, 'text', this.value)" placeholder="Sample text...">${escapeHtml(row.text || '')}</textarea></td>
        <td><input type="number" class="form-control form-control-sm" value="${escapeHtml(row.seed ?? '')}" onchange="dsbUpdateRow(${i}, 'seed', this.value)" placeholder="-" style="width:65px;" min="-1"></td>
        <td class="text-center align-middle"><span class="badge bg-${statusColor}">${statusLabel}</span></td>
        <td class="align-middle">
            <div class="d-flex align-items-center gap-1">
                ${actionHtml}
                ${audioHtml}
                <button class="btn btn-sm btn-outline-danger ms-auto" onclick="dsbRemoveRow(${i})" title="Delete row"><i class="fas fa-trash"></i></button>
            </div>
        </td>
    </tr>`;
}

function dsbRenderTable(changedIndices) {
    const tbody = document.getElementById('dsb-table-body');

    // Full rebuild if no specific indices or row count changed
    if (!changedIndices || tbody.children.length !== dsbRows.length) {
        tbody.innerHTML = dsbRows.map((row, i) => dsbBuildRowHtml(row, i)).join('');
        dsbUpdateProgress();
        return;
    }

    // Targeted update: only re-render changed rows
    for (const i of changedIndices) {
        const existing = tbody.children[i];
        if (!existing) continue;
        const row = dsbRows[i];
        const oldStatus = existing.getAttribute('data-dsb-status');
        const oldAudio = existing.getAttribute('data-dsb-audio');
        if (oldStatus === (row.status || 'pending') && oldAudio === (row.audio_url || '')) continue;
        const temp = document.createElement('tbody');
        temp.innerHTML = dsbBuildRowHtml(row, i);
        existing.replaceWith(temp.firstElementChild);
    }
    dsbUpdateProgress();
}

window.dsbUpdateRow = (index, field, value) => {
    if (dsbRows[index]) {
        dsbRows[index][field] = value;
        dsbSaveRows();
    }
};

window.dsbStopOthers = (index) => {
    document.querySelectorAll('#dsb-table-body audio').forEach(audio => {
        const row = audio.closest('tr');
        if (row && parseInt(row.getAttribute('data-dsb-idx')) !== index) audio.pause();
    });
};

let dsbLastDoneCount = -1;

function dsbUpdateProgress() {
    const done = dsbRows.filter(r => r.status === 'done').length;
    const total = dsbRows.length;
    const pct = total > 0 ? Math.round((done / total) * 100) : 0;
    const wrap = document.getElementById('dsb-progress-wrap');
    const bar = document.getElementById('dsb-progress-bar');
    if (done > 0 || dsbBatchRunning) {
        wrap.style.display = '';
        bar.style.width = pct + '%';
        bar.innerText = `${pct}% (${done}/${total})`;
    } else {
        wrap.style.display = 'none';
    }
    // Only rebuild dropdown when done count actually changes
    if (done !== dsbLastDoneCount) {
        dsbLastDoneCount = done;
        dsbUpdateRefDropdown();
    }
}

function dsbUpdateRefDropdown() {
    const select = document.getElementById('dsb-ref-select');
    const doneSamples = dsbRows.map((r, i) => ({ index: i, row: r })).filter(x => x.row.status === 'done');
    select.innerHTML = doneSamples.length === 0
        ? '<option value="0">No completed samples yet</option>'
        : doneSamples.map(x => `<option value="${x.index}">${x.index + 1}. ${escapeHtml((x.row.emotion || 'neutral').substring(0, 30))} - "${escapeHtml((x.row.text || '').substring(0, 40))}..."</option>`).join('');
}

// Single sample generation
window.dsbGenSample = async (index) => {
    const name = dsbCurrentProject;
    const rootDesc = document.getElementById('dsb-description').value.trim();
    if (!name) { showToast('Select or create a project first.', 'warning'); return; }
    if (!rootDesc) { showToast('Enter the base voice description first.', 'warning'); return; }

    const row = dsbRows[index];
    if (!row || !row.text.trim()) { showToast('This row has no text.', 'warning'); return; }

    const emotion = row.emotion.trim();
    const description = emotion ? `${rootDesc}, ${emotion}` : rootDesc;

    // Resolve seed: per-line > global > random
    const globalSeed = parseInt(document.getElementById('dsb-global-seed').value);
    const lineSeed = row.seed !== '' ? parseInt(row.seed) : NaN;
    const seed = !isNaN(lineSeed) && lineSeed >= 0 ? lineSeed : (!isNaN(globalSeed) && globalSeed >= 0 ? globalSeed : -1);

    // Optimistic UI
    dsbRows[index].status = 'generating';
    dsbRenderTable([index]);

    try {
        const result = await API.post('/api/dataset_builder/generate_sample', {
            description,
            text: row.text.trim(),
            dataset_name: name,
            sample_index: index,
            seed,
        });
        dsbRows[index].status = 'done';
        dsbRows[index].audio_url = result.audio_url;
    } catch (e) {
        dsbRows[index].status = 'error';
        console.error('Sample generation failed:', e);
    }
    dsbRenderTable([index]);
};

// Batch generation
window.dsbGenerateAll = async (regenAll = false) => {
    const name = dsbCurrentProject;
    const rootDesc = document.getElementById('dsb-description').value.trim();
    if (!name) { showToast('Select or create a project first.', 'warning'); return; }
    if (!rootDesc) { showToast('Enter the base voice description first.', 'warning'); return; }

    const samples = dsbRows.filter(r => r.text.trim());
    if (samples.length === 0) { showToast('Add at least one sample with text.', 'warning'); return; }

    const indices = regenAll
        ? dsbRows.map((_, i) => i).filter(i => dsbRows[i].text.trim())
        : dsbRows.map((r, i) => i).filter(i => dsbRows[i].text.trim() && dsbRows[i].status !== 'done');

    if (indices.length === 0) { showToast('All samples have been generated already.', 'warning'); return; }
    if (regenAll && !await showConfirm(`Regenerate all ${indices.length} samples?`)) return;

    // Mark as generating
    indices.forEach(i => { dsbRows[i].status = 'generating'; });
    dsbRenderTable();
    dsbBatchRunning = true;
    document.getElementById('dsb-btn-gen-all').style.display = 'none';
    document.getElementById('dsb-btn-regen-all').style.display = 'none';
    document.getElementById('dsb-btn-cancel').style.display = '';
    document.getElementById('dsb-logs').style.display = '';

    const globalSeed = parseInt(document.getElementById('dsb-global-seed').value);
    const perSeeds = dsbRows.map(r => r.seed !== '' && r.seed !== undefined ? parseInt(r.seed) : -1);

    try {
        await API.post('/api/dataset_builder/generate_batch', {
            name,
            description: rootDesc,
            samples: dsbRows.map(r => ({ emotion: r.emotion || '', text: r.text || '' })),
            indices,
            global_seed: !isNaN(globalSeed) && globalSeed >= 0 ? globalSeed : -1,
            seeds: perSeeds,
        });

        // Start polling
        dsbStartPolling(name);
    } catch (e) {
        showToast('Generation failed: ' + e.message, 'error');
        dsbStopBatch();
    }
};

function dsbStartPolling(name) {
    if (dsbPolling) clearInterval(dsbPolling);
    dsbPolling = setInterval(() => dsbPollStatus(name), 2000);
}

async function dsbPollStatus(name, silent = false) {
    try {
        const result = await API.get(`/api/dataset_builder/status/${encodeURIComponent(name)}`);
        const serverSamples = result.samples || [];

        // Merge server state into local rows, creating missing rows
        const changed = [];
        let added = false;
        serverSamples.forEach((s, i) => {
            if (i < dsbRows.length) {
                const oldStatus = dsbRows[i].status;
                const oldAudio = dsbRows[i].audio_url;
                if (s.status) dsbRows[i].status = s.status;
                if (s.audio_url) dsbRows[i].audio_url = s.audio_url;
                if (dsbRows[i].status !== oldStatus || dsbRows[i].audio_url !== oldAudio) changed.push(i);
            } else {
                dsbRows.push({
                    emotion: s.description || '',
                    text: s.text || '',
                    seed: s.seed ?? '',
                    status: s.status || 'pending',
                    audio_url: s.audio_url || null
                });
                added = true;
            }
        });

        if (added) {
            dsbRenderTable();
        } else if (changed.length > 0) {
            dsbRenderTable(changed);
        }

        // Update logs
        if (result.logs && result.logs.length > 0) {
            const logsEl = document.getElementById('dsb-logs');
            logsEl.style.display = '';
            logsEl.innerText = result.logs.join('\n');
            logsEl.scrollTop = logsEl.scrollHeight;
        }

        // Resume polling if server is still running (e.g. after page reload)
        if (result.running && !dsbBatchRunning) {
            dsbBatchRunning = true;
            dsbStartPolling(name);
            document.getElementById('dsb-btn-gen-all').style.display = 'none';
            document.getElementById('dsb-btn-regen-all').style.display = 'none';
            document.getElementById('dsb-btn-cancel').style.display = '';
        }

        // Check if batch is done
        if (!result.running && dsbBatchRunning) {
            dsbStopBatch();
        }

        // If not running and this was a one-time check, stop polling
        if (!result.running && silent && dsbPolling) {
            clearInterval(dsbPolling);
            dsbPolling = null;
        }
    } catch (e) {
        if (!silent) console.error('Poll error:', e);
        // Status endpoint may 404 if no state.json yet — ignore silently
        if (silent && dsbPolling) {
            clearInterval(dsbPolling);
            dsbPolling = null;
        }
    }
}

function dsbStopBatch() {
    dsbBatchRunning = false;
    if (dsbPolling) { clearInterval(dsbPolling); dsbPolling = null; }
    document.getElementById('dsb-btn-gen-all').style.display = '';
    document.getElementById('dsb-btn-regen-all').style.display = '';
    document.getElementById('dsb-btn-cancel').style.display = 'none';
    dsbRenderTable();
}

window.dsbCancel = async () => {
    try {
        await API.post('/api/dataset_builder/cancel', {});
    } catch (e) { console.error('Cancel error:', e); }
};

// Import / Export
window.dsbImport = (event) => {
    const file = event.target.files[0];
    if (!file) return;
    const reader = new FileReader();
    reader.onload = (e) => {
        try {
            const data = JSON.parse(e.target.result);
            if (!Array.isArray(data)) throw new Error('A JSON array is required');
            dsbRows = data.map(item => ({
                emotion: item.emotion || item.instruct || '',
                text: item.text || '',
                seed: item.seed ?? '',
                status: 'pending',
                audio_url: null,
            }));
            dsbRenderTable();
            dsbSaveRows();
        } catch (err) {
            showToast('Import failed: ' + err.message, 'error');
        }
    };
    reader.readAsText(file);
    event.target.value = '';  // reset file input
};

window.dsbExport = () => {
    const data = dsbRows.map(r => {
        const entry = { emotion: r.emotion, text: r.text };
        if (r.seed !== '' && r.seed !== undefined) entry.seed = parseInt(r.seed);
        return entry;
    });
    const blob = new Blob([JSON.stringify(data, null, 2)], { type: 'application/json' });
    const url = URL.createObjectURL(blob);
    const a = document.createElement('a');
    a.href = url;
    const name = dsbCurrentProject || 'dataset';
    a.download = `${name}_script.json`;
    a.click();
    URL.revokeObjectURL(url);
};

// Save as training dataset
window.dsbSave = async () => {
    const name = dsbCurrentProject;
    if (!name) { showToast('Select or create a project first.', 'warning'); return; }

    const doneSamples = dsbRows.filter(r => r.status === 'done');
    if (doneSamples.length === 0) { showToast('No completed samples to save. Generate some first.', 'warning'); return; }

    const refIdx = parseInt(document.getElementById('dsb-ref-select').value) || 0;

    if (!await showConfirm(`Save "${name}" as a training dataset with ${doneSamples.length} samples?`)) return;

    const statusEl = document.getElementById('dsb-save-status');
    statusEl.innerHTML = '<i class="fas fa-spinner fa-spin me-1"></i>Saving...';

    try {
        const result = await API.post('/api/dataset_builder/save', {
            name,
            ref_index: refIdx,
        });
        statusEl.innerHTML = `<span class="text-success"><i class="fas fa-check me-1"></i>Saved! ${result.sample_count} samples.</span>`;
    } catch (e) {
        statusEl.innerHTML = `<span class="text-danger">Saving failed: ${escapeHtml(e.message)}</span>`;
    }
};

// Persist on input changes
document.getElementById('dsb-description')?.addEventListener('input', dsbSaveForm);
document.getElementById('dsb-global-seed')?.addEventListener('input', dsbSaveForm);
