// Shared by every tab: messages, navigation, calls to the server.

I18N.setupPicker(document.getElementById('lang-button'), document.getElementById('lang-menu'));

// --- Toast & Confirm utilities ---
// Display labels for the statuses returned by the server (translated by i18n.js)
const STATUS_LABELS = { pending: 'pending', generating: 'running', running: 'running', done: 'completed', error: 'error', failed: 'failed', cancelled: 'cancelled', idle: 'idle' };
function statusText(status) { return t(STATUS_LABELS[status] || status); }

function showToast(message, type = 'info', duration = 4000) {
    const container = document.getElementById('toast-container');
    const bgClass = type === 'success' ? 'bg-success' :
                   type === 'error' ? 'bg-danger' :
                   type === 'warning' ? 'bg-warning text-dark' : 'bg-info';
    const id = 'toast-' + Date.now();
    const html = `
        <div id="${id}" class="toast align-items-center text-white ${bgClass} border-0" role="alert">
            <div class="d-flex">
                <div class="toast-body">${escapeHtml(message)}</div>
                <button type="button" class="btn-close btn-close-white me-2 m-auto" data-bs-dismiss="toast"></button>
            </div>
        </div>`;
    container.insertAdjacentHTML('beforeend', html);
    const el = document.getElementById(id);
    const toast = new bootstrap.Toast(el, { delay: duration });
    toast.show();
    el.addEventListener('hidden.bs.toast', () => el.remove());
}

// Ask before going on. okLabel: text of the button that goes on, red when given
// (for what cannot be undone). Resolves when the window is closed.
function showConfirm(message, okLabel) {
    return new Promise((resolve) => {
        const el = document.getElementById('confirmModal');
        const okBtn = document.getElementById('confirmModalOk');
        document.getElementById('confirmModalBody').textContent = message;
        okBtn.textContent = okLabel || 'OK';
        okBtn.classList.toggle('btn-danger', !!okLabel);
        okBtn.classList.toggle('btn-primary', !okLabel);
        okBtn.disabled = true; // until the window is there: no answer from a double click
        const modal = bootstrap.Modal.getOrCreateInstance(el);
        let answer = false;
        const onOk = () => { answer = true; modal.hide(); };
        okBtn.addEventListener('click', onOk);
        el.addEventListener('shown.bs.modal', () => { okBtn.disabled = false; }, { once: true });
        el.addEventListener('hidden.bs.modal', () => {
            okBtn.removeEventListener('click', onOk);
            resolve(answer);
        }, { once: true });
        modal.show();
    });
}

// Before anything that replaces the open book: its audio leaves the Editor, so
// say how many lines would be lost and ask. Without audio only the question is
// asked, unless always is false.
async function confirmAudioLoss(question, always = true) {
    let open;
    try {
        open = await API.get('/api/open_book');
    } catch (e) {
        showToast(tm(e.message), 'error');
        return false;
    }
    const { name, audio_lines: count } = open;
    if (!count) return !always || showConfirm(tm(question));
    const warning = name
        ? t('Warning: "{name}" has {count} lines with audio. The Editor will no longer have them and they will have to be generated again: merge its audiobook first.', { name, count })
        : t('Warning: the script open now has {count} lines with audio. The Editor will no longer have them and they will have to be generated again: merge its audiobook first.', { count });
    return showConfirm(`${tm(question)}\n\n${warning}`, t('Continue and lose the audio'));
}

function escapeHtml(str) {
    if (str == null) return '';
    return String(str)
        .replace(/&/g, '&amp;')
        .replace(/</g, '&lt;')
        .replace(/>/g, '&gt;')
        .replace(/"/g, '&quot;')
        .replace(/'/g, '&#39;');
}

// --- Navigation ---
document.querySelectorAll('.nav-link[data-tab]').forEach(link => {
    link.addEventListener('click', () => {
        // Remove active class from all links
        document.querySelectorAll('.nav-link[data-tab]').forEach(l => l.classList.remove('active'));
        // Add active to clicked
        link.classList.add('active');

        // Hide all tabs
        document.querySelectorAll('.tab-content').forEach(t => t.style.display = 'none');
        // Show target tab
        const targetId = link.dataset.tab + '-tab';
        document.getElementById(targetId).style.display = 'block';

        // Trigger tab specific loads
        if (link.dataset.tab === 'editor') {
            loadChunks();
        } else if (link.dataset.tab === 'script') {
            refreshScriptProgress();
            refreshReviewProgress();
        } else if (link.dataset.tab === 'audio') {
            loadAudioChapters();
        } else if (link.dataset.tab === 'voices') {
            loadVoices();
        } else if (link.dataset.tab === 'series') {
            loadSeriesTab();
        } else if (link.dataset.tab === 'designer') {
            loadDesignedVoices();
        } else if (link.dataset.tab === 'training') {
            loadLoraDatasets();
            loadLoraModels();
        } else if (link.dataset.tab === 'dataset-builder') {
            dsbLoadProjects(dsbCurrentProject);
        }
    });
});

// --- API Helpers ---
const API = {
    _handleError: async (res) => {
        if (res.ok) return;
        try {
            const body = await res.json();
            throw new Error(body.detail || res.statusText);
        } catch (e) {
            if (e.message) throw e;
            throw new Error(res.statusText);
        }
    },
    get: async (url) => {
        const res = await fetch(url);
        await API._handleError(res);
        return res.json();
    },
    post: async (url, data) => {
        const res = await fetch(url, {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify(data)
        });
        await API._handleError(res);
        return res.json();
    },
    upload: async (file) => {
        const formData = new FormData();
        formData.append('file', file);
        const res = await fetch('/api/upload', {
            method: 'POST',
            body: formData
        });
        await API._handleError(res);
        return res.json();
    }
};
