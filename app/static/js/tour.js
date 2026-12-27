// Step-by-step tour for new users: lights up the real controls, one at a time.
// It opens by itself only on an empty installation; the "?" of the bar opens it again.

// target: id of the control; without a tab it is in the bar, or nowhere.
const TOUR_STEPS = [
    { tab: "", target: "",
      title: "Welcome to Scriptorium",
      text: "This short tour shows how a book becomes an audiobook, step by step. Nothing is started for you: you only look. You can leave at any time and open it again from the question mark in the bar at the top." },
    { tab: "setup", target: "llm-provider",
      title: "The model that reads the book",
      text: "A language model (LLM) splits the book into lines and works out who speaks. Choose a model on your computer, with LM Studio or Ollama, or Claude with your API key. Then fill in the fields below." },
    { tab: "setup", target: "tts-language-group",
      title: "The language of the book",
      text: "Choose the language of your book: the voices and the instructions for the LLM depend on it. The other voice settings are fine as they are to begin with." },
    { tab: "setup", target: "btn-save-config",
      title: "Save the settings",
      text: "Press Save configuration. You only need to do this once: from the next time you start from the Script tab." },
    { tab: "script", target: "file-upload",
      title: "Choose the book",
      text: "Pick a text, Markdown, EPUB or PDF file. If the book has chapters you can tick the ones you want: for a first try choose a single short chapter." },
    { tab: "script", target: "btn-gen-script",
      title: "Generate the script",
      text: "The LLM reads the book and writes the script: who speaks, what they say and in which tone. A long book takes time, but you can stop and resume without losing the work done." },
    { tab: "script", target: "save-script-name",
      title: "Save the script",
      text: "When the script is ready give it a name and save it. The Editor holds one book at a time: with saved scripts you can go back to a book later." },
    { tab: "voices", target: "btn-gen-personas",
      title: "Give everyone a voice",
      text: "Every character of the script gets a card here, where you choose the voice. To begin quickly press Generate personas: a voice is created for each character. You can listen to the voices and change them one by one." },
    { tab: "editor", target: "btn-batch-fast",
      title: "Generate the audio",
      text: "Generate missing reads all the lines that have no audio yet. Then listen to them in the list below: you can correct the text, the character or the tone, and generate again only that line." },
    { tab: "editor", target: "btn-merge",
      title: "Put the audiobook together",
      text: "When you like the lines, Merge all joins them into a single file and takes you to the Result tab, where you listen to the audiobook and download it as MP3 or M4B with chapters." },
    { tab: "audio", target: "tour-demo",
      title: "Here is the result",
      text: "This is what a finished audiobook looks like: each character has a voice of its own and the chapters are ready. It is only an example, without sound. Yours will appear here, to listen to and download." },
    { tab: "", target: "tour-button",
      title: "You are ready",
      text: "Start from Setup, then follow the numbers in the bar. The icons next to them are extra tools, for example to keep the same voices in a whole book series. To see this tour again press the question mark in the bar." }
];
const TOUR_SEEN_KEY = 'scriptorium-tour-seen';
const tour = { step: 0, box: null, light: null, startTab: null, returnFocus: null, timer: null };

function startTour() {
    if (tour.box) return;
    tour.step = 0;
    tour.startTab = document.querySelector('.nav-link[data-tab].active');
    tour.returnFocus = document.activeElement;
    tour.light = document.createElement('div');
    tour.light.className = 'tour-light';
    tour.box = document.createElement('div');
    tour.box.className = 'tour-box card shadow';
    tour.box.setAttribute('role', 'dialog');
    tour.box.setAttribute('aria-labelledby', 'tour-title');
    tour.box.setAttribute('aria-describedby', 'tour-text');
    tour.box.innerHTML = `
        <div class="card-body">
            <div class="d-flex align-items-start gap-2 mb-2">
                <h5 id="tour-title" class="m-0 me-auto"></h5>
                <button type="button" class="btn-close" onclick="endTour()" title="Close the tour" aria-label="Close the tour"></button>
            </div>
            <p id="tour-text" class="mb-3"></p>
            <div class="d-flex align-items-center gap-2">
                <span id="tour-count" class="small text-muted me-auto" data-no-i18n></span>
                <button type="button" id="tour-back" class="btn btn-sm btn-outline-secondary" onclick="moveTour(-1)"></button>
                <button type="button" id="tour-next" class="btn btn-sm btn-primary" onclick="moveTour(1)"></button>
            </div>
        </div>`;
    document.body.append(tour.light, tour.box);
    document.addEventListener('keydown', tourKey);
    document.addEventListener('scroll', placeTour, true);
    window.addEventListener('resize', placeTour);
    tour.timer = setInterval(placeTour, 300); // the page moves while its data arrive
    showTourStep();
}

function moveTour(by) {
    const next = tour.step + by;
    if (next < 0 || next >= TOUR_STEPS.length) { endTour(); return; }
    tour.step = next;
    showTourStep();
}

function showTourStep() {
    const { tab, target: id, title, text } = TOUR_STEPS[tour.step];
    const first = tour.step === 0;
    if (tab) {
        const link = document.querySelector(`.nav-link[data-tab="${tab}"]`);
        if (!link.classList.contains('active')) link.click();
    }
    showTourDemo(id === 'tour-demo');
    document.getElementById('tour-title').textContent = t(title);
    document.getElementById('tour-text').textContent = t(text);
    document.getElementById('tour-count').textContent = `${tour.step + 1} / ${TOUR_STEPS.length}`;
    document.getElementById('tour-back').textContent = first ? t('Not now') : t('Back');
    const next = document.getElementById('tour-next');
    next.textContent = first ? t('Start the tour') : tour.step === TOUR_STEPS.length - 1 ? t('Done') : t('Next');
    const target = tourTarget();
    if (target) {
        // in the middle, unless the control is so tall that the box would cover it
        const room = (window.innerHeight - target.offsetHeight) / 2 >= tour.box.offsetHeight + 28;
        target.scrollIntoView({ block: room ? 'center' : 'start', behavior: 'instant' });
    }
    placeTour();
    next.focus({ preventScroll: true });
}

// The control of this step, or null when it is hidden (e.g. the closed menu of a phone)
function tourTarget() {
    const target = document.getElementById(TOUR_STEPS[tour.step].target);
    return target && target.getClientRects().length ? target : null;
}

// Light around the control and the box below it, or above when there is no room
function placeTour() {
    if (!tour.box) return;
    const gap = 14, margin = 6, width = window.innerWidth, height = window.innerHeight;
    const { offsetWidth: boxWidth, offsetHeight: boxHeight } = tour.box;
    let left = (width - boxWidth) / 2, top = (height - boxHeight) / 2;
    const target = tourTarget();
    tour.light.classList.toggle('tour-light-off', !target);
    if (target) {
        const r = target.getBoundingClientRect();
        Object.assign(tour.light.style, {
            left: `${r.left - margin}px`, top: `${r.top - margin}px`,
            width: `${r.width + 2 * margin}px`, height: `${r.height + 2 * margin}px`,
        });
        left = r.left + r.width / 2 - boxWidth / 2;
        top = r.bottom + gap + boxHeight <= height ? r.bottom + gap : r.top - gap - boxHeight;
    }
    tour.box.style.left = `${Math.max(8, Math.min(left, width - boxWidth - 8))}px`;
    tour.box.style.top = `${Math.max(8, Math.min(top, height - boxHeight - 8))}px`;
}

// The invented audiobook of the Result tab: a player that runs through its lines, silent
const TOUR_DEMO_SECONDS = 9;
const tourDemo = { second: 0, timer: null };

function showTourDemo(on) {
    document.getElementById('tour-demo').classList.toggle('d-none', !on);
    clearInterval(tourDemo.timer);
    tourDemo.timer = null;
    tourDemo.second = 0;
    if (on) toggleTourDemo();
}

function toggleTourDemo() {
    if (tourDemo.timer) {
        clearInterval(tourDemo.timer);
        tourDemo.timer = null;
    } else {
        tourDemo.timer = setInterval(() => {
            tourDemo.second = (tourDemo.second + 1) % TOUR_DEMO_SECONDS;
            drawTourDemo();
        }, 1000);
    }
    drawTourDemo();
}

function drawTourDemo() {
    const { second, timer } = tourDemo;
    const button = document.getElementById('tour-demo-play');
    button.innerHTML = `<i class="fas fa-${timer ? 'pause' : 'play'}"></i>`;
    button.title = timer ? t('Pause') : t('Play');
    button.setAttribute('aria-label', button.title);
    document.getElementById('tour-demo-bar').style.width = `${(second + 1) / TOUR_DEMO_SECONDS * 100}%`;
    document.getElementById('tour-demo-time').textContent = `0:0${second} / 3:42:00`;
    const lines = document.querySelectorAll('.tour-demo-line');
    lines.forEach((line, i) => line.classList.toggle('is-playing', i === Math.floor(second / TOUR_DEMO_SECONDS * lines.length)));
}

function tourKey(e) {
    if (e.key === 'Escape') endTour();
}

function endTour() {
    if (!tour.box) return;
    clearInterval(tour.timer);
    showTourDemo(false);
    document.removeEventListener('keydown', tourKey);
    document.removeEventListener('scroll', placeTour, true);
    window.removeEventListener('resize', placeTour);
    tour.box.remove();
    tour.light.remove();
    tour.box = tour.light = null;
    try { localStorage.setItem(TOUR_SEEN_KEY, '1'); } catch (e) { /* storage disabled */ }
    if (tour.startTab && !tour.startTab.classList.contains('active')) tour.startTab.click();
    window.scrollTo(0, 0);
    if (tour.returnFocus) tour.returnFocus.focus({ preventScroll: true });
}

// First visit to an installation with no script yet
async function offerTour() {
    try {
        if (localStorage.getItem(TOUR_SEEN_KEY)) return;
        const [voices, scripts] = await Promise.all([API.get('/api/voices'), API.get('/api/scripts')]);
        if (!voices.length && !scripts.length) startTour();
    } catch (e) { console.error('Tour not offered', e); }
}
