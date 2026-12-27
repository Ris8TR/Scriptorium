/*
 * Interface translations for Scriptorium.
 *
 * The page is written in English; the English text is the key of the
 * catalogs in static/locales/<lang>.js (window.I18N_CATALOGS[lang]).
 * Keys may contain placeholders such as {n} or {0}: "Regenerate {0} chunks?"
 * also matches the displayed text "Regenerate 3 chunks?".
 *
 * How the page gets translated:
 *  - every text node and the title / placeholder / aria-label / label
 *    attributes are translated when they appear in the page (a
 *    MutationObserver also catches the HTML that scripts add later);
 *  - scripts call t('English text', {params}) when they build a sentence,
 *    and tm(message) for messages coming from the server, which are either
 *    plain strings or {msg, params} objects (see app/utils.py msg()).
 * Elements with the data-no-i18n attribute (logs, book text) are left alone.
 *
 * To add a language: add it to LANGUAGES below and create
 * static/locales/<code>.js with the same keys as the other catalogs.
 */
(function () {
    'use strict';

    const LANGUAGES = {
        en: { name: 'English', locale: 'en-US' },
        it: { name: 'Italiano', locale: 'it-IT' },
        fr: { name: 'Français', locale: 'fr-FR' },
        es: { name: 'Español', locale: 'es-ES' },
        de: { name: 'Deutsch', locale: 'de-DE' },
    };
    const STORAGE_KEY = 'alexandria-lang';
    const ATTRS = ['title', 'placeholder', 'aria-label', 'label'];

    function pickLanguage() {
        let saved = null;
        try { saved = localStorage.getItem(STORAGE_KEY); } catch (e) { /* storage disabled */ }
        if (saved && LANGUAGES[saved]) return saved;
        for (const tag of (navigator.languages || [navigator.language || 'en'])) {
            const code = String(tag).toLowerCase().split('-')[0];
            if (LANGUAGES[code]) return code;
        }
        return 'en';
    }

    const lang = pickLanguage();
    const catalog = (window.I18N_CATALOGS || {})[lang] || {};
    const active = lang !== 'en' && Object.keys(catalog).length > 0;

    // ── Lookup ──────────────────────────────────────────────────────────────

    function fill(text, params) {
        if (!params) return text;
        return text.replace(/\{(\w+)\}/g, (m, k) => (k in params ? params[k] : m));
    }

    let patterns = null;
    function buildPatterns() {
        patterns = [];
        for (const key of Object.keys(catalog)) {
            const names = [];
            const parts = key.split(/\{(\w+)\}/);
            if (parts.length < 3) continue;
            let re = '^';
            let anchor = '';
            parts.forEach((part, i) => {
                if (i % 2) { names.push(part); re += '([\\s\\S]+?)'; }
                else {
                    re += part.replace(/[.*+?^${}()|[\]\\]/g, '\\$&');
                    if (part.trim().length > anchor.length) anchor = part.trim();
                }
            });
            patterns.push({ key, names, re: new RegExp(re + '$'), anchor });
        }
        // Longer keys first: they are more specific.
        patterns.sort((a, b) => b.key.length - a.key.length);
    }

    function translateCore(core) {
        if (Object.prototype.hasOwnProperty.call(catalog, core)) return catalog[core];
        // "Prefix: details", e.g. "Upload failed: " + error message
        const colon = core.indexOf(': ');
        if (colon > 0) {
            const head = core.slice(0, colon + 1);
            if (Object.prototype.hasOwnProperty.call(catalog, head)) {
                return catalog[head] + ' ' + tr(core.slice(colon + 2));
            }
        }
        // Keys with placeholders (only for short texts with spaces)
        if (core.indexOf(' ') !== -1 && core.length <= 400) {
            if (!patterns) buildPatterns();
            for (const p of patterns) {
                if (p.anchor && core.indexOf(p.anchor) === -1) continue;
                const m = p.re.exec(core);
                if (!m) continue;
                const values = {};
                p.names.forEach((n, i) => { if (!(n in values)) values[n] = m[i + 1]; });
                return fill(catalog[p.key], values);
            }
        }
        return null;
    }

    /** Translate a displayed string; returns it unchanged when unknown. */
    function tr(text) {
        if (!active || text == null) return text;
        const s = String(text);
        const core = s.trim();
        if (!core) return s;
        const out = translateCore(core);
        if (out == null) return s;
        const lead = s.slice(0, s.indexOf(core));
        const trail = s.slice(lead.length + core.length);
        return lead + out + trail;
    }

    /** Translate an English key, filling {placeholders} from params. */
    function t(key, params) {
        const text = active && Object.prototype.hasOwnProperty.call(catalog, key) ? catalog[key] : key;
        return fill(text, params);
    }

    /** Translate a server message: a plain string or a {msg, params} object. */
    function tm(m) {
        if (m && typeof m === 'object' && 'msg' in m) {
            const params = {};
            for (const [k, v] of Object.entries(m.params || {})) {
                params[k] = typeof v === 'string' ? tr(v) : v;
            }
            return t(m.msg, params);
        }
        return tr(m == null ? '' : String(m));
    }

    // ── Page translation ────────────────────────────────────────────────────

    const doneText = new WeakMap();

    function skipped(el) {
        return !el || el.closest('script, style, [data-no-i18n]') !== null;
    }

    // `checked`: the caller already knows the node is not inside a skipped element.
    function translateTextNode(node, checked) {
        const value = node.nodeValue;
        if (!value || !value.trim() || doneText.get(node) === value) return;
        const parent = node.parentElement;
        if (!parent || (!checked && skipped(parent))) return;
        // Text typed by the user lives in textareas: only translate the ones
        // that ask for it (default sample texts).
        if (parent.tagName === 'TEXTAREA' && !parent.hasAttribute('data-i18n')) return;
        const out = tr(value);
        if (out !== value) node.nodeValue = out;
        doneText.set(node, node.nodeValue);
    }

    function translateAttributes(el, checked) {
        if (!el.hasAttribute || (!checked && skipped(el))) return;
        if (!el.hasAttributes()) return;
        const done = el.__i18nAttrs || (el.__i18nAttrs = {});
        for (const a of ATTRS) {
            if (!el.hasAttribute(a)) continue;
            const value = el.getAttribute(a);
            if (done[a] === value) continue;
            const out = tr(value);
            if (out !== value) el.setAttribute(a, out);
            done[a] = out;
        }
    }

    function translateTree(root) {
        if (!active || !root) return;
        if (root.nodeType === Node.TEXT_NODE) { translateTextNode(root); return; }
        if (root.nodeType !== Node.ELEMENT_NODE && root.nodeType !== Node.DOCUMENT_NODE) return;
        if (root.nodeType === Node.ELEMENT_NODE) {
            if (skipped(root)) return;
            translateAttributes(root);
        }
        const walker = document.createTreeWalker(root, NodeFilter.SHOW_ELEMENT | NodeFilter.SHOW_TEXT, {
            acceptNode(node) {
                if (node.nodeType === Node.ELEMENT_NODE) {
                    if (node.tagName === 'SCRIPT' || node.tagName === 'STYLE' || node.hasAttribute('data-no-i18n')) {
                        return NodeFilter.FILTER_REJECT;
                    }
                }
                return NodeFilter.FILTER_ACCEPT;
            }
        });
        let node;
        while ((node = walker.nextNode())) {
            if (node.nodeType === Node.TEXT_NODE) translateTextNode(node, true);
            else translateAttributes(node, true);
        }
    }

    if (active) {
        const observer = new MutationObserver(mutations => {
            for (const m of mutations) {
                if (m.type === 'childList') m.addedNodes.forEach(translateTree);
                else if (m.type === 'characterData') translateTextNode(m.target);
                else if (m.type === 'attributes') translateAttributes(m.target);
            }
        });
        observer.observe(document.documentElement, {
            childList: true, subtree: true, characterData: true,
            attributes: true, attributeFilter: ATTRS,
        });
        document.addEventListener('DOMContentLoaded', () => translateTree(document.body));

        // Native dialogs
        const nativePrompt = window.prompt.bind(window);
        const nativeAlert = window.alert.bind(window);
        const nativeConfirm = window.confirm.bind(window);
        window.prompt = (message, value) => nativePrompt(tr(message), value);
        window.alert = message => nativeAlert(tr(message));
        window.confirm = message => nativeConfirm(tr(message));
    }

    document.documentElement.setAttribute('lang', lang);

    /** Language picker: the button shows the code (IT), the menu lists the names. */
    function setupPicker(button, menu) {
        button.textContent = lang.toUpperCase();
        button.title = LANGUAGES[lang].name;
        button.setAttribute('aria-label', `Language: ${LANGUAGES[lang].name}`);
        for (const code of Object.keys(LANGUAGES)) {
            const item = document.createElement('button');
            item.type = 'button';
            item.className = 'dropdown-item';
            item.lang = code;
            item.textContent = LANGUAGES[code].name;
            if (code === lang) {
                item.classList.add('active');
                item.setAttribute('aria-current', 'true');
            }
            item.addEventListener('click', () => { if (code !== lang) setLanguage(code); });
            const row = document.createElement('li');
            row.append(item);
            menu.append(row);
        }
    }

    function setLanguage(code) {
        if (!LANGUAGES[code]) return;
        try { localStorage.setItem(STORAGE_KEY, code); } catch (e) { /* storage disabled */ }
        // Many texts are built once by scripts: reloading is the simplest way to rebuild them all.
        location.reload();
    }

    window.I18N = {
        lang, locale: LANGUAGES[lang].locale, languages: LANGUAGES,
        t, tr, tm, translateTree, setupPicker, setLanguage,
    };
    window.t = t;
    window.tm = tm;
})();
