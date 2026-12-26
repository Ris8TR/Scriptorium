// Loaded last: first load of every tab, once all the functions exist.

async function updateSystemStats() {
    try {
        const stats = await API.get('/api/system/stats');
        const gpuEl = document.getElementById('sys-gpu-val');
        const gpuWrap = document.getElementById('sys-gpu');
        const diskEl = document.getElementById('sys-disk-val');
        const diskWrap = document.getElementById('sys-disk');

        if (stats.gpu) {
            const used = stats.gpu.reserved_gb.toFixed(1);
            const total = stats.gpu.total_gb.toFixed(1);
            gpuEl.textContent = `${used}/${total} GB`;
            if (stats.gpu.allocated_percent > 90) {
                gpuWrap.classList.add('text-danger');
                gpuWrap.classList.remove('text-light');
            } else {
                gpuWrap.classList.remove('text-danger');
                gpuWrap.classList.add('text-light');
            }
        } else {
            gpuEl.textContent = 'N/A';
        }

        diskEl.textContent = `${stats.disk.free_gb} GB`;
        if (stats.disk.low_space) {
            diskWrap.classList.add('text-danger');
            diskWrap.classList.remove('text-light');
        } else {
            diskWrap.classList.remove('text-danger');
            diskWrap.classList.add('text-light');
        }
    } catch (e) { console.error('Failed to update system stats', e); }
}

// Init
loadConfig();
// If a script generation is running (e.g. the page was reloaded) reattach log and progress
refreshScriptProgress().then(d => {
    if (d && d.running) {
        pollLogs('script', 'script-logs');
        startScriptProgressPolling();
    }
});
// Show the last review; if one is running (page reloaded) reattach log and progress
refreshReviewProgress().then(d => {
    if (d && d.running) {
        pollLogs('review', 'script-logs');
        startReviewProgressPolling();
    }
});
// If an audiobook merge is running (page reloaded) reattach log and progress bar
API.get('/api/status/audio').then(s => {
    if (s && s.running && s.progress) pollLogs('audio', 'audio-logs');
}).catch(() => {});
loadVoices();
loadSavedScripts();
refreshSeriesBanner();
loadChapters();
loadDesignedVoices();
dsbLoadProjects();
updateSystemStats();
setInterval(updateSystemStats, 10000); // Update every 10s
