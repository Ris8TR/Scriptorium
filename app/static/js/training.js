// Training tab: LoRA datasets and models.

// --- LoRA Training ---
window._loraModelsCache = [];

async function loadLoraDatasets() {
    try {
        const datasets = await API.get('/api/lora/datasets');
        const listEl = document.getElementById('lora-datasets-list');
        const selectEl = document.getElementById('lora-dataset-select');

        // Update dropdown
        const currentVal = selectEl.value;
        selectEl.innerHTML = '<option value="">-- Select dataset --</option>' +
            datasets.map(d => `<option value="${escapeHtml(d.dataset_id)}">${escapeHtml(d.dataset_id)} (${d.sample_count} samples)</option>`).join('');
        if (currentVal) selectEl.value = currentVal;

        // Update list
        if (!datasets.length) {
            listEl.innerHTML = '<span class="text-muted">No datasets uploaded.</span>';
            return;
        }
        listEl.innerHTML = datasets.map(d => `
            <div class="d-flex justify-content-between align-items-center py-1">
                <span><strong>${escapeHtml(d.dataset_id)}</strong> <small class="text-muted">(${d.sample_count} samples)</small></span>
                <button class="btn btn-sm btn-outline-danger" onclick='deleteLoraDataset(${escapeHtml(JSON.stringify(d.dataset_id))})'><i class="fas fa-trash"></i></button>
            </div>
        `).join('');
    } catch (e) {
        console.error('Failed to load LoRA datasets:', e);
    }
}

window.uploadLoraDataset = async () => {
    const fileInput = document.getElementById('lora-dataset-file');
    if (!fileInput.files.length) { showToast('Select a ZIP file first.', 'warning'); return; }

    const file = fileInput.files[0];
    if (!file.name.endsWith('.zip')) { showToast('The file must be a .zip archive.', 'warning'); return; }

    const formData = new FormData();
    formData.append('file', file);

    try {
        const res = await fetch('/api/lora/upload_dataset', { method: 'POST', body: formData });
        if (!res.ok) {
            const err = await res.json();
            showToast(err.detail || 'Upload failed.', 'error');
            return;
        }
        const result = await res.json();
        showToast(`Dataset "${result.dataset_id}" uploaded (${result.sample_count} samples).`, 'success');
        fileInput.value = '';
        loadLoraDatasets();
    } catch (e) {
        showToast('Upload error: ' + e.message, 'error');
    }
};

window.deleteLoraDataset = async (datasetId) => {
    if (!await showConfirm(`Delete the dataset "${datasetId}"?`)) return;
    try {
        const res = await fetch(`/api/lora/datasets/${encodeURIComponent(datasetId)}`, { method: 'DELETE' });
        if (!res.ok) { const err = await res.json(); showToast(err.detail || 'Delete failed.', 'error'); return; }
        loadLoraDatasets();
    } catch (e) {
        showToast('Error deleting the dataset: ' + e.message, 'error');
    }
};


window.startLoraTraining = async () => {
    const name = document.getElementById('lora-adapter-name').value.trim();
    const datasetId = document.getElementById('lora-dataset-select').value;
    if (!name) { showToast('Enter a name for the adapter.', 'warning'); return; }
    if (!datasetId) { showToast('Select a dataset.', 'warning'); return; }

    const request = {
        name: name,
        dataset_id: datasetId,
        epochs: parseInt(document.getElementById('lora-epochs').value) || 5,
        lr: parseFloat(document.getElementById('lora-lr').value) || 5e-6,
        batch_size: parseInt(document.getElementById('lora-batch-size').value) || 1,
        lora_r: parseInt(document.getElementById('lora-rank').value) || 32,
        lora_alpha: parseInt(document.getElementById('lora-alpha').value) || 128,
        gradient_accumulation_steps: parseInt(document.getElementById('lora-grad-accum').value) || 8,
        language: document.getElementById('lora-language').value || 'english'
    };

    const btn = document.getElementById('btn-lora-train');
    btn.disabled = true;
    document.getElementById('lora-train-status').innerHTML = '<i class="fas fa-spinner fa-spin me-1"></i>Starting...';

    try {
        const result = await API.post('/api/lora/train', request);
        document.getElementById('lora-progress-section').style.display = 'block';
        document.getElementById('lora-train-status').innerHTML = '<span class="text-info">Training in progress...</span>';
        pollLoraTraining(request.epochs);
    } catch (e) {
        showToast('Could not start the training: ' + e.message, 'error');
        btn.disabled = false;
        document.getElementById('lora-train-status').innerHTML = '';
    }
};

function pollLoraTraining(totalEpochs) {
    const logsEl = document.getElementById('lora-train-logs');
    const progressBar = document.getElementById('lora-progress-bar');
    const epochDisplay = document.getElementById('lora-epoch-display');
    const lossDisplay = document.getElementById('lora-loss-display');

    const interval = setInterval(async () => {
        try {
            const status = await API.get('/api/status/lora_training');
            logsEl.innerText = status.logs.join('\n');
            logsEl.scrollTop = logsEl.scrollHeight;

            // Parse latest metrics from log lines
            for (let i = status.logs.length - 1; i >= 0; i--) {
                const line = status.logs[i];
                const epochMatch = line.match(/\[EPOCH\]\s*(\d+)\/(\d+)\s+avg_loss=([\d.]+)/);
                if (epochMatch) {
                    const epoch = parseInt(epochMatch[1]);
                    const maxEpoch = parseInt(epochMatch[2]);
                    const loss = epochMatch[3];
                    const pct = Math.round((epoch / maxEpoch) * 100);
                    epochDisplay.innerText = `${epoch}/${maxEpoch}`;
                    lossDisplay.innerText = loss;
                    progressBar.style.width = `${pct}%`;
                    progressBar.innerText = `${pct}%`;
                    break;
                }
                const trainMatch = line.match(/\[TRAIN\]\s*epoch=(\d+)\/(\d+)\s+step=\d+\/\d+\s+loss=([\d.]+)/);
                if (trainMatch) {
                    const epoch = parseInt(trainMatch[1]);
                    const maxEpoch = parseInt(trainMatch[2]);
                    const loss = trainMatch[3];
                    const pct = Math.round(((epoch - 1) / maxEpoch) * 100);
                    epochDisplay.innerText = `${epoch}/${maxEpoch}`;
                    lossDisplay.innerText = loss;
                    progressBar.style.width = `${pct}%`;
                    progressBar.innerText = `${pct}%`;
                    break;
                }
            }

            if (!status.running) {
                clearInterval(interval);
                const btn = document.getElementById('btn-lora-train');
                btn.disabled = false;

                const isDone = status.logs.some(l => l.includes('[DONE]'));
                const isError = status.logs.some(l => l.includes('[ERROR]'));

                if (isDone) {
                    document.getElementById('lora-train-status').innerHTML = '<span class="text-success"><i class="fas fa-check me-1"></i>Training completed!</span>';
                    progressBar.style.width = '100%';
                    progressBar.innerText = '100%';
                    progressBar.classList.remove('progress-bar-animated');
                    progressBar.classList.replace('bg-info', 'bg-success');
                    loadLoraModels();
                } else if (isError) {
                    document.getElementById('lora-train-status').innerHTML = '<span class="text-danger"><i class="fas fa-times me-1"></i>Training failed</span>';
                    progressBar.classList.remove('progress-bar-animated');
                    progressBar.classList.replace('bg-info', 'bg-danger');
                } else {
                    document.getElementById('lora-train-status').innerHTML = '<span class="text-warning">Training interrupted</span>';
                }
            }
        } catch (e) {
            console.error('LoRA poll error:', e);
            clearInterval(interval);
        }
    }, 2000);
}

async function loadLoraModels() {
    try {
        const models = await API.get('/api/lora/models');
        window._loraModelsCache = models;
        const container = document.getElementById('lora-models-list');
        const testForm = document.getElementById('lora-test-form');

        if (!models.length) {
            container.innerHTML = '<p class="text-muted mb-0">No adapters available.</p>';
            testForm.style.display = 'none';
            return;
        }

        container.innerHTML = `
            <table class="table table-sm table-hover mb-0">
                <thead><tr><th>Name</th><th>Dataset</th><th>Epochs</th><th>Final loss</th><th>Samples</th><th style="width:240px">Actions</th></tr></thead>
                <tbody>
                    ${models.map(m => `
                        <tr${m.builtin ? ' class="table-light"' : ''}>
                            <td><strong>${escapeHtml(m.name)}</strong>${m.builtin ? ` <span class="badge bg-secondary">built-in</span>${m.downloaded === false ? ' <span class="badge bg-warning text-dark">not downloaded</span>' : ''}` : ''}</td>
                            <td>${escapeHtml(m.dataset_id || (m.builtin ? '--' : '--'))}</td>
                            <td>${m.epochs || '--'}</td>
                            <td>${m.final_loss != null ? m.final_loss.toFixed(4) : '--'}</td>
                            <td>${m.sample_count || '--'}</td>
                            <td>
                                ${m.builtin && m.downloaded === false ? `
                                    <button class="btn btn-sm btn-outline-warning" id="lora-dl-btn-${escapeHtml(m.id)}" onclick='downloadBuiltinAdapter(${escapeHtml(JSON.stringify(m.id))})' title="Download from HuggingFace"><i class="fas fa-download me-1"></i>Download</button>
                                ` : `
                                    <button class="btn btn-sm ${m.preview_audio_url ? 'btn-outline-success' : 'btn-outline-secondary'} me-1" id="lora-preview-btn-${escapeHtml(m.id)}" onclick='playLoraPreview(${escapeHtml(JSON.stringify(m.id))})' title="${m.preview_audio_url ? 'Play preview' : 'Generate and play the preview (the first time may take a moment)'}"><i class="fas fa-volume-up"></i></button>
                                    <button class="btn btn-sm btn-outline-primary me-1" onclick='testLoraModel(${escapeHtml(JSON.stringify(m.id))})' title="Generate a test sentence with a text of your choice"><i class="fas fa-flask me-1"></i>Test</button>
                                    ${m.builtin ? '' : `<button class="btn btn-sm btn-outline-danger" onclick='deleteLoraModel(${escapeHtml(JSON.stringify(m.id))})' title="Delete"><i class="fas fa-trash"></i></button>`}
                                `}
                            </td>
                        </tr>
                    `).join('')}
                </tbody>
            </table>`;

        // Populate test dropdown
        const dropdown = document.getElementById('lora-test-adapter');
        const prevVal = dropdown.value;
        dropdown.innerHTML = models.filter(m => m.downloaded !== false).map(m =>
            `<option value="${escapeHtml(m.id)}">${escapeHtml(m.name)}</option>`
        ).join('');
        if (prevVal && models.some(m => m.id === prevVal)) dropdown.value = prevVal;
        testForm.style.display = '';
    } catch (e) {
        console.error('Failed to load LoRA models:', e);
    }
}

window.playLoraPreview = async (adapterId) => {
    const btn = document.getElementById(`lora-preview-btn-${adapterId}`);
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin"></i>';

    try {
        const result = await API.post(`/api/lora/preview/${encodeURIComponent(adapterId)}`, {});
        const audio = new Audio(`${result.audio_url}?t=${Date.now()}`);
        audio.play();
        // Update button now that preview is cached
        btn.title = 'Play preview';
        btn.classList.replace('btn-outline-secondary', 'btn-outline-success');
    } catch (e) {
        showToast('Preview failed: ' + e.message, 'error');
    } finally {
        btn.disabled = false;
        btn.innerHTML = origHtml;
    }
};

window.testLoraModel = (adapterId) => {
    document.getElementById('lora-test-adapter').value = adapterId;
    document.getElementById('lora-test-form').style.display = '';
    document.getElementById('lora-test-text').focus();
};

window.runLoraTest = async () => {
    const adapterId = document.getElementById('lora-test-adapter').value;
    const text = document.getElementById('lora-test-text').value.trim();
    const instruct = document.getElementById('lora-test-instruct').value.trim();
    if (!adapterId) { showToast('Select an adapter.', 'warning'); return; }
    if (!text) { showToast('Enter the text to read.', 'warning'); return; }

    const statusEl = document.getElementById('lora-test-status');
    statusEl.innerHTML = '<i class="fas fa-spinner fa-spin me-1"></i>Generating...';

    try {
        const result = await API.post('/api/lora/test', {
            adapter_id: adapterId,
            text: text,
            instruct: instruct
        });

        statusEl.innerHTML = '';
        const audioDiv = document.getElementById('lora-test-audio');
        audioDiv.innerHTML = `<audio controls autoplay src="${escapeHtml(result.audio_url)}?t=${Date.now()}"></audio>`;
    } catch (e) {
        statusEl.innerHTML = `<span class="text-danger">Failed: ${escapeHtml(e.message)}</span>`;
    }
};

window.deleteLoraModel = async (adapterId) => {
    if (!await showConfirm('Delete this trained adapter? This cannot be undone.')) return;
    try {
        const res = await fetch(`/api/lora/models/${encodeURIComponent(adapterId)}`, { method: 'DELETE' });
        if (!res.ok) { const err = await res.json(); showToast(err.detail || 'Delete failed.', 'error'); return; }
        loadLoraModels();
    } catch (e) {
        showToast('Error deleting the adapter: ' + e.message, 'error');
    }
};

window.downloadBuiltinAdapter = async (adapterId) => {
    const btn = document.getElementById(`lora-dl-btn-${adapterId}`);
    const origHtml = btn.innerHTML;
    btn.disabled = true;
    btn.innerHTML = '<i class="fas fa-spinner fa-spin me-1"></i>Downloading...';

    try {
        await API.post(`/api/lora/download/${encodeURIComponent(adapterId)}`, {});
        showToast('Adapter downloaded.', 'success');
        loadLoraModels();
    } catch (e) {
        showToast('Download failed: ' + e.message, 'error');
        btn.disabled = false;
        btn.innerHTML = origHtml;
    }
};
