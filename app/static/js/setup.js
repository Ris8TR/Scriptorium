// Setup tab: settings, prompts, theme.

// --- Setup Tab ---

function updateThemeButton() {
    const dark = document.documentElement.getAttribute('data-bs-theme') === 'dark';
    const btn = document.getElementById('theme-toggle');
    if (!btn) return;
    btn.innerHTML = dark ? '<i class="fas fa-sun"></i>' : '<i class="fas fa-moon"></i>';
    const label = dark ? 'Light theme' : 'Dark theme';
    btn.title = label;
    btn.setAttribute('aria-label', label);
}

function toggleTheme() {
    const dark = document.documentElement.getAttribute('data-bs-theme') !== 'dark';
    document.documentElement.setAttribute('data-bs-theme', dark ? 'dark' : 'light');
    try { localStorage.setItem('alexandria-theme', dark ? 'dark' : 'light'); } catch (e) {}
    updateThemeButton();
}

document.addEventListener('DOMContentLoaded', updateThemeButton);

async function toggleCloneEngine() {
    const on = document.getElementById('clone-engine').value === 'chatterbox';
    document.querySelectorAll('.chatterbox-field').forEach(el => { el.style.display = on ? '' : 'none'; });
    if (!on) return;
    const el = document.getElementById('chatterbox-status');
    try {
        const st = await API.get('/api/chatterbox/status');
        el.className = 'form-text ' + (st.installed ? 'text-success' : 'text-danger');
        el.textContent = st.installed
            ? (st.running ? t('Chatterbox is installed and loaded on {device}.', {device: st.device})
                          : t('Chatterbox is installed: it starts with the first cloned line (the first time it downloads its model, about 3 GB).'))
            : t('Chatterbox is not installed: run install\\chatterbox.bat in the project folder (or see the README), then reload this page.');
    } catch (e) {
        el.textContent = '';
    }
}

function toggleMiniMax() {
    const on = document.getElementById('minimax-provider').value === 'minimax';
    document.querySelectorAll('.minimax-field').forEach(el => { el.style.display = on ? '' : 'none'; });
}

function toggleLLMProvider() {
    const isClaude = document.getElementById('llm-provider').value === 'claude';
    document.getElementById('llm-claude-group').style.display = isClaude ? '' : 'none';
    document.getElementById('llm-local-group').style.display = isClaude ? 'none' : '';
}

function toggleTTSMode() {
    const mode = document.getElementById('tts-mode').value;
    document.getElementById('tts-url-group').style.display = mode === 'external' ? '' : 'none';
    document.getElementById('tts-device-group').style.display = mode === 'local' ? '' : 'none';
    document.getElementById('tts-local-options').style.display = mode === 'local' ? '' : 'none';
}

async function loadConfig() {
    document.getElementById('chunk-size').value = 3000;
    document.getElementById('max-tokens').value = 4096;

    try {
        const config = await API.get('/api/config');
        document.getElementById('llm-url').value = config.llm.base_url;
        document.getElementById('llm-key').value = config.llm.api_key;
        document.getElementById('llm-model').value = config.llm.model_name;
        document.getElementById('llm-provider').value = config.llm.provider || 'local';
        const claudeCfg = config.claude || {};
        document.getElementById('claude-key').value = claudeCfg.api_key || '';
        document.getElementById('claude-model').value = claudeCfg.model || 'claude-opus-5-5';
        document.getElementById('claude-effort').value = claudeCfg.effort || 'low';
        toggleLLMProvider();
        const mmCfg = config.minimax || {};
        document.getElementById('minimax-provider').value = mmCfg.provider || 'none';
        document.getElementById('minimax-key').value = mmCfg.api_key || '';
        document.getElementById('minimax-region').value = mmCfg.region || 'global';
        document.getElementById('minimax-model').value = mmCfg.voice_clone_model || 'speech-2.8-hd';
        toggleMiniMax();
        document.getElementById('tts-mode').value = config.tts.mode || 'external';
        document.getElementById('tts-url').value = config.tts.url || 'http://127.0.0.1:7860';
        document.getElementById('tts-device').value = config.tts.device || 'auto';
        document.getElementById('tts-language').value = config.tts.language || 'English';
        document.getElementById('parallel-workers').value = config.tts.parallel_workers || 2;
        if (config.tts.batch_seed != null) {
            document.getElementById('batch-seed').value = config.tts.batch_seed;
        }
        document.getElementById('compile-codec').checked = !!config.tts.compile_codec;
        document.getElementById('batch-group-by-type').checked = !!config.tts.batch_group_by_type;
        document.getElementById('sub-batch-enabled').checked = config.tts.sub_batch_enabled !== false;
        if (config.tts.sub_batch_min_size != null) {
            document.getElementById('sub-batch-min-size').value = config.tts.sub_batch_min_size;
        }
        if (config.tts.sub_batch_ratio != null) {
            document.getElementById('sub-batch-ratio').value = config.tts.sub_batch_ratio;
        }
        if (config.tts.sub_batch_max_items != null) {
            document.getElementById('sub-batch-max-items').value = config.tts.sub_batch_max_items;
        }
        if (config.tts.pause_between_speakers_ms != null) {
            document.getElementById('pause-between-speakers').value = config.tts.pause_between_speakers_ms;
        }
        if (config.tts.pause_same_speaker_ms != null) {
            document.getElementById('pause-same-speaker').value = config.tts.pause_same_speaker_ms;
        }
        document.getElementById('clone-engine').value = config.tts.clone_engine || 'qwen';
        document.getElementById('chatterbox-exaggeration').value = config.tts.chatterbox_exaggeration ?? 0.5;
        document.getElementById('chatterbox-cfg').value = config.tts.chatterbox_cfg_weight ?? 0.5;
        document.getElementById('chatterbox-temperature').value = config.tts.chatterbox_temperature ?? 0.8;
        toggleCloneEngine();
        toggleTTSMode();

        // Remember the defaults of the book language, to tell edited prompts apart
        const langSelect = document.getElementById('tts-language');
        langSelect.dataset.previous = langSelect.value;
        defaultPromptsFor(langSelect.value).then(d => { promptDefaults = d; }).catch(() => {});

        // Load custom prompts if they exist and are non-empty
        if (config.prompts) {
            if (config.prompts.system_prompt) {
                document.getElementById('system-prompt').value = config.prompts.system_prompt;
            }
            if (config.prompts.user_prompt) {
                document.getElementById('user-prompt').value = config.prompts.user_prompt;
            }
            if (config.prompts.review_system_prompt) {
                document.getElementById('review-system-prompt').value = config.prompts.review_system_prompt;
            }
            if (config.prompts.review_user_prompt) {
                document.getElementById('review-user-prompt').value = config.prompts.review_user_prompt;
            }
            if (config.prompts.persona_system_prompt) {
                document.getElementById('persona-system-prompt').value = config.prompts.persona_system_prompt;
            }
            if (config.prompts.persona_user_prompt) {
                document.getElementById('persona-user-prompt').value = config.prompts.persona_user_prompt;
            }
            if (config.prompts.persona_advanced_prompt) {
                document.getElementById('persona-advanced-prompt').value = config.prompts.persona_advanced_prompt;
            }
        }

        // If review/persona prompts are still empty, fetch defaults
        if (!document.getElementById('review-system-prompt').value || !document.getElementById('review-user-prompt').value
            || !document.getElementById('persona-system-prompt').value || !document.getElementById('persona-user-prompt').value) {
            try {
                const defaults = await defaultPromptsFor(document.getElementById('tts-language').value);
                if (!document.getElementById('review-system-prompt').value && defaults.review_system_prompt) {
                    document.getElementById('review-system-prompt').value = defaults.review_system_prompt;
                }
                if (!document.getElementById('review-user-prompt').value && defaults.review_user_prompt) {
                    document.getElementById('review-user-prompt').value = defaults.review_user_prompt;
                }
                if (!document.getElementById('persona-system-prompt').value && defaults.persona_system_prompt) {
                    document.getElementById('persona-system-prompt').value = defaults.persona_system_prompt;
                }
                if (!document.getElementById('persona-user-prompt').value && defaults.persona_user_prompt) {
                    document.getElementById('persona-user-prompt').value = defaults.persona_user_prompt;
                }
                if (!document.getElementById('persona-advanced-prompt').value && defaults.persona_advanced_prompt) {
                    document.getElementById('persona-advanced-prompt').value = defaults.persona_advanced_prompt;
                }
            } catch (e) {
                console.warn("Could not fetch default prompts", e);
            }
        }

        // Load generation settings
        if (config.generation) {
            if (config.generation.chunk_size) {
                document.getElementById('chunk-size').value = config.generation.chunk_size;
            }
            if (config.generation.max_tokens) {
                document.getElementById('max-tokens').value = config.generation.max_tokens;
            }
            if (config.generation.temperature != null) {
                document.getElementById('temperature').value = config.generation.temperature;
            }
            if (config.generation.top_p != null) {
                document.getElementById('top-p').value = config.generation.top_p;
            }
            if (config.generation.top_k != null) {
                document.getElementById('top-k').value = config.generation.top_k;
            }
            if (config.generation.min_p != null) {
                document.getElementById('min-p').value = config.generation.min_p;
            }
            if (config.generation.presence_penalty != null) {
                document.getElementById('presence-penalty').value = config.generation.presence_penalty;
            }
            if (config.generation.banned_tokens && config.generation.banned_tokens.length > 0) {
                document.getElementById('banned-tokens').value = config.generation.banned_tokens.join(', ');
            }
            document.getElementById('merge-narrators').checked = !!config.generation.merge_narrators;
            document.getElementById('llm-thinking').checked = !!config.generation.llm_thinking;
        }

        // Show previously loaded file
        if (config.current_file) {
            document.getElementById('upload-status').innerHTML =
                `<span class="text-success"><i class="fas fa-check me-1"></i>Loaded: ${config.current_file}</span>`;
        }
    } catch (e) {
        console.error("Failed to load config", e);
    }
}

// Prompt fields and their keys in config.json / /api/default_prompts
const PROMPT_FIELDS = {
    'system-prompt': 'system_prompt', 'user-prompt': 'user_prompt',
    'review-system-prompt': 'review_system_prompt', 'review-user-prompt': 'review_user_prompt',
    'persona-system-prompt': 'persona_system_prompt', 'persona-user-prompt': 'persona_user_prompt',
    'persona-advanced-prompt': 'persona_advanced_prompt',
};
let promptDefaults = null;  // defaults of the book language currently selected

function defaultPromptsFor(language) {
    return API.get('/api/default_prompts?language=' + encodeURIComponent(language || ''));
}

// Changing the book language swaps the prompts the user has not edited
// for the defaults of the new language.
document.getElementById('tts-language').addEventListener('change', async (e) => {
    try {
        const previous = promptDefaults || await defaultPromptsFor(e.target.dataset.previous || '');
        const next = await defaultPromptsFor(e.target.value);
        let swapped = 0;
        for (const [id, key] of Object.entries(PROMPT_FIELDS)) {
            const el = document.getElementById(id);
            const current = el.value.trim();
            if (!current || (previous[key] && current === previous[key].trim())) {
                if (next[key]) { el.value = next[key]; swapped++; }
            }
        }
        promptDefaults = next;
        if (swapped) showToast(t('Prompts switched to the defaults for {language}. Save the configuration to keep them.',
            { language: t(e.target.options[e.target.selectedIndex].text) }), 'info', 6000);
    } catch (err) {
        console.error('Failed to switch prompts', err);
    }
    e.target.dataset.previous = e.target.value;
});

// Reset prompts and generation settings to factory defaults
window.resetPrompts = async () => {
    try {
        const defaults = await defaultPromptsFor(document.getElementById('tts-language').value);
        promptDefaults = defaults;
        document.getElementById('system-prompt').value = defaults.system_prompt;
        document.getElementById('user-prompt').value = defaults.user_prompt;
        if (defaults.review_system_prompt) {
            document.getElementById('review-system-prompt').value = defaults.review_system_prompt;
        }
        if (defaults.review_user_prompt) {
            document.getElementById('review-user-prompt').value = defaults.review_user_prompt;
        }
        if (defaults.persona_system_prompt) {
            document.getElementById('persona-system-prompt').value = defaults.persona_system_prompt;
        }
        if (defaults.persona_user_prompt) {
            document.getElementById('persona-user-prompt').value = defaults.persona_user_prompt;
        }
        if (defaults.persona_advanced_prompt) {
            document.getElementById('persona-advanced-prompt').value = defaults.persona_advanced_prompt;
        }
    } catch (e) {
        console.error("Failed to fetch default prompts", e);
        showToast("Could not load the default prompts from the server.", 'error');
    }
    document.getElementById('chunk-size').value = 3000;
    document.getElementById('max-tokens').value = 4096;
    document.getElementById('temperature').value = 0.6;
    document.getElementById('top-p').value = 0.8;
    document.getElementById('top-k').value = 0;
    document.getElementById('min-p').value = 0;
    document.getElementById('presence-penalty').value = 0;
    document.getElementById('banned-tokens').value = '';
    document.getElementById('merge-narrators').checked = false;
    document.getElementById('llm-thinking').checked = false;
};

// Toggle chevron on collapse
document.getElementById('promptSettings')?.addEventListener('show.bs.collapse', () => {
    document.getElementById('prompt-chevron').classList.replace('fa-chevron-right', 'fa-chevron-down');
});
document.getElementById('promptSettings')?.addEventListener('hide.bs.collapse', () => {
    document.getElementById('prompt-chevron').classList.replace('fa-chevron-down', 'fa-chevron-right');
});

document.getElementById('config-form').addEventListener('submit', async (e) => {
    e.preventDefault();

    let chunkSize = parseInt(document.getElementById('chunk-size').value) || 3000;

    // Validate parallel workers
    let parallelWorkers = parseInt(document.getElementById('parallel-workers').value) || 2;
    parallelWorkers = Math.max(1, parallelWorkers);
    document.getElementById('parallel-workers').value = parallelWorkers;

    const config = {
        llm: {
            base_url: document.getElementById('llm-url').value,
            api_key: document.getElementById('llm-key').value,
            model_name: document.getElementById('llm-model').value,
            provider: document.getElementById('llm-provider').value
        },
        claude: {
            api_key: document.getElementById('claude-key').value.trim(),
            model: document.getElementById('claude-model').value,
            effort: document.getElementById('claude-effort').value,
            max_tokens: 32000
        },
        minimax: {
            provider: document.getElementById('minimax-provider').value,
            api_key: document.getElementById('minimax-key').value.trim(),
            region: document.getElementById('minimax-region').value,
            voice_clone_model: document.getElementById('minimax-model').value
        },
        tts: {
            mode: document.getElementById('tts-mode').value,
            url: document.getElementById('tts-url').value,
            device: document.getElementById('tts-device').value,
            language: document.getElementById('tts-language').value,
            parallel_workers: parallelWorkers,
            batch_seed: document.getElementById('batch-seed').value ? parseInt(document.getElementById('batch-seed').value) : null,
            compile_codec: document.getElementById('compile-codec').checked,
            batch_group_by_type: document.getElementById('batch-group-by-type').checked,
            sub_batch_enabled: document.getElementById('sub-batch-enabled').checked,
            sub_batch_min_size: parseInt(document.getElementById('sub-batch-min-size').value) || 4,
            sub_batch_ratio: parseFloat(document.getElementById('sub-batch-ratio').value) || 5,
            sub_batch_max_items: parseInt(document.getElementById('sub-batch-max-items').value) || 0,
            pause_between_speakers_ms: parseInt(document.getElementById('pause-between-speakers').value) || 500,
            pause_same_speaker_ms: parseInt(document.getElementById('pause-same-speaker').value) || 250,
            clone_engine: document.getElementById('clone-engine').value,
            chatterbox_exaggeration: parseFloat(document.getElementById('chatterbox-exaggeration').value) || 0.5,
            chatterbox_cfg_weight: (v => isNaN(v) ? 0.5 : v)(parseFloat(document.getElementById('chatterbox-cfg').value)),
            chatterbox_temperature: parseFloat(document.getElementById('chatterbox-temperature').value) || 0.8
        },
        prompts: {
            system_prompt: document.getElementById('system-prompt').value,
            user_prompt: document.getElementById('user-prompt').value,
            review_system_prompt: document.getElementById('review-system-prompt').value,
            review_user_prompt: document.getElementById('review-user-prompt').value,
            persona_system_prompt: document.getElementById('persona-system-prompt').value,
            persona_user_prompt: document.getElementById('persona-user-prompt').value,
            persona_advanced_prompt: document.getElementById('persona-advanced-prompt').value
        },
        generation: {
            chunk_size: chunkSize,
            max_tokens: parseInt(document.getElementById('max-tokens').value) || 4096,
            temperature: parseFloat(document.getElementById('temperature').value),
            top_p: parseFloat(document.getElementById('top-p').value),
            top_k: parseInt(document.getElementById('top-k').value),
            min_p: parseFloat(document.getElementById('min-p').value),
            presence_penalty: parseFloat(document.getElementById('presence-penalty').value),
            banned_tokens: document.getElementById('banned-tokens').value
                ? document.getElementById('banned-tokens').value.split(',').map(t => t.trim()).filter(t => t)
                : [],
            merge_narrators: document.getElementById('merge-narrators').checked,
            llm_thinking: document.getElementById('llm-thinking').checked
        }
    };
    try {
        await API.post('/api/config', config);
        showToast('Configuration saved!', 'success');
    } catch (e) {
        showToast('Error saving the configuration: ' + e.message, 'error');
    }
});
