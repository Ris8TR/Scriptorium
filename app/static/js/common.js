// Shared by every tab: messages, navigation, calls to the server.

I18N.setupPicker(document.getElementById('lang-select'));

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

function showConfirm(message) {
    return new Promise((resolve) => {
        const body = document.getElementById('confirmModalBody');
        body.textContent = message;
        const modal = new bootstrap.Modal(document.getElementById('confirmModal'));
        const okBtn = document.getElementById('confirmModalOk');
        const cancelBtn = document.getElementById('confirmModalCancel');

        function cleanup() {
            okBtn.removeEventListener('click', onOk);
            cancelBtn.removeEventListener('click', onCancel);
            document.getElementById('confirmModal').removeEventListener('hidden.bs.modal', onHidden);
        }
        let resolved = false;
        function onOk() { resolved = true; cleanup(); modal.hide(); resolve(true); }
        function onCancel() { resolved = true; cleanup(); modal.hide(); resolve(false); }
        function onHidden() { if (!resolved) { cleanup(); resolve(false); } }

        okBtn.addEventListener('click', onOk);
        cancelBtn.addEventListener('click', onCancel);
        document.getElementById('confirmModal').addEventListener('hidden.bs.modal', onHidden);
        modal.show();
    });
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
document.querySelectorAll('.nav-link').forEach(link => {
    link.addEventListener('click', (e) => {
        // Remove active class from all links
        document.querySelectorAll('.nav-link').forEach(l => l.classList.remove('active'));
        // Add active to clicked
        e.target.classList.add('active');

        // Hide all tabs
        document.querySelectorAll('.tab-content').forEach(t => t.style.display = 'none');
        // Show target tab
        const targetId = e.target.dataset.tab + '-tab';
        document.getElementById(targetId).style.display = 'block';

        // Trigger tab specific loads
        if (e.target.dataset.tab === 'editor') {
            loadChunks();
        } else if (e.target.dataset.tab === 'script') {
            refreshScriptProgress();
            refreshReviewProgress();
        } else if (e.target.dataset.tab === 'audio') {
            loadAudioChapters();
        } else if (e.target.dataset.tab === 'voices') {
            loadVoices();
        } else if (e.target.dataset.tab === 'series') {
            loadSeriesTab();
        } else if (e.target.dataset.tab === 'designer') {
            loadDesignedVoices();
        } else if (e.target.dataset.tab === 'training') {
            loadLoraDatasets();
            loadLoraModels();
        } else if (e.target.dataset.tab === 'dataset-builder') {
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
