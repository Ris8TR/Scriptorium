// Voices tab: voice cards, voice actors, automatic casting.

// --- Voices Tab ---
const AVAILABLE_VOICES = ["Aiden", "Dylan", "Eric", "Ono_anna", "Ryan", "Serena", "Sohee", "Uncle_fu", "Vivian"];

function createVoiceCard(voice, index) {
    const config = voice.config || {};
    const voiceType = config.actor ? 'actor' : (config.type || 'custom');

    return `
        <div class="card voice-card mb-3" data-voice="${escapeHtml(voice.name)}">
            <div class="card-body">
                <div class="row">
                    <div class="col-md-3">
                        <h5 class="card-title">${escapeHtml(voice.name)} ${config.alias_of ? `<span class="badge bg-info ms-2" title="Alias of ${escapeHtml(config.alias_of)}">${escapeHtml(config.alias_of)}</span>` : ''}</h5>
                        <div class="form-text small text-muted mt-1">Alias of:</div>
                        <select class="form-select form-select-sm alias-select mt-1">
                            <option value="">-- None --</option>
                            ${(() => {
                                const names = (window._voicesNames || []).filter(n => n !== voice.name);
                                return names.map(n => `<option value="${escapeHtml(n)}" ${config.alias_of === n ? 'selected' : ''}>${escapeHtml(n)}</option>`).join('');
                            })()}
                        </select>
                    </div>
                    <div class="col-md-9">
                        <div class="mb-2">
                            <div class="form-check form-check-inline">
                                <input class="form-check-input voice-type" type="radio" name="type_${index}" value="actor" ${voiceType === 'actor' ? 'checked' : ''} onchange="toggleVoiceType(this)">
                                <label class="form-check-label"><i class="fas fa-microphone-lines me-1"></i>Voice actor</label>
                            </div>
                            <div class="form-check form-check-inline">
                                <input class="form-check-input voice-type" type="radio" name="type_${index}" value="custom" ${voiceType === 'custom' ? 'checked' : ''} onchange="toggleVoiceType(this)">
                                <label class="form-check-label">Preset voice</label>
                            </div>
                            <div class="form-check form-check-inline">
                                <input class="form-check-input voice-type" type="radio" name="type_${index}" value="builtin_lora" ${voiceType === 'builtin_lora' ? 'checked' : ''} onchange="toggleVoiceType(this)">
                                <label class="form-check-label">Built-in voice</label>
                            </div>
                            <div class="form-check form-check-inline">
                                <input class="form-check-input voice-type" type="radio" name="type_${index}" value="clone" ${voiceType === 'clone' ? 'checked' : ''} onchange="toggleVoiceType(this)">
                                <label class="form-check-label">Clone voice</label>
                            </div>
                            <div class="form-check form-check-inline">
                                <input class="form-check-input voice-type" type="radio" name="type_${index}" value="lora" ${voiceType === 'lora' ? 'checked' : ''} onchange="toggleVoiceType(this)">
                                <label class="form-check-label">LoRA voice</label>
                            </div>
                            <div class="form-check form-check-inline">
                                <input class="form-check-input voice-type" type="radio" name="type_${index}" value="design" ${voiceType === 'design' ? 'checked' : ''} onchange="toggleVoiceType(this)">
                                <label class="form-check-label">Voice from description</label>
                            </div>
                        </div>

                        <!-- Voice actor Options -->
                        <div class="actor-opts" style="display: ${voiceType === 'actor' ? 'block' : 'none'}">
                            ${actorOptionsHtml(config)}
                        </div>

                        <!-- Custom Options -->
                        <div class="custom-opts" style="display: ${voiceType === 'custom' ? 'block' : 'none'}">
                            <div class="row g-2">
                                <div class="col-md-6">
                                    <select class="form-select voice-select">
                                        ${AVAILABLE_VOICES.map(v => `<option value="${v}" ${config.voice === v ? 'selected' : ''}>${v}</option>`).join('')}
                                    </select>
                                </div>
                                <div class="col-md-6">
                                    <input type="text" class="form-control character-style" placeholder="Character style, in English (e.g. refined aristocratic tone, deep raspy voice)" value="${escapeHtml(config.character_style || config.default_style || '')}">
                                </div>
                            </div>
                        </div>

                        <!-- Built-in LoRA Options -->
                        <div class="builtin-lora-opts" style="display: ${voiceType === 'builtin_lora' ? 'block' : 'none'}">
                            <div class="row g-2">
                                <div class="col-md-6">
                                    <select class="form-select builtin-lora-select">
                                        <option value="">-- Select built-in voice --</option>
                                        ${(() => {
                                            const models = (window._loraModelsCache || []).filter(m => m.builtin);
                                            const males = models.filter(m => m.gender === 'male');
                                            const females = models.filter(m => m.gender === 'female');
                                            let html = '';
                                            if (males.length) {
                                                html += '<optgroup label="Male">';
                                                html += males.map(m => `<option value="${escapeHtml(m.id)}" ${config.adapter_id === m.id ? 'selected' : ''} ${m.downloaded === false ? 'disabled' : ''}>${escapeHtml(m.name)}${m.downloaded === false ? ' (not downloaded)' : ''} — ${escapeHtml(m.description || '')}</option>`).join('');
                                                html += '</optgroup>';
                                            }
                                            if (females.length) {
                                                html += '<optgroup label="Female">';
                                                html += females.map(m => `<option value="${escapeHtml(m.id)}" ${config.adapter_id === m.id ? 'selected' : ''} ${m.downloaded === false ? 'disabled' : ''}>${escapeHtml(m.name)}${m.downloaded === false ? ' (not downloaded)' : ''} — ${escapeHtml(m.description || '')}</option>`).join('');
                                                html += '</optgroup>';
                                            }
                                            return html;
                                        })()}
                                    </select>
                                </div>
                                <div class="col-md-6">
                                    <input type="text" class="form-control builtin-lora-style" placeholder="Character style, in English (e.g. refined aristocratic tone, deep raspy voice)" value="${escapeHtml(voiceType === 'builtin_lora' ? (config.character_style || '') : '')}">
                                </div>
                            </div>
                            <small class="text-muted mt-1 d-block">Grey voices must be downloaded first: you can do it from the <strong>Training</strong>.</small>
                        </div>

                        <!-- Clone Options -->
                        <div class="clone-opts" style="display: ${voiceType === 'clone' ? 'block' : 'none'}">
                            <div class="row g-2 mb-2 align-items-center">
                                <div class="col">
                                    <select class="form-select designed-voice-select" onchange="onDesignedVoiceSelect(this)">
                                        <option value="">-- Select a voice or enter the path --</option>
                                        ${(window._cloneVoicesCache || []).length ? `<optgroup label="Uploaded voices">
                                            ${(window._cloneVoicesCache || []).map(v => `<option value="clone:${escapeHtml(v.id)}" ${config.ref_audio && config.ref_audio.includes(v.filename) ? 'selected' : ''}>${escapeHtml(v.name)}</option>`).join('')}
                                        </optgroup>` : ''}
                                        ${(window._designedVoicesCache || []).length ? `<optgroup label="Designed voices">
                                            ${(window._designedVoicesCache || []).map(v => `<option value="design:${escapeHtml(v.id)}" ${config.ref_audio && config.ref_audio.includes(v.filename) ? 'selected' : ''}>${escapeHtml(v.name)}</option>`).join('')}
                                        </optgroup>` : ''}
                                        <option value="__manual__" ${config.ref_audio && !(window._cloneVoicesCache || []).some(v => config.ref_audio.includes(v.filename)) && !(window._designedVoicesCache || []).some(v => config.ref_audio.includes(v.filename)) && config.ref_audio ? 'selected' : ''}>Custom path...</option>
                                    </select>
                                </div>
                                <div class="col-auto">
                                    <button class="btn btn-sm btn-outline-primary" onclick="uploadCloneVoice(this)" title="Upload audio file"><i class="fas fa-upload"></i> Upload</button>
                                    <input type="file" class="clone-voice-file-input" accept=".wav,.mp3,.flac,.ogg" style="display:none" onchange="handleCloneVoiceUpload(this)">
                                </div>
                            </div>
                            <input type="text" class="form-control ref-text mb-2" placeholder="Reference text (exact transcript of the audio)" value="${escapeHtml(config.ref_text || '')}">
                            <div class="input-group">
                                <input type="text" class="form-control ref-audio" placeholder="Audio file path" value="${escapeHtml(config.ref_audio || '')}" ${config.ref_audio && ((window._cloneVoicesCache || []).some(v => config.ref_audio.includes(v.filename)) || (window._designedVoicesCache || []).some(v => config.ref_audio.includes(v.filename))) ? 'readonly' : ''}>
                                <button class="btn btn-sm btn-outline-secondary clone-play-btn" onclick="playCloneVoice(this)" title="Play the reference audio" style="display:${config.ref_audio ? 'inline-block' : 'none'}"><i class="fas fa-play"></i></button>
                                <button class="btn btn-sm btn-outline-danger clone-delete-btn" onclick="deleteCloneVoice(this)" title="Delete the uploaded voice" style="display:${config.ref_audio && (window._cloneVoicesCache || []).some(v => config.ref_audio.includes(v.filename)) ? 'inline-block' : 'none'}"><i class="fas fa-trash"></i></button>
                            </div>
                        </div>

                        <!-- LoRA Options -->
                        <div class="lora-opts" style="display: ${voiceType === 'lora' ? 'block' : 'none'}">
                            <div class="row g-2">
                                <div class="col-md-6">
                                    <select class="form-select lora-adapter-select">
                                        <option value="">-- Select trained adapter --</option>
                                        ${(window._loraModelsCache || []).map(m => `<option value="${escapeHtml(m.id)}" ${config.adapter_id === m.id ? 'selected' : ''}>${escapeHtml(m.name)}</option>`).join('')}
                                    </select>
                                </div>
                                <div class="col-md-6">
                                    <input type="text" class="form-control lora-character-style" placeholder="Character style, in English (e.g. refined aristocratic tone, deep raspy voice)" value="${escapeHtml(voiceType === 'lora' ? (config.character_style || '') : '')}">
                                </div>
                            </div>
                        </div>

                        <!-- Voice Design Options -->
                        <div class="design-opts" style="display: ${voiceType === 'design' ? 'block' : 'none'}">
                            <input type="text" class="form-control design-description mb-1" placeholder="Base voice description, in English (e.g. Young strong soldier)" value="${escapeHtml(config.description || '')}">
                            <span class="text-muted small">The voice direction of each line is added to this description as tone and emotion direction</span>
                            <div class="mt-2">
                                <button type="button" class="btn btn-sm btn-outline-primary" onclick="openVoiceDesignEditor(this)">
                                    <i class="fas fa-wand-magic-sparkles me-1"></i>Recreate the voice
                                </button>
                            </div>
                        </div>
                    </div>
                </div>
            </div>
        </div>
    `;
}

// --- Voice actors (folder data/voice_actors/<actor>/<voice>/ref.wav) ---
const ACTOR_CATEGORY_LABELS = {
    narrator: 'Narrator', female: 'Woman', male: 'Man',
    girl: 'Girl', boy: 'Boy', other: 'Other'
};
const ACTOR_RANDOM_PREFIX = '__random__:';

function voiceActors() { return window._voiceActorsCache || []; }

function findActorVoice(actorName, voiceName) {
    const actor = voiceActors().find(a => a.name === actorName);
    return actor ? actor.voices.find(v => v.name === voiceName && v.ref_audio) : null;
}

function actorVoiceOptionsHtml(actorName, selectedVoice) {
    const actor = voiceActors().find(a => a.name === actorName);
    if (!actor) return '<option value="">-- No voice --</option>';
    const usable = actor.voices.filter(v => v.ref_audio);
    const categories = [...new Set(usable.map(v => v.category))];
    let html = `<option value="" ${selectedVoice ? '' : 'selected'}>-- Choose the voice --</option>`;
    html += '<optgroup label="Voices">' + actor.voices.map(v =>
        `<option value="${escapeHtml(v.name)}" ${v.name === selectedVoice ? 'selected' : ''} ${v.ref_audio ? '' : 'disabled'}>` +
        `${escapeHtml(v.name)}${v.ref_audio ? '' : ' (no ref.wav)'}</option>`).join('') + '</optgroup>';
    html += '<optgroup label="Random voice">';
    html += `<option value="${ACTOR_RANDOM_PREFIX}*">🎲 Random (any, except narrator)</option>`;
    for (const c of categories.filter(c => c !== 'narrator')) {
        html += `<option value="${ACTOR_RANDOM_PREFIX}${c}">🎲 ${t('Random:')} ${t(ACTOR_CATEGORY_LABELS[c] || c)}</option>`;
    }
    return html + '</optgroup>';
}

function actorOptionsHtml(config) {
    const actors = voiceActors();
    if (!actors.length) {
        return '<div class="alert alert-warning small mb-0">No voice actors found. Create the folder <code>data/voice_actors/&lt;actor&gt;/&lt;voice&gt;/</code> containing <code>ref.wav</code>.</div>';
    }
    const actorName = config.actor || (actors.length === 1 ? actors[0].name : '');
    const v = findActorVoice(actorName, config.actor_voice);
    return `
        <div class="row g-2 align-items-center">
            <div class="col-md-5">
                <select class="form-select actor-select" onchange="onActorChange(this)">
                    <option value="">-- Voice actor --</option>
                    ${actors.map(a => `<option value="${escapeHtml(a.name)}" ${a.name === actorName ? 'selected' : ''}>${escapeHtml(a.name)}</option>`).join('')}
                </select>
            </div>
            <div class="col-md-5">
                <select class="form-select actor-voice-select" onchange="onActorVoiceChange(this)">
                    ${actorVoiceOptionsHtml(actorName, config.actor_voice)}
                </select>
            </div>
            <div class="col-md-2">
                <button type="button" class="btn btn-outline-secondary w-100" onclick="playActorVoiceOfCard(this)" title="Play the voice"><i class="fas fa-play"></i></button>
            </div>
        </div>
        <div class="actor-voice-note small mt-1">${actorVoiceNote(v)}</div>`;
}

function actorVoiceNote(v) {
    if (!v) return '<span class="text-muted">Choose a voice or a random voice: its ref.wav will be used.</span>';
    return v.ref_text
        ? `<span class="text-success"><i class="fas fa-check me-1"></i>Full cloning (transcript in ref.txt)</span>`
        : `<span class="text-warning"><i class="fas fa-triangle-exclamation me-1"></i>No transcript: only the timbre is cloned. Write what the ref.wav says in the "Voice actors" box above for a more faithful voice.</span>`;
}

function actorVoiceUsage(excludeCard) {
    const used = {};
    document.querySelectorAll('.voice-card').forEach(card => {
        if (card === excludeCard) return;
        const radio = card.querySelector('.voice-type:checked');
        if (!radio || radio.value !== 'actor') return;
        const key = card.querySelector('.actor-select').value + '/' + card.querySelector('.actor-voice-select').value;
        used[key] = (used[key] || 0) + 1;
    });
    return used;
}

// Pick a voice of the category, preferring the ones no other character uses yet.
function pickRandomActorVoice(actorName, category, card) {
    const actor = voiceActors().find(a => a.name === actorName);
    if (!actor) return null;
    const pool = actor.voices.filter(v => v.ref_audio &&
        (category === '*' ? v.category !== 'narrator' : v.category === category));
    if (!pool.length) return null;
    const used = actorVoiceUsage(card);
    const minUse = Math.min(...pool.map(v => used[actorName + '/' + v.name] || 0));
    const least = pool.filter(v => (used[actorName + '/' + v.name] || 0) === minUse);
    return least[Math.floor(Math.random() * least.length)];
}

window.onActorChange = (select) => {
    const card = select.closest('.voice-card');
    const voiceSelect = card.querySelector('.actor-voice-select');
    voiceSelect.innerHTML = actorVoiceOptionsHtml(select.value, '');
    card.querySelector('.actor-voice-note').innerHTML = actorVoiceNote(null);
};

window.onActorVoiceChange = (select) => {
    const card = select.closest('.voice-card');
    const actorName = card.querySelector('.actor-select').value;
    if (select.value.startsWith(ACTOR_RANDOM_PREFIX)) {
        const category = select.value.slice(ACTOR_RANDOM_PREFIX.length);
        const picked = pickRandomActorVoice(actorName, category, card);
        if (!picked) {
            select.value = '';
            showToast('No voice available in this category', 'error');
        } else {
            select.value = picked.name;
            showToast(`${card.dataset.voice}: random voice picked → ${picked.name}`, 'success');
        }
    }
    card.querySelector('.actor-voice-note').innerHTML = actorVoiceNote(findActorVoice(actorName, select.value));
};

function playActorAudio(refAudio) {
    if (!refAudio) return;
    if (window._actorAudio) window._actorAudio.pause();
    window._actorAudio = new Audio('/' + refAudio.split('/').map(encodeURIComponent).join('/'));
    window._actorAudio.play();
}

window.playActorVoiceOfCard = (btn) => {
    const card = btn.closest('.voice-card');
    const v = findActorVoice(card.querySelector('.actor-select').value, card.querySelector('.actor-voice-select').value);
    if (v) playActorAudio(v.ref_audio); else showToast('Choose a voice first', 'error');
};

window.playActorVoice = (actorName, voiceName) => {
    const v = findActorVoice(actorName, voiceName);
    if (v) playActorAudio(v.ref_audio);
};

window.saveActorRefText = async (input) => {
    const actorName = input.dataset.actor, voiceName = input.dataset.voice;
    const text = input.value.trim();
    const v = findActorVoice(actorName, voiceName);
    if (!v || (v.ref_text || '') === text) return;
    try {
        await API.post('/api/voice_actors/ref_text', { actor: actorName, voice: voiceName, text });
        v.ref_text = text;
        renderVoiceActorsPanel();
        document.querySelectorAll('.voice-card').forEach(card => {
            if (card.querySelector('.actor-select')?.value === actorName && card.querySelector('.actor-voice-select')?.value === voiceName) {
                card.querySelector('.actor-voice-note').innerHTML = actorVoiceNote(v);
            }
        });
        debouncedSaveVoices();
        showToast(`Transcript of ${voiceName} saved in ref.txt`, 'success');
    } catch (e) {
        showToast('Saving the transcript failed: ' + e.message, 'error');
    }
};

function renderVoiceActorsPanel() {
    const panel = document.getElementById('voice-actors-panel');
    if (!panel) return;
    const actors = voiceActors();
    const open = panel.querySelector('details')?.open ?? true;
    if (!actors.length) {
        panel.innerHTML = '<div class="alert alert-secondary small mb-0"><i class="fas fa-microphone-lines me-1"></i>No voice actors: add the voices in <code>data/voice_actors/&lt;actor&gt;/&lt;voice&gt;/ref.wav</code>.</div>';
        return;
    }
    panel.innerHTML = `
        <details class="border rounded p-2 bg-body-tertiary" ${open ? 'open' : ''}>
            <summary class="fw-semibold"><i class="fas fa-microphone-lines me-1"></i>Available voice actors (${actors.length})
                <span class="text-muted small fw-normal ms-2">from the voice actors folder — write what each ref.wav says for more faithful cloning</span></summary>
            ${actors.map(a => `
                <div class="mt-2">
                    <div class="fw-semibold">${escapeHtml(a.name)} <span class="text-muted small">${t('{n} voices', { n: a.voices.filter(v => v.ref_audio).length })}</span></div>
                    <div class="table-responsive"><table class="table table-sm align-middle mb-0">
                        ${a.voices.map(v => `
                            <tr>
                                <td style="width: 9rem;">${escapeHtml(v.name)}</td>
                                <td style="width: 6rem;"><span class="badge bg-secondary">${t(ACTOR_CATEGORY_LABELS[v.category] || v.category)}</span></td>
                                <td style="width: 3rem;">${v.ref_audio
                                    ? `<button type="button" class="btn btn-sm btn-outline-secondary" title="Play" data-actor="${escapeHtml(a.name)}" data-voice="${escapeHtml(v.name)}" onclick="playActorVoice(this.dataset.actor, this.dataset.voice)"><i class="fas fa-play"></i></button>`
                                    : ''}</td>
                                <td>${v.ref_audio
                                    ? `<input type="text" class="form-control form-control-sm" placeholder="Exact transcript of the ref.wav (optional)" value="${escapeHtml(v.ref_text || '')}" data-actor="${escapeHtml(a.name)}" data-voice="${escapeHtml(v.name)}" onchange="saveActorRefText(this)">`
                                    : '<span class="text-muted small">ref.wav missing in this folder</span>'}</td>
                            </tr>`).join('')}
                    </table></div>
                </div>`).join('')}
        </details>`;
}

// --- Automatic casting: LLM (sex/age) + number of lines ---
const AUTO_CAST_AGE = { child: 'child', teen: 'teen', adult: 'adult', elderly: 'elderly' };
const AUTO_CAST_SEX = { F: 'F', M: 'M', X: '?' };
let autoCastPoll = null;

function renderAutoCastActorSelect() {
    const sel = document.getElementById('auto-cast-actor');
    if (!sel) return;
    const actors = voiceActors().filter(a => a.voices.some(v => v.ref_audio));
    const prev = sel.value;
    sel.innerHTML = actors.length
        ? actors.map(a => `<option value="${escapeHtml(a.name)}">${escapeHtml(a.name)}</option>`).join('')
        : '<option value="">No voice actors in data/voice_actors/</option>';
    if (prev && actors.some(a => a.name === prev)) sel.value = prev;
    document.getElementById('btn-auto-cast').disabled = !actors.length;
}

function setAutoCastRunning(running, text) {
    document.getElementById('btn-auto-cast').disabled = running;
    document.getElementById('btn-auto-cast-cancel').style.display = running ? '' : 'none';
    document.getElementById('auto-cast-status').innerHTML = running
        ? `<i class="fas fa-spinner fa-spin me-1"></i>${escapeHtml(text || '')}` : escapeHtml(text || '');
}

window.startAutoCast = async () => {
    const actor = document.getElementById('auto-cast-actor').value;
    if (!actor) return;
    document.getElementById('auto-cast-result').innerHTML = '';
    try {
        await API.post('/api/voice_actors/auto_assign', {
            actor, reanalyze: document.getElementById('auto-cast-reanalyze').checked
        });
    } catch (e) {
        showToast('Assignment not started: ' + e.message, 'error');
        return;
    }
    setAutoCastRunning(true, 'Analyzing the characters…');
    watchAutoCast();
};

window.cancelAutoCast = async () => {
    try { await API.post('/api/voice_actors/cancel_assign', {}); } catch (e) { }
};

function watchAutoCast() {
    clearInterval(autoCastPoll);
    const logEl = document.getElementById('voices-logs');
    autoCastPoll = setInterval(async () => {
        let st;
        try { st = await API.get('/api/status/voice_assign'); } catch (e) { return; }
        const logs = st.logs || [];
        if (logEl) { logEl.innerText = logs.join('\n'); logEl.scrollTop = logEl.scrollHeight; }
        if (st.running) {
            setAutoCastRunning(true, logs.length ? logs[logs.length - 1] : 'Analyzing the characters…');
            return;
        }
        clearInterval(autoCastPoll);
        if (st.error) {
            setAutoCastRunning(false, '');
            showToast('Assignment failed: ' + st.error, 'error');
        } else if (st.result) {
            setAutoCastRunning(false, '');
            renderAutoCastProposal(st.result);
        } else {
            setAutoCastRunning(false, 'Cancelled');
        }
    }, 1500);
}

function renderAutoCastProposal(result) {
    window._autoCastResult = result;
    const box = document.getElementById('auto-cast-result');
    const voiceOpts = (selected) => result.voices.map(v =>
        `<option value="${escapeHtml(v)}" ${v === selected ? 'selected' : ''}>${escapeHtml(v)}</option>`).join('');
    // Summary: which characters each voice gets.
    const byVoice = {};
    result.rows.forEach(r => { if (r.voice && !r.alias_of) (byVoice[r.voice] = byVoice[r.voice] || []).push(r.name); });
    const summary = result.voices.map(v => `<div class="small"><span class="badge bg-primary me-1" style="min-width:6.5rem;">${escapeHtml(v)}</span>${
        (byVoice[v] || []).map(escapeHtml).join(', ') || '<span class="text-muted">—</span>'}</div>`).join('');
    const rows = result.rows.map((r, i) => {
        const who = r.narrator ? '' : `${AUTO_CAST_SEX[r.sex] || '?'} · ${AUTO_CAST_AGE[r.age] ? t(AUTO_CAST_AGE[r.age]) : ''}${r.narrator_self ? ' · ' + t('first-person narrator') : ''}`;
        const llm = r.llm_reason ? `<div class="text-muted" title="${r.llm_source === 'llm' ? t('Answer from the LLM') : t('No answer from the LLM')}">${r.llm_source === 'llm' ? '' : '<i class="fas fa-triangle-exclamation text-warning me-1"></i>'}${escapeHtml(tm(r.llm_reason))}</div>` : '';
        return `<tr data-i="${i}">
            <td><input type="checkbox" class="form-check-input auto-cast-check" ${r.voice ? 'checked' : 'disabled'}></td>
            <td class="fw-semibold">${escapeHtml(r.name)}${r.alias_of ? `<div class="small text-muted">= ${escapeHtml(r.alias_of)}</div>` : ''}</td>
            <td class="text-end">${r.lines}</td>
            <td class="small">${escapeHtml(who)}</td>
            <td>${r.alias_of
                ? `<span class="small text-muted">as ${escapeHtml(r.alias_of)}</span>`
                : `<select class="form-select form-select-sm auto-cast-voice" style="min-width:7rem;" ${r.voice ? '' : 'disabled'}>${r.voice ? voiceOpts(r.voice) : '<option>—</option>'}</select>`}</td>
            <td class="small text-muted">${escapeHtml(r.current || '—')}</td>
            <td class="small">${escapeHtml(tm(r.reason || ''))}${llm}</td>
        </tr>`;
    }).join('');
    box.innerHTML = `
        <div class="mt-2 p-2 border rounded bg-body-tertiary">
            <div class="d-flex justify-content-between align-items-center flex-wrap gap-2 mb-2">
                <span class="fw-semibold">Proposal for ${escapeHtml(result.actor)} — check it, change what does not convince you, then apply</span>
                <div class="d-flex gap-2">
                    <button class="btn btn-sm btn-success" onclick="applyAutoCast()"><i class="fas fa-check me-1"></i>Apply the selected voices</button>
                    <button class="btn btn-sm btn-outline-secondary" onclick="document.getElementById('auto-cast-result').innerHTML=''">Close</button>
                </div>
            </div>
            <details class="mb-2" open><summary class="small fw-semibold">Summary by voice</summary>${summary}</details>
            <div class="table-responsive" style="max-height: 60vh; overflow-y: auto;">
                <table class="table table-sm align-middle mb-0">
                    <thead class="sticky-top bg-body"><tr>
                        <th><input type="checkbox" class="form-check-input" checked onchange="document.querySelectorAll('.auto-cast-check:not(:disabled)').forEach(c => c.checked = this.checked)"></th>
                        <th>Character</th><th class="text-end">Lines</th><th>Sex · age</th><th>Voice</th><th>Now</th><th>Why</th>
                    </tr></thead>
                    <tbody>${rows}</tbody>
                </table>
            </div>
        </div>`;
}

window.applyAutoCast = async () => {
    const result = window._autoCastResult;
    if (!result) return;
    const chosen = {};
    document.querySelectorAll('#auto-cast-result tbody tr').forEach(tr => {
        const r = result.rows[+tr.dataset.i];
        const sel = tr.querySelector('.auto-cast-voice');
        chosen[r.name] = { checked: tr.querySelector('.auto-cast-check').checked, voice: sel ? sel.value : null, row: r };
    });
    const assignments = [];
    Object.values(chosen).forEach(({ checked, voice, row }) => {
        if (!checked) return;
        if (row.alias_of) {
            // Same person: same voice as the main name (as chosen in this table).
            const head = chosen[row.alias_of];
            const v = head ? head.voice : row.voice;
            if (v) assignments.push({ name: row.name, voice: v, alias_of: row.alias_of });
        } else if (voice) {
            assignments.push({ name: row.name, voice, alias_of: null });
        }
    });
    if (!assignments.length) { showToast('No character selected', 'error'); return; }
    try {
        clearTimeout(_voiceSaveTimer);
        const res = await API.post('/api/voice_actors/apply_assignment', { actor: result.actor, assignments });
        await loadVoices();
        document.getElementById('auto-cast-result').innerHTML = '';
        showToast(`Voices of ${result.actor} assigned to ${res.count} characters`, 'success');
    } catch (e) {
        showToast('Applying failed: ' + e.message, 'error');
    }
};

window.toggleVoiceType = (radio) => {
    const card = radio.closest('.card-body');
    card.querySelector('.actor-opts').style.display = radio.value === 'actor' ? 'block' : 'none';
    card.querySelector('.custom-opts').style.display = radio.value === 'custom' ? 'block' : 'none';
    card.querySelector('.builtin-lora-opts').style.display = radio.value === 'builtin_lora' ? 'block' : 'none';
    card.querySelector('.clone-opts').style.display = radio.value === 'clone' ? 'block' : 'none';
    card.querySelector('.lora-opts').style.display = radio.value === 'lora' ? 'block' : 'none';
    card.querySelector('.design-opts').style.display = radio.value === 'design' ? 'block' : 'none';
    debouncedSaveVoices();
};

async function loadVoices() {
    // Refresh voice caches so dropdowns are populated
    try {
        window._designedVoicesCache = await API.get('/api/voice_design/list');
    } catch (e) { /* ignore if designer not available */ }
    try {
        window._cloneVoicesCache = await API.get('/api/clone_voices/list');
    } catch (e) { /* ignore if no uploads */ }
    try {
        window._loraModelsCache = await API.get('/api/lora/models');
    } catch (e) { /* ignore if no adapters */ }
    try {
        window._voiceActorsCache = await API.get('/api/voice_actors');
    } catch (e) { window._voiceActorsCache = []; }
    renderVoiceActorsPanel();
    renderAutoCastActorSelect();

    const voices = await API.get('/api/voices');
    // Cache simple names for alias dropdowns
    window._voicesNames = voices.map(v => v.name);
    const container = document.getElementById('voices-list');
    if (voices.length === 0) {
        container.innerHTML = '<div class="alert alert-info">No voices found. Generate a script first.</div>';
        return;
    }
    container.innerHTML = voices.map((v, i) => createVoiceCard(v, i)).join('');

    // If any voice has no saved config, save defaults immediately
    if (voices.some(v => !v.config || Object.keys(v.config).length === 0)) {
        debouncedSaveVoices();
    }
}

function collectVoiceConfig() {
    const cards = document.querySelectorAll('.voice-card');
    const config = {};

    cards.forEach(card => {
        const name = card.dataset.voice;
        const alias = card.querySelector('.alias-select') ? card.querySelector('.alias-select').value : '';
        const type = card.querySelector('.voice-type:checked').value;

        if (type === 'actor') {
            const actor = card.querySelector('.actor-select').value;
            const voiceName = card.querySelector('.actor-voice-select').value;
            const v = findActorVoice(actor, voiceName);
            config[name] = {
                type: 'clone',
                actor: actor || null,
                actor_voice: v ? v.name : null,
                ref_audio: v ? v.ref_audio : '',
                ref_text: v ? (v.ref_text || '') : '',
                seed: "-1"
            };
        } else if (type === 'custom') {
            config[name] = {
                type: 'custom',
                voice: card.querySelector('.voice-select').value,
                character_style: card.querySelector('.character-style').value,
                seed: "-1"
            };
        } else if (type === 'clone') {
            config[name] = {
                type: 'clone',
                ref_text: card.querySelector('.ref-text').value,
                ref_audio: card.querySelector('.ref-audio').value,
                seed: "-1"
            };
        } else if (type === 'builtin_lora') {
            const adapterId = card.querySelector('.builtin-lora-select').value;
            const adapterEntry = (window._loraModelsCache || []).find(m => m.id === adapterId);
            config[name] = {
                type: 'builtin_lora',
                adapter_id: adapterId,
                adapter_path: adapterEntry?.adapter_path || '',
                character_style: card.querySelector('.builtin-lora-style').value,
                seed: "-1"
            };
        } else if (type === 'lora') {
            const adapterId = card.querySelector('.lora-adapter-select').value;
            const adapterEntry = (window._loraModelsCache || []).find(m => m.id === adapterId);
            config[name] = {
                type: 'lora',
                adapter_id: adapterId,
                adapter_path: adapterEntry?.adapter_path || (adapterId ? `lora_models/${adapterId}` : ''),
                character_style: card.querySelector('.lora-character-style').value,
                seed: "-1"
            };
        } else if (type === 'design') {
            config[name] = {
                type: 'design',
                description: card.querySelector('.design-description').value,
                seed: "-1"
            };
        }
        // Include alias_of if set
        if (alias) {
            config[name].alias_of = alias;
        }
    });
    return config;
}

let _voiceSaveTimer = null;
function debouncedSaveVoices() {
    const statusEl = document.getElementById('voice-save-status');
    statusEl.innerHTML = '<i class="fas fa-circle text-warning" style="font-size:0.5em;"></i> not saved';
    clearTimeout(_voiceSaveTimer);
    _voiceSaveTimer = setTimeout(async () => {
        const cards = document.querySelectorAll('.voice-card');
        if (cards.length === 0) return;
        try {
            const config = collectVoiceConfig();
            await API.post('/api/save_voice_config', config);
            statusEl.innerHTML = '<i class="fas fa-check text-success me-1"></i>saved';
            setTimeout(() => { statusEl.innerHTML = ''; }, 2000);
        } catch (e) {
            statusEl.innerHTML = '<i class="fas fa-times text-danger me-1"></i>saving failed';
        }
    }, 800);
}

// Auto-save on any change inside the voices list
document.getElementById('voices-list').addEventListener('change', () => {
    debouncedSaveVoices();
});
document.getElementById('voices-list').addEventListener('input', () => {
    debouncedSaveVoices();
});
