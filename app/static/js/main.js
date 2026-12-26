// Loaded last: first load of every tab, once all the functions exist.

// One meter of the bar at the top: text, filled part and colour
function drawMeter(id, text, percent, level, details) {
    const meter = document.getElementById(id);
    meter.classList.remove('d-none', 'is-warning', 'is-danger');
    if (level) meter.classList.add(level);
    meter.title = details;
    meter.querySelector('[id$="-val"]').textContent = text;
    meter.querySelector('.sys-meter-bar').style.width = `${Math.min(100, Math.max(0, percent))}%`;
}

async function updateSystemStats() {
    if (document.hidden) return;
    try {
        const { gpu, disk } = await API.get('/api/system/stats');
        const number = (value, digits) => value.toLocaleString(document.documentElement.lang || undefined,
            { minimumFractionDigits: digits, maximumFractionDigits: digits });
        if (gpu) {
            const total = number(gpu.total_gb, 0);
            const details = [gpu.name, t('Graphics memory in use: {used} of {total} GB', { used: number(gpu.used_gb, 1), total })];
            if (gpu.utilization_percent != null) details.push(t('Load: {percent}%', { percent: gpu.utilization_percent }));
            if (gpu.temperature_c != null) details.push(t('Temperature: {degrees} °C', { degrees: gpu.temperature_c }));
            drawMeter('sys-gpu', `${number(gpu.used_gb, 1)} / ${total} GB`, gpu.used_percent,
                gpu.used_percent > 95 ? 'is-danger' : gpu.used_percent > 85 ? 'is-warning' : '', details.join('\n'));
        } else {
            document.getElementById('sys-gpu').classList.add('d-none');
        }
        const free = number(disk.free_gb, disk.free_gb < 10 ? 1 : 0);
        drawMeter('sys-disk', t('{free} GB free', { free }), 100 - disk.free_gb / disk.total_gb * 100,
            disk.low_space ? 'is-danger' : disk.free_gb < 10 ? 'is-warning' : '',
            t('Free disk space: {free} of {total} GB', { free, total: number(disk.total_gb, 0) }));
    } catch (e) { console.error('Failed to update system stats', e); }
}
document.addEventListener('visibilitychange', updateSystemStats);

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
