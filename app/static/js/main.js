// Loaded last: first load of every tab, once all the functions exist.

// One meter of the bar at the top; without a text it is hidden. The bar turns
// yellow and red above the two limits.
function drawMeter(name, text, percent = 0, limits = [], details = '') {
    const meter = document.getElementById(`sys-${name}`);
    meter.classList.toggle('d-none', !text);
    if (!text) return;
    const [warning, danger] = limits;
    meter.classList.toggle('is-danger', percent > danger);
    meter.classList.toggle('is-warning', percent > warning && !(percent > danger));
    meter.title = details;
    meter.querySelector('.sys-meter-value').textContent = text;
    meter.querySelector('.sys-meter-bar').style.width = `${Math.min(100, Math.max(0, percent))}%`;
}

async function updateSystemStats() {
    if (document.hidden) return;
    try {
        const { cpu, ram, gpu, disk } = await API.get('/api/system/stats');
        const number = (value, digits = 0) => value.toLocaleString(document.documentElement.lang || undefined,
            { minimumFractionDigits: digits, maximumFractionDigits: digits });
        const part = m => `${number(m.used_gb, 1)}/${number(m.total_gb)} GB`;
        const load = percent => percent == null ? '' : `${percent}%`;

        drawMeter('cpu', cpu && load(cpu.percent), cpu?.percent, [], t('Processor load'));
        drawMeter('ram', ram && part(ram), ram?.used_percent, [85, 95], t('Memory in use'));
        drawMeter('gpu', gpu && load(gpu.utilization_percent), gpu?.utilization_percent, [],
            `${t('Graphics card load')}\n${gpu?.name}`);
        drawMeter('vram', gpu && part(gpu), gpu?.used_percent, [85, 95],
            `${t('Graphics memory in use')}\n${gpu?.name}`);
        drawMeter('temp', gpu?.temperature_c != null && `${gpu.temperature_c} °C`, gpu?.temperature_c, [80, 90],
            `${t('Graphics card temperature')}\n${gpu?.name}`);
        const free = number(disk.free_gb, disk.free_gb < 10 ? 1 : 0);
        drawMeter('disk', t('{free} GB free', { free }), 100 - disk.free_gb / disk.total_gb * 100,
            disk.low_space ? [0, 0] : disk.free_gb < 10 ? [0, 100] : [],
            t('Free disk space: {free} of {total} GB', { free, total: number(disk.total_gb) }));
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
setInterval(updateSystemStats, 5000);
offerTour();
